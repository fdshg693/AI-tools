"""Reading config files and merging the layers into one ``SkillToolsConfig``."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import yaml

from ..models import ConfigError
from .defaults import _embedded_default_data
from .model import (
    DEFAULT_TELEMETRY_KEY,
    GLOBAL_ONLY_KEYS,
    PROJECTS_DISABLE_ENV,
    TELEMETRY_DISABLE_ENV,
    TELEMETRY_ENDPOINT_ENV,
    TELEMETRY_KEY_ENV,
    ConfigLayer,
    DoctorConfig,
    SkillToolsConfig,
    TelemetryConfig,
    TelemetrySettings,
)
from .parse import (
    _parse_config,
    _parse_doctor,
    _parse_projects,
    _parse_telemetry,
    is_http_url,
)
from .paths import user_config_path


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ConfigError(f"could not read {path}: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} must contain a mapping")
    return data


def _copy_mapping(data: object) -> object:
    if isinstance(data, dict):
        return {key: _copy_mapping(value) for key, value in data.items()}
    if isinstance(data, list):
        return [_copy_mapping(value) for value in data]
    return data


def _merge_mappings(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = _copy_mapping(base)
    assert isinstance(merged, dict)
    for key, value in override.items():
        if isinstance(merged.get(key), dict) and isinstance(value, dict):
            merged[key] = _merge_mappings(merged[key], value)
        else:
            merged[key] = _copy_mapping(value)
    return merged


def _merge_config_data(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = _merge_mappings(base, override)
    base_source = base.get("source")
    override_source = override.get("source")
    effective_source = merged.get("source")
    if (
        isinstance(base_source, dict)
        and isinstance(override_source, dict)
        and isinstance(effective_source, dict)
        and override_source.get("type") is not None
        and override_source.get("type") != base_source.get("type")
    ):
        irrelevant = (
            {"path"}
            if effective_source.get("type") == "github"
            else {
                "owner",
                "repository",
                "ref",
            }
        )
        merged["source"] = {
            key: value
            for key, value in effective_source.items()
            if key not in irrelevant or key in override_source
        }
    return merged


def _normalize_paths(data: dict[str, Any], base_dir: Path) -> dict[str, Any]:
    """Make paths from one config layer independent of the merge location."""
    normalized = _copy_mapping(data)
    assert isinstance(normalized, dict)
    source = normalized.get("source")
    if isinstance(source, dict) and isinstance(source.get("path"), str) and source["path"]:
        source_path = Path(source["path"]).expanduser()
        source["path"] = str(
            (base_dir / source_path).resolve()
            if not source_path.is_absolute()
            else source_path.resolve()
        )
    index = normalized.get("index")
    if isinstance(index, dict) and isinstance(index.get("path"), str) and index["path"]:
        index_path = Path(index["path"]).expanduser()
        index["path"] = str(
            (base_dir / index_path).resolve()
            if not index_path.is_absolute()
            else index_path.resolve()
        )
    for key in ("fb", "store"):
        section = normalized.get(key)
        if isinstance(section, dict) and isinstance(section.get("path"), str) and section["path"]:
            section_path = Path(section["path"]).expanduser()
            section["path"] = str(
                (base_dir / section_path).resolve()
                if not section_path.is_absolute()
                else section_path.resolve()
            )
    return normalized


def _strip_global_only(data: dict[str, Any], path: Path) -> tuple[dict[str, Any], list[str]]:
    """Drop keys that only the global config may set; one warning per dropped key."""

    dropped = [key for key in GLOBAL_ONLY_KEYS if key in data]
    if not dropped:
        return data, []
    kept = {key: value for key, value in data.items() if key not in dropped}
    warnings = [
        f"{path}: `{key}` is read only from the global config ({user_config_path()}); ignored"
        for key in dropped
    ]
    return kept, warnings


def projects_recording_enabled() -> tuple[bool, str]:
    """Whether to record managed scopes and events, and why.

    ``SKILL_TOOLS_PROJECTS_DISABLE=1`` wins; otherwise ``projects.record`` from
    the global config file only (never ``--config`` / ``SKILL_TOOLS_CONFIG`` or a
    project skill-tools.yaml). An unreadable or invalid global config leaves
    recording on: commands that load the config report that problem themselves.
    """

    if os.environ.get(PROJECTS_DISABLE_ENV, "").strip() not in ("", "0"):
        return False, PROJECTS_DISABLE_ENV
    path = user_config_path()
    try:
        if not path.is_file():
            return True, "default"
        record = _parse_projects(_load_yaml(path).get("projects"))
    except (ConfigError, OSError):
        return True, "default"
    return record, "global config"


def fetch_feedback_enabled() -> bool:
    """``telemetry.fetch_feedback`` of the global config file; False when that is unreadable.

    What turns sending off (``telemetry.enabled``, ``CI``, the environment) has no effect here.
    """

    path = user_config_path()
    try:
        data = _load_yaml(path) if path.is_file() else {}
        return _parse_telemetry(data.get("telemetry")).fetch_feedback
    except (ConfigError, OSError):
        return False


def my_installs() -> tuple[str, ...]:
    """``telemetry.my_installs`` of the global config file, also with ``--config``.

    An unreadable or invalid global config raises: without the list, the user's
    own feedback would silently look like someone else's.
    """

    path = user_config_path()
    if not path.is_file():
        return ()
    return _parse_telemetry(_load_yaml(path).get("telemetry")).my_installs


def telemetry_settings() -> TelemetrySettings:
    """Whether usage records are sent, and the user, endpoint, and key they are sent with.

    Off unless ``telemetry.enabled`` is true in the global config file (never
    another config file). ``SKILL_TOOLS_TELEMETRY_DISABLE=1`` and ``CI`` turn it
    off regardless, and so does an unreadable or invalid global config.
    """

    path = user_config_path()
    try:
        found = path.is_file()
        data = _load_yaml(path) if found else {}
        config = _parse_telemetry(data.get("telemetry"))
        problem = None
    except (ConfigError, OSError):
        data, config = {}, TelemetryConfig()
        problem = "global config is invalid"
    undecided = False
    override = os.environ.get(TELEMETRY_ENDPOINT_ENV, "").strip()
    endpoint = override or config.endpoint
    if os.environ.get(TELEMETRY_DISABLE_ENV, "").strip() not in ("", "0"):
        enabled, reason = False, TELEMETRY_DISABLE_ENV
    elif os.environ.get("CI", "").strip().lower() not in ("", "0", "false"):
        enabled, reason = False, "CI"
    elif problem is not None:
        enabled, reason = False, problem
    elif not is_http_url(endpoint):
        enabled, reason = False, f"{TELEMETRY_ENDPOINT_ENV} is not an http(s) URL"
    else:
        explicit = isinstance(data.get("telemetry"), dict) and "enabled" in data["telemetry"]
        enabled, reason = config.enabled, "global config" if explicit else "default"
        undecided = not explicit
    return TelemetrySettings(
        enabled=enabled,
        reason=reason,
        user=config.user,
        endpoint=endpoint,
        key=os.environ.get(TELEMETRY_KEY_ENV, "").strip() or DEFAULT_TELEMETRY_KEY,
        undecided=undecided,
    )


def doctor_settings() -> DoctorConfig:
    """``doctor`` from the global config file only, also with ``--config`` / ``SKILL_TOOLS_CONFIG``.

    An unreadable or invalid global config raises: guessing a profile or
    dropping a skip would make the result of ``doctor`` wrong.
    """

    path = user_config_path()
    if not path.is_file():
        return DoctorConfig()
    return _parse_doctor(_load_yaml(path).get("doctor"))


_USE_CWD: Any = object()


def load_config(
    config_path: Path | None = None,
    cwd: Path | None = None,
    *,
    config_dir: Path | None = _USE_CWD,
) -> SkillToolsConfig:
    """Resolve embedded, global, and project-specific configuration layers.

    ``config_dir`` is where the project ``skill-tools.yaml`` is looked up. It
    defaults to ``cwd``; ``None`` skips the project layer entirely.
    """

    search_dir = (cwd or Path.cwd()) if config_dir is _USE_CWD else config_dir
    embedded = _embedded_default_data()

    # An explicit path is an escape hatch for CI and migration. Preserve its
    # historical behavior and do not merge it with the user's global config.
    if config_path is not None:
        selected = Path(config_path).expanduser().resolve()
        if not selected.is_file():
            raise ConfigError(f"configuration file does not exist: {selected}")
        return _load_single_file(embedded, selected)

    if os.environ.get("SKILL_TOOLS_CONFIG"):
        selected = Path(os.environ["SKILL_TOOLS_CONFIG"]).expanduser().resolve()
        if not selected.is_file():
            raise ConfigError(f"configuration file does not exist: {selected}")
        return _load_single_file(embedded, selected)

    global_path = user_config_path()
    cwd_path = None if search_dir is None else Path(search_dir).resolve() / "skill-tools.yaml"
    global_exists = global_path.is_file()
    cwd_exists = cwd_path is not None and cwd_path.is_file()

    data = embedded
    warnings: list[str] = []
    layers = [ConfigLayer("built-in", None, embedded)]
    if global_exists:
        global_layer = _load_yaml(global_path)
        if "repo_id" in global_layer:
            raise ConfigError(
                f"{global_path}: `repo_id` names one repository, so it cannot be in the global "
                "config; write it in that project's skill-tools.yaml"
            )
        layers.append(ConfigLayer("global", global_path, global_layer))
        data = _merge_config_data(data, _normalize_paths(global_layer, global_path.parent))
    if cwd_exists:
        assert cwd_path is not None
        layer, warnings = _strip_global_only(_load_yaml(cwd_path), cwd_path)
        layers.append(ConfigLayer("project", cwd_path, layer))
        data = _merge_config_data(data, _normalize_paths(layer, cwd_path.parent))

    selected = cwd_path if cwd_exists else global_path if global_exists else None
    config = _parse_config(data, selected)
    warnings.extend(_ineffective_destination_warnings(layers))
    return replace(
        config,
        global_config_path=global_path,
        cwd_config_path=cwd_path,
        global_config_exists=global_exists,
        warnings=tuple(warnings),
        layers=tuple(layers),
    )


def _load_single_file(embedded: dict[str, Any], selected: Path) -> SkillToolsConfig:
    """``--config`` / ``SKILL_TOOLS_CONFIG``: one file on top of the built-in defaults.

    It is an escape hatch for CI and migration and is never merged with the
    global or project config. It is read with ``--global`` too, so the
    ``global_destination`` keys in it take effect.
    """

    layer, warnings = _strip_global_only(_load_yaml(selected), selected)
    data = _merge_config_data(embedded, _normalize_paths(layer, selected.parent))
    layers = (ConfigLayer("built-in", None, embedded), ConfigLayer("config", selected, layer))
    warnings.extend(_ineffective_destination_warnings(layers))
    return replace(_parse_config(data, selected), warnings=tuple(warnings), layers=layers)


def _ineffective_destination_warnings(layers) -> list[str]:
    """Destination keys that are valid but can never decide a destination.

    - ``global_destination`` / ``targets.<t>.global_destination`` in a project
      skill-tools.yaml: only ``--global`` reads them, and ``--global`` never
      reads a project file.
    - ``skills.<id>`` with neither ``destination`` nor ``destinations``.
    """

    warnings: list[str] = []
    for layer in layers:
        if layer.name == "built-in":
            continue
        data = layer.data
        if layer.name == "project":
            if "global_destination" in data:
                warnings.append(
                    f"{layer.path}: `global_destination` is read only with --global, which does "
                    "not read a project skill-tools.yaml; it has no effect here "
                    f"(put it in the global config {user_config_path()})"
                )
            targets = data.get("targets")
            if isinstance(targets, dict):
                for name, setting in targets.items():
                    if isinstance(setting, dict) and "global_destination" in setting:
                        warnings.append(
                            f"{layer.path}: `targets.{name}.global_destination` is read only "
                            "with --global, which does not read a project skill-tools.yaml; "
                            "it has no effect here "
                            f"(put it in the global config {user_config_path()})"
                        )
        skills = data.get("skills")
        if isinstance(skills, dict):
            for canonical_id, setting in skills.items():
                if (
                    isinstance(setting, dict)
                    and not setting.get("destinations")
                    and ("destination" not in setting)
                ):
                    warnings.append(
                        f"{layer.path}: `skills.{canonical_id}` sets neither `destination` nor "
                        "`destinations`; it has no effect"
                    )
    return warnings
