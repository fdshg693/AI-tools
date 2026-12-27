"""Parsers for each top-level config key, and the whole-file parser built on them."""

from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath
from typing import Any


from ..hooks.catalog import AGENTS as HOOK_AGENTS
from ..locations import is_reserved_state_path
from ..models import ConfigError
from ..repo_identity import normalize_repo_id
from .model import (
    CLAUDE_SETTINGS_FILES,
    DEFAULT_DESTINATION,
    DEFAULT_GITHUB_OWNER,
    DEFAULT_GITHUB_REF,
    DEFAULT_GITHUB_REPOSITORY,
    DEFAULT_INSTALL_MODE,
    DEFAULT_SELF_SKILL,
    DOCTOR_PROFILES,
    DoctorConfig,
    FbConfig,
    HooksConfig,
    INSTALL_MODES,
    IndexConfig,
    SkillToolsConfig,
    SourceConfig,
    StoreConfig,
    TelemetryConfig,
)
from .model import _default_fb_config, _default_store_config
from .paths import default_index_path

_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _safe_destination(destination: object) -> str:
    if not isinstance(destination, str) or not destination:
        raise ConfigError("destination must be a non-empty relative path")
    native = Path(destination)
    windows = PureWindowsPath(destination)
    if (
        native.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or ".." in native.parts
        or ".." in windows.parts
    ):
        raise ConfigError(f"destination must be a safe relative path: {destination!r}")
    return destination


def _parse_source(data: object, base_dir: Path) -> SourceConfig:
    if not isinstance(data, dict):
        raise ConfigError("source must be a mapping")
    source_type = data.get("type")
    if source_type not in {"local", "github"}:
        raise ConfigError("source.type must be 'local' or 'github'")
    allowed = {"type", "path"} if source_type == "local" else {"type", "owner", "repository", "ref"}
    unknown = set(data) - allowed
    if unknown:
        raise ConfigError(f"source contains unknown keys: {', '.join(sorted(unknown))}")
    if source_type == "local":
        raw_path = data.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            raise ConfigError("source.path must be a non-empty path for a local source")
        source_path = Path(raw_path).expanduser()
        if not source_path.is_absolute():
            source_path = base_dir / source_path
        return SourceConfig(type="local", path=source_path.resolve())
    values = {
        key: data.get(key, default)
        for key, default in (
            ("owner", DEFAULT_GITHUB_OWNER),
            ("repository", DEFAULT_GITHUB_REPOSITORY),
            ("ref", DEFAULT_GITHUB_REF),
        )
    }
    if not all(isinstance(value, str) and value for value in values.values()):
        raise ConfigError("GitHub source owner, repository, and ref must be non-empty strings")
    return SourceConfig(type="github", **values)


def _parse_targets(data: object, filename: str) -> tuple[dict[str, str], dict[str, str]]:
    """Return ``(destinations, global_destinations)`` keyed by target name."""

    if data is None:
        return {}, {}
    if not isinstance(data, dict):
        raise ConfigError(f"{filename}.targets must be a mapping")
    targets: dict[str, str] = {}
    global_targets: dict[str, str] = {}
    for name, setting in data.items():
        if (
            not isinstance(name, str)
            or not name
            or not name[0].isalnum()
            or any(not (char.isalnum() or char in "_-") for char in name)
        ):
            raise ConfigError(f"{filename}.targets keys must be valid target names: {name!r}")
        if (
            not isinstance(setting, dict)
            or "destination" not in setting
            or set(setting) - {"destination", "global_destination"}
        ):
            raise ConfigError(
                f"{filename}.targets[{name!r}] must contain a destination "
                "and optionally a global_destination"
            )
        targets[name] = _safe_destination(setting["destination"])
        if "global_destination" in setting:
            global_targets[name] = _safe_destination(setting["global_destination"])
    return targets, global_targets


def _parse_destinations(
    data: object, filename: str
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    if data is None:
        return {}, {}
    if not isinstance(data, dict):
        raise ConfigError(f"{filename}.skills must be a mapping")
    destinations: dict[str, str] = {}
    target_destinations: dict[str, dict[str, str]] = {}
    for canonical_id, setting in data.items():
        if not isinstance(canonical_id, str) or not canonical_id:
            raise ConfigError(f"{filename}.skills keys must be non-empty canonical skill IDs")
        if not isinstance(setting, dict) or set(setting) - {"destination", "destinations"}:
            raise ConfigError(f"{filename}.skills[{canonical_id!r}] contains unknown keys")
        if "destination" in setting:
            destinations[canonical_id] = _safe_destination(setting["destination"])
        per_target = setting.get("destinations", {})
        if not isinstance(per_target, dict):
            raise ConfigError(f"{filename}.skills[{canonical_id!r}].destinations must be a mapping")
        target_destinations[canonical_id] = {}
        for target, destination in per_target.items():
            if not isinstance(target, str) or not target:
                raise ConfigError(
                    f"{filename}.skills[{canonical_id!r}] target names must be strings"
                )
            target_destinations[canonical_id][target] = _safe_destination(destination)
    return destinations, target_destinations


def _parse_self_skill(value: object) -> str:
    """Validate the canonical ID that the ``self`` selector expands to."""
    if not isinstance(value, str) or not value.strip():
        raise ConfigError("self_skill must be a non-empty repository-relative path")
    native = Path(value)
    windows = PureWindowsPath(value)
    if (
        native.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or windows.root
        or ".." in native.parts
        or ".." in windows.parts
    ):
        raise ConfigError(f"self_skill must be a safe repository-relative path: {value!r}")
    return value


def _parse_install_skills(value: object) -> tuple[str, ...]:
    """``install_skills``: skill selectors (canonical ID, unique name, or ``self``)."""
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ConfigError(
            "install_skills must be a list of skill selectors (canonical ID, unique name, or self)"
        )
    return tuple(dict.fromkeys(value))


def _parse_hooks(data: object, filename: str) -> HooksConfig:
    if data is None:
        return HooksConfig()
    if not isinstance(data, dict):
        raise ConfigError(f"{filename}.hooks must be a mapping")
    unknown = set(data) - {"default_agents", "agents", "install"}
    if unknown:
        raise ConfigError(f"{filename}.hooks contains unknown keys: {', '.join(sorted(unknown))}")
    raw_defaults = data.get("default_agents", [])
    if not isinstance(raw_defaults, list) or not all(
        isinstance(item, str) and item in HOOK_AGENTS for item in raw_defaults
    ):
        raise ConfigError(
            f"{filename}.hooks.default_agents must be a list of: {', '.join(HOOK_AGENTS)}"
        )
    agents = data.get("agents", {})
    if not isinstance(agents, dict):
        raise ConfigError(f"{filename}.hooks.agents must be a mapping")
    destinations: dict[str, str] = {}
    global_destinations: dict[str, str] = {}
    settings_file = "project"
    for agent, setting in agents.items():
        if agent not in HOOK_AGENTS:
            raise ConfigError(f"{filename}.hooks.agents has an unknown agent: {agent!r}")
        allowed = {"destination", "global_destination"}
        if agent == "claude":
            allowed.add("settings_file")
        if not isinstance(setting, dict) or set(setting) - allowed:
            raise ConfigError(
                f"{filename}.hooks.agents.{agent} may only contain: {', '.join(sorted(allowed))}"
            )
        if "destination" in setting:
            destination = _safe_destination(setting["destination"])
            if is_reserved_state_path(Path(destination)):
                raise ConfigError(f"{filename}.hooks.agents.{agent}.destination overlaps metadata")
            destinations[agent] = destination.replace("\\", "/")
        if "global_destination" in setting:
            destination = _safe_destination(setting["global_destination"])
            if is_reserved_state_path(Path(destination)):
                raise ConfigError(
                    f"{filename}.hooks.agents.{agent}.global_destination overlaps metadata"
                )
            global_destinations[agent] = destination.replace("\\", "/")
        if "settings_file" in setting:
            if setting["settings_file"] not in CLAUDE_SETTINGS_FILES:
                raise ConfigError(
                    f"{filename}.hooks.agents.claude.settings_file must be "
                    f"{' or '.join(CLAUDE_SETTINGS_FILES)}"
                )
            settings_file = setting["settings_file"]
    return HooksConfig(
        default_agents=tuple(dict.fromkeys(raw_defaults)),
        destinations=destinations,
        claude_settings_file=settings_file,
        global_destinations=global_destinations,
        install=_parse_hooks_install(data.get("install", {}), filename),
    )


def _parse_hooks_install(data: object, filename: str) -> dict[str, tuple[str, ...]]:
    if not isinstance(data, dict):
        raise ConfigError(f"{filename}.hooks.install must be a mapping of agent to hook ids")
    install: dict[str, tuple[str, ...]] = {}
    for agent, ids in data.items():
        if agent not in HOOK_AGENTS:
            raise ConfigError(f"{filename}.hooks.install has an unknown agent: {agent!r}")
        if ids is None:
            ids = []
        if not isinstance(ids, list) or not all(isinstance(item, str) and item for item in ids):
            raise ConfigError(f"{filename}.hooks.install.{agent} must be a list of hook ids")
        install[agent] = tuple(dict.fromkeys(ids))
    return install


def _parse_fb(data: object, path: Path | None) -> FbConfig:
    if data is None:
        return _default_fb_config()
    if not isinstance(data, dict):
        raise ConfigError("fb must be a mapping")
    unknown = set(data) - {"path"}
    if unknown:
        raise ConfigError(f"fb contains unknown keys: {', '.join(sorted(unknown))}")
    raw_path = data.get("path")
    if raw_path is None:
        return _default_fb_config()
    if not isinstance(raw_path, str) or not raw_path:
        raise ConfigError("fb.path must be a non-empty string")
    fb_path = Path(raw_path).expanduser()
    if not fb_path.is_absolute():
        fb_path = (path.parent if path is not None else Path.cwd()) / fb_path
    return FbConfig(fb_path.resolve())


def _parse_store(data: object, path: Path | None) -> StoreConfig:
    if data is None:
        return _default_store_config()
    if not isinstance(data, dict):
        raise ConfigError("store must be a mapping")
    unknown = set(data) - {"path"}
    if unknown:
        raise ConfigError(f"store contains unknown keys: {', '.join(sorted(unknown))}")
    raw_path = data.get("path")
    if raw_path is None:
        return _default_store_config()
    if not isinstance(raw_path, str) or not raw_path:
        raise ConfigError("store.path must be a non-empty string")
    store_path = Path(raw_path).expanduser()
    if not store_path.is_absolute():
        store_path = (path.parent if path is not None else Path.cwd()) / store_path
    return StoreConfig(store_path.resolve())


def _parse_install_mode(value: object) -> str:
    if value not in INSTALL_MODES:
        raise ConfigError(f"install_mode must be one of {', '.join(INSTALL_MODES)}: {value!r}")
    return str(value)


def _parse_lockfile(value: object) -> bool:
    """``lockfile``: rewrite skill-tools.lock after managed changes (default false)."""

    if not isinstance(value, bool):
        raise ConfigError("lockfile must be true or false")
    return value


def _parse_sync(data: object) -> bool:
    """``sync.update``: whether a sync also updates the entries it keeps (default false)."""

    if data is None:
        return False
    if not isinstance(data, dict):
        raise ConfigError("sync must be a mapping")
    unknown = set(data) - {"update"}
    if unknown:
        raise ConfigError(f"sync contains unknown keys: {', '.join(sorted(unknown))}")
    update = data.get("update", False)
    if not isinstance(update, bool):
        raise ConfigError("sync.update must be true or false")
    return update


def _parse_projects(data: object) -> bool:
    """``projects.record``: whether managed operations update the projects ledger."""

    if data is None:
        return True
    if not isinstance(data, dict):
        raise ConfigError("projects must be a mapping")
    unknown = set(data) - {"record"}
    if unknown:
        raise ConfigError(f"projects contains unknown keys: {', '.join(sorted(unknown))}")
    record = data.get("record", True)
    if not isinstance(record, bool):
        raise ConfigError("projects.record must be true or false")
    return record


def is_http_url(value: str) -> bool:
    return value.startswith(("https://", "http://"))


def _parse_telemetry(data: object) -> TelemetryConfig:
    """``telemetry``: whether, as whom, and where usage records are sent."""

    if data is None:
        return TelemetryConfig()
    if not isinstance(data, dict):
        raise ConfigError("telemetry must be a mapping")
    unknown = set(data) - {"enabled", "user", "endpoint", "fetch_feedback", "my_installs"}
    if unknown:
        names = ", ".join(sorted(map(str, unknown)))
        raise ConfigError(f"telemetry contains unknown keys: {names}")
    enabled = data.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ConfigError("telemetry.enabled must be true or false")
    user = data.get("user")
    if user is not None and not isinstance(user, str):
        raise ConfigError("telemetry.user must be a string")
    fetch = data.get("fetch_feedback", False)
    if not isinstance(fetch, bool):
        raise ConfigError("telemetry.fetch_feedback must be true or false")
    installs = _parse_my_installs(data.get("my_installs"))
    endpoint = data.get("endpoint")
    if endpoint is None:
        return TelemetryConfig(enabled, user, fetch_feedback=fetch, my_installs=installs)
    if not isinstance(endpoint, str) or not is_http_url(endpoint):
        raise ConfigError("telemetry.endpoint must be an http(s) URL")
    return TelemetryConfig(enabled, user, endpoint, fetch, installs)


def _parse_my_installs(data: object) -> tuple[str, ...]:
    """Lower case, as ``install_id`` is written. The error does not quote a value: ids are private."""

    if data is None:
        return ()
    if isinstance(data, list):
        ids = [item.strip().lower() if isinstance(item, str) else "" for item in data]
        if all(_UUID.fullmatch(item) for item in ids):
            return tuple(dict.fromkeys(ids))
    raise ConfigError("telemetry.my_installs must be a list of install ids (UUIDs)")


def _parse_doctor(data: object) -> DoctorConfig:
    """``doctor``: the profile to check and the items this device does without."""

    if data is None:
        return DoctorConfig()
    if not isinstance(data, dict):
        raise ConfigError("doctor must be a mapping")
    unknown = set(data) - {"profile", "skip"}
    if unknown:
        names = ", ".join(sorted(map(str, unknown)))
        raise ConfigError(f"doctor contains unknown keys: {names}")
    profile = data.get("profile")
    if profile is not None and profile not in DOCTOR_PROFILES:
        raise ConfigError(f"doctor.profile must be one of: {', '.join(DOCTOR_PROFILES)}")
    skip = data.get("skip")
    if skip is None:
        return DoctorConfig(profile)
    if not isinstance(skip, dict):
        raise ConfigError("doctor.skip must map item ids to the reason for skipping them")
    return DoctorConfig(profile, _parse_reasons(skip, "doctor.skip", "item ids"))


def _parse_reasons(skip: dict[Any, Any], label: str, keys: str) -> dict[str, str]:
    reasons: dict[str, str] = {}
    for name, reason in skip.items():
        if not isinstance(name, str) or not name:
            raise ConfigError(f"{label} keys must be {keys}")
        if not isinstance(reason, str) or not reason.strip():
            raise ConfigError(f"{label}.{name} needs a reason (a non-empty text)")
        reasons[name] = " ".join(reason.split())
    return reasons


def _parse_needs(data: object) -> dict[str, str]:
    """``needs.skip``: needed skills and hooks to do without, each with the reason."""

    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError("needs must be a mapping")
    unknown = set(data) - {"skip"}
    if unknown:
        names = ", ".join(sorted(map(str, unknown)))
        raise ConfigError(f"needs contains unknown keys: {names}")
    skip = data.get("skip")
    if skip is None:
        return {}
    if not isinstance(skip, dict):
        raise ConfigError("needs.skip must map skill names or hook ids to the reason")
    return _parse_reasons(skip, "needs.skip", "skill names or hook ids")


def _parse_repo_notes(data: object) -> tuple[str, ...]:
    """``repo_notes: {include: [<repo_id>, ...]}``; ``"*"`` stands for every repository."""

    if data is None:
        return ()
    if not isinstance(data, dict):
        raise ConfigError("repo_notes must be a mapping")
    unknown = set(data) - {"include"}
    if unknown:
        raise ConfigError(
            f"repo_notes contains unknown keys: {', '.join(sorted(map(str, unknown)))}"
        )
    include = data.get("include")
    if include is None:
        return ()
    if not isinstance(include, list):
        raise ConfigError('repo_notes.include must be a list of repo_id values or "*"')
    try:
        ids = [item if item == "*" else normalize_repo_id(item) for item in include]
    except ConfigError as exc:
        raise ConfigError(f"repo_notes.include: {exc}") from exc
    return tuple(dict.fromkeys(ids))


def _parse_config(data: dict[str, Any], path: Path | None) -> SkillToolsConfig:
    allowed = {
        "source",
        "index",
        "fb",
        "store",
        "install_mode",
        "skills",
        "targets",
        "global_destination",
        "hooks",
        "self_skill",
        "install_skills",
        "lockfile",
        "sync",
        "needs",
        "projects",
        "telemetry",
        "doctor",
        "repo_id",
        "repo_notes",
    }
    unknown = set(data) - allowed
    if unknown:
        raise ConfigError(f"configuration contains unknown keys: {', '.join(sorted(unknown))}")
    _parse_projects(data.get("projects"))
    _parse_telemetry(data.get("telemetry"))
    _parse_doctor(data.get("doctor"))
    source = _parse_source(
        data.get(
            "source",
            {
                "type": "github",
                "owner": DEFAULT_GITHUB_OWNER,
                "repository": DEFAULT_GITHUB_REPOSITORY,
                "ref": DEFAULT_GITHUB_REF,
            },
        ),
        path.parent if path is not None else Path.cwd(),
    )

    index_data = data.get("index", {})
    if not isinstance(index_data, dict):
        raise ConfigError("index must be a mapping")
    unknown_index = set(index_data) - {"path"}
    if unknown_index:
        raise ConfigError(f"index contains unknown keys: {', '.join(sorted(unknown_index))}")
    raw_index_path = index_data.get("path")
    if raw_index_path is not None and (not isinstance(raw_index_path, str) or not raw_index_path):
        raise ConfigError("index.path must be a non-empty string")
    if raw_index_path is None:
        index_path = default_index_path()
    else:
        index_path = Path(raw_index_path).expanduser()
        if not index_path.is_absolute():
            index_path = (path.parent if path is not None else Path.cwd()) / index_path
        index_path = index_path.resolve()
    destinations, target_destinations = _parse_destinations(
        data.get("skills"), path.name if path else "skill-tools.yaml"
    )
    targets, target_global_destinations = _parse_targets(
        data.get("targets"), path.name if path else "skill-tools.yaml"
    )
    global_destination = _safe_destination(data.get("global_destination", DEFAULT_DESTINATION))
    unknown_targets = {
        target for per_target in target_destinations.values() for target in per_target
    } - set(targets)
    if unknown_targets:
        raise ConfigError(
            f"skill destinations reference unknown targets: {', '.join(sorted(unknown_targets))}"
        )
    return SkillToolsConfig(
        source=source,
        index=IndexConfig(index_path),
        destinations=destinations,
        targets=targets,
        target_global_destinations=target_global_destinations,
        global_destination=global_destination,
        target_destinations=target_destinations,
        hooks=_parse_hooks(data.get("hooks"), path.name if path else "skill-tools.yaml"),
        fb=_parse_fb(data.get("fb"), path),
        store=_parse_store(data.get("store"), path),
        install_mode=_parse_install_mode(data.get("install_mode", DEFAULT_INSTALL_MODE)),
        self_skill=_parse_self_skill(data.get("self_skill", DEFAULT_SELF_SKILL)),
        install_skills=_parse_install_skills(data.get("install_skills")),
        lockfile=_parse_lockfile(data.get("lockfile", False)),
        sync_update=_parse_sync(data.get("sync")),
        needs_skip=_parse_needs(data.get("needs")),
        repo_id=None if data.get("repo_id") is None else normalize_repo_id(data["repo_id"]),
        repo_notes_include=_parse_repo_notes(data.get("repo_notes")),
        config_path=path,
    )
