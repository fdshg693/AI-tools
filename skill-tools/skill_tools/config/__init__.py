"""Configuration discovery and platform-specific cache path resolution."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path, PureWindowsPath
from typing import Any

import yaml

from ..hooks.catalog import AGENTS as HOOK_AGENTS
from ..locations import project_root, pyproject_path
from ..models import ConfigError, SourceError
from ..source import GitHubSource, LocalSource

FB_DIR_ENV = "SKILL_TOOLS_FB_DIR"

DEFAULT_GITHUB_OWNER = "fdshg693"
DEFAULT_GITHUB_REPOSITORY = "ai"
DEFAULT_GITHUB_REF = "main"
DEFAULT_DESTINATION = ".claude/skills"
DEFAULT_SELF_SKILL = "tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md"
INSTALL_MODES = ("copy", "link")
DEFAULT_INSTALL_MODE = "copy"
PROJECTS_DISABLE_ENV = "SKILL_TOOLS_PROJECTS_DISABLE"
GLOBAL_ONLY_KEYS = ("projects",)
"""Top-level keys read only from the global config file.

Older skill-tools reject unknown top-level keys, so keys added later must not be
written into a project's skill-tools.yaml (which may be committed and read by
an older version on another machine). Elsewhere they are warned about and ignored.
"""


@dataclass(frozen=True)
class SourceConfig:
    type: str
    path: Path | None = None
    owner: str = DEFAULT_GITHUB_OWNER
    repository: str = DEFAULT_GITHUB_REPOSITORY
    ref: str = DEFAULT_GITHUB_REF


@dataclass(frozen=True)
class IndexConfig:
    path: Path


@dataclass(frozen=True)
class FbConfig:
    path: Path


@dataclass(frozen=True)
class StoreConfig:
    """``store:`` settings: where link installs keep the shared skill copies."""

    path: Path


def _default_fb_config() -> FbConfig:
    return FbConfig(default_fb_path())


def _default_store_config() -> StoreConfig:
    return StoreConfig(store_dir())


CLAUDE_SETTINGS_FILES = {
    "project": ".claude/settings.json",
    "local": ".claude/settings.local.json",
}


@dataclass(frozen=True)
class HooksConfig:
    """``hooks:`` settings: default agents and per-agent install overrides."""

    default_agents: tuple[str, ...] = ()
    destinations: dict[str, str] = field(default_factory=dict)
    claude_settings_file: str = "project"
    global_destinations: dict[str, str] = field(default_factory=dict)
    """Home-relative hook directories for ``--global`` (``hooks.agents.<a>.global_destination``)."""
    install: dict[str, tuple[str, ...]] = field(default_factory=dict)
    """Desired hook ids per agent (``hooks.install.<agent>``), applied by ``hooks sync``."""


@dataclass(frozen=True)
class ConfigLayer:
    """One merged config layer, kept so a resolved value can name where it came from.

    ``name`` is ``built-in``, ``global``, ``project``, or ``config`` (a single
    ``--config`` / ``SKILL_TOOLS_CONFIG`` file, which is not merged with the others).
    """

    name: str
    path: Path | None
    data: dict[str, Any]


LAYER_LABELS = {
    "built-in": "built-in default",
    "global": "global config",
    "project": "project config",
    "config": "config file",
}


@dataclass(frozen=True)
class DestinationResolution:
    """Where a skill goes and which key of which layer decided it.

    Returned by ``SkillToolsConfig.resolve_destination``, the one implementation
    behind ``destination_for`` and ``global_destination_for``.
    """

    destination: str
    key: str
    """The deciding key, e.g. ``targets.agents.destination``; ``default`` for ``.claude/skills``."""
    layer: str | None = None
    """``built-in`` / ``global`` / ``project`` / ``config``; None when not loaded from files."""
    layer_path: Path | None = None
    ignored: tuple[str, ...] = ()
    """Keys set for this skill that this scope does not read (per-skill keys with ``--global``)."""

    @property
    def key_label(self) -> str:
        """The deciding key alone, as `install-skills --dry-run` shows it."""

        return "built-in default" if self.key == "default" else self.key

    @property
    def origin(self) -> str:
        """e.g. ``targets.agents.destination in project config C:/p/skill-tools.yaml``."""

        if self.key == "default":
            return f"built-in default ({DEFAULT_DESTINATION})"
        if self.layer is None:
            return self.key
        label = LAYER_LABELS.get(self.layer, self.layer)
        where = f" {self.layer_path}" if self.layer_path is not None else ""
        return f"{self.key} in {label}{where}"


def _has_nested(data: object, keys: tuple[str, ...]) -> bool:
    for key in keys:
        if not isinstance(data, dict) or key not in data:
            return False
        data = data[key]
    return True


@dataclass(frozen=True)
class SkillToolsConfig:
    source: SourceConfig
    index: IndexConfig
    destinations: dict[str, str]
    targets: dict[str, str] = field(default_factory=dict)
    target_global_destinations: dict[str, str] = field(default_factory=dict)
    global_destination: str = DEFAULT_DESTINATION
    target_destinations: dict[str, dict[str, str]] = field(default_factory=dict)
    hooks: HooksConfig = field(default_factory=HooksConfig)
    fb: FbConfig = field(default_factory=_default_fb_config)
    store: StoreConfig = field(default_factory=_default_store_config)
    install_mode: str = DEFAULT_INSTALL_MODE
    """`install-skills` placement when `--mode` is omitted: copy or link."""
    self_skill: str = DEFAULT_SELF_SKILL
    install_skills: tuple[str, ...] = ()
    """Skills that ``sync-skills`` converges the manifest on (``install_skills``)."""
    lockfile: bool = False
    """Rewrite the project's skill-tools.lock after every managed change (``lockfile``)."""
    sync_update: bool = False
    """``sync-skills`` / ``hooks sync`` also update kept entries by default (``sync.update``)."""
    config_path: Path | None = None
    global_config_path: Path | None = None
    cwd_config_path: Path | None = None
    global_config_exists: bool = False
    warnings: tuple[str, ...] = ()
    """Problems that did not stop loading (e.g. a global-only key in a project file)."""
    layers: tuple[ConfigLayer, ...] = ()
    """The merged layers, lowest priority first (empty when built in code)."""

    def destination_for(self, canonical_id: str, target: str | None = None) -> str:
        return self.resolve_destination(canonical_id, target).destination

    def global_destination_for(self, target: str | None = None) -> str:
        """Home-relative skill destination for ``--global``.

        Per-skill ``skills.<id>.destination(s)`` overrides are project-only and
        ignored here. Precedence: the target's ``global_destination``, the
        target's ``destination``, then the top-level ``global_destination``.
        """

        return self.resolve_destination(None, target, global_scope=True).destination

    def layer_of(self, *keys: str) -> ConfigLayer | None:
        """The highest-priority layer that sets the nested key (merging is last-wins)."""

        for layer in reversed(self.layers):
            if _has_nested(layer.data, keys):
                return layer
        return None

    def _resolved(self, destination: str, *keys: str, ignored=()) -> DestinationResolution:
        layer = self.layer_of(*keys)
        return DestinationResolution(
            destination=destination,
            key=".".join(keys),
            layer=layer.name if layer else None,
            layer_path=layer.path if layer else None,
            ignored=tuple(ignored),
        )

    def resolve_destination(
        self,
        canonical_id: str | None,
        target: str | None = None,
        *,
        global_scope: bool = False,
    ) -> DestinationResolution:
        """The destination for one skill and target, and the key that decided it.

        Project scope, ``--target`` omitted: ``skills.<id>.destination`` then
        ``.claude/skills``. With a target: ``skills.<id>.destinations.<t>``,
        ``targets.<t>.destination``, ``skills.<id>.destination``, ``.claude/skills``.
        ``--global``: ``targets.<t>.global_destination``, ``targets.<t>.destination``,
        then ``global_destination``; per-skill keys are not read (listed in ``ignored``).
        """

        if global_scope:
            ignored: list[str] = []
            if canonical_id is not None:
                if canonical_id in self.destinations:
                    ignored.append(f"skills.{canonical_id}.destination")
                if self.target_destinations.get(canonical_id):
                    ignored.append(f"skills.{canonical_id}.destinations")
            if target is not None:
                if target in self.target_global_destinations:
                    return self._resolved(
                        self.target_global_destinations[target],
                        "targets",
                        target,
                        "global_destination",
                        ignored=ignored,
                    )
                if target in self.targets:
                    return self._resolved(
                        self.targets[target], "targets", target, "destination", ignored=ignored
                    )
            if self.layer_of("global_destination") is not None or (
                not self.layers and self.global_destination != DEFAULT_DESTINATION
            ):
                return self._resolved(
                    self.global_destination, "global_destination", ignored=ignored
                )
            return DestinationResolution(
                self.global_destination, "default", "built-in", ignored=tuple(ignored)
            )
        if canonical_id is not None and target is not None:
            per_target = self.target_destinations.get(canonical_id, {})
            if target in per_target:
                return self._resolved(
                    per_target[target], "skills", canonical_id, "destinations", target
                )
        if target is not None and target in self.targets:
            return self._resolved(self.targets[target], "targets", target, "destination")
        if canonical_id is not None and canonical_id in self.destinations:
            return self._resolved(
                self.destinations[canonical_id], "skills", canonical_id, "destination"
            )
        return DestinationResolution(DEFAULT_DESTINATION, "default", "built-in")


def _cache_home() -> Path:
    override = os.environ.get("SKILL_TOOLS_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data).expanduser().resolve() / "skill-tools"
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache:
        return Path(xdg_cache).expanduser().resolve() / "skill-tools"
    return Path.home() / ".cache" / "skill-tools"


def _state_home() -> Path:
    """skill-tools' state root: never the cache directory (clearing a cache must keep state)."""

    override = os.environ.get("SKILL_TOOLS_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data).expanduser().resolve() / "skill-tools"
    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state:
        return Path(xdg_state).expanduser().resolve() / "skill-tools"
    return Path.home().resolve() / ".local" / "state" / "skill-tools"


def global_state_dir() -> Path:
    """Manifest, journal, and backups for ``--global`` installs.

    Kept out of ``~/.skill-tools`` (the state of a project rooted at home) and
    out of the cache directory (clearing a cache must not orphan globally
    installed skills).
    """

    return _state_home() / "global"


def store_dir() -> Path:
    """Default store that link installs point at (``store.path`` overrides it).

    Beside ``global_state_dir()`` and out of the cache directory for the same
    reason: clearing a cache must not break every project's links.
    """

    return _state_home() / "store"


def projects_ledger_path() -> Path:
    """The per-machine ledger of managed scopes (project roots and ``global``).

    State, not cache: clearing a cache must keep the record of where skills went.
    """

    return _state_home() / "projects.json"


def events_path() -> Path:
    """Append-only JSON Lines record of skill and hook install/update/remove events."""

    return _state_home() / "events.jsonl"


def default_index_path() -> Path:
    return _cache_home() / "skill-index.json"


def default_fb_path() -> Path:
    """Feedback root beside a checkout, or under the cache when no project file is shipped."""

    if pyproject_path() is not None:
        return project_root() / "fb"
    return _cache_home() / "fb"


def user_config_path() -> Path:
    if os.name == "nt":
        app_data = os.environ.get("APPDATA")
        if app_data:
            return Path(app_data).expanduser().resolve() / "skill-tools" / "skill-tools.yaml"
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config:
        return Path(xdg_config).expanduser().resolve() / "skill-tools" / "skill-tools.yaml"
    return Path.home() / ".config" / "skill-tools" / "skill-tools.yaml"


def _embedded_default_data() -> dict[str, Any]:
    """Return the explicit defaults used when no config layer is available."""
    return {
        "source": {
            "type": "github",
            "owner": DEFAULT_GITHUB_OWNER,
            "repository": DEFAULT_GITHUB_REPOSITORY,
            "ref": DEFAULT_GITHUB_REF,
        },
        "index": {"path": str(default_index_path())},
        "fb": {"path": str(default_fb_path())},
        "install_mode": DEFAULT_INSTALL_MODE,
        "store": {"path": str(store_dir())},
        "self_skill": DEFAULT_SELF_SKILL,
        "skills": {},
        "projects": {"record": True},
    }


def default_config_text() -> str:
    """Return the user-facing config file containing all default values."""
    return yaml.safe_dump(
        _embedded_default_data(),
        sort_keys=False,
        allow_unicode=True,
    )


def initialize_user_config(
    path: Path | None = None,
    *,
    force: bool = False,
) -> tuple[Path, bool]:
    """Create the global config file if it does not exist.

    Returns the path and whether a file was created. This is intentionally an
    explicit operation because package installers do not reliably run Python
    post-install hooks for wheel-based installs.
    """
    target = (path or user_config_path()).expanduser().resolve()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and not force:
            return target, False
        target.write_text(default_config_text(), encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"could not create global config {target}: {exc}") from exc
    return target, True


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


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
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
            if Path(destination).parts[0].casefold() == ".skill-tools":
                raise ConfigError(f"{filename}.hooks.agents.{agent}.destination overlaps metadata")
            destinations[agent] = destination.replace("\\", "/")
        if "global_destination" in setting:
            destination = _safe_destination(setting["global_destination"])
            if Path(destination).parts[0].casefold() == ".skill-tools":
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
        "projects",
    }
    unknown = set(data) - allowed
    if unknown:
        raise ConfigError(f"configuration contains unknown keys: {', '.join(sorted(unknown))}")
    _parse_projects(data.get("projects"))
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
        config_path=path,
    )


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


def create_source(config: SkillToolsConfig):
    """Instantiate the configured source; GitHub is resolved only for builds."""

    if config.source.type == "local":
        assert config.source.path is not None
        return LocalSource(config.source.path)
    return GitHubSource(config.source.owner, config.source.repository, config.source.ref)


def source_identity(config: SkillToolsConfig) -> dict[str, str]:
    """Return the configured source identity without resolving a GitHub commit."""

    if config.source.type == "local":
        assert config.source.path is not None
        return {"type": "local", "path": str(config.source.path)}
    return {
        "type": "github",
        "owner": config.source.owner,
        "repository": config.source.repository,
        "ref": config.source.ref,
    }


def apply_cli_overrides(
    config: SkillToolsConfig,
    *,
    source_type: str | None = None,
    repo: Path | None = None,
    github_owner: str | None = None,
    github_repository: str | None = None,
    github_ref: str | None = None,
    index_path: Path | None = None,
    cwd: Path | None = None,
) -> SkillToolsConfig:
    """Apply optional CLI overrides without inferring a source from CWD."""

    working_directory = (cwd or Path.cwd()).resolve()
    effective_type = source_type or config.source.type
    github_overrides = (github_owner, github_repository, github_ref)
    if source_type == "local" and repo is None:
        raise SourceError("--repo is required with --source local")
    if repo is not None and effective_type != "local":
        raise SourceError("--repo can only be used with --source local")

    source = config.source
    if effective_type == "local" and (source_type == "local" or repo is not None):
        assert repo is not None
        source = SourceConfig(type="local", path=Path(repo).expanduser().resolve())
    elif source_type == "github" or (
        effective_type == "github" and any(value is not None for value in github_overrides)
    ):
        current_github = config.source.type == "github"
        source = SourceConfig(
            type="github",
            owner=github_owner or (config.source.owner if current_github else DEFAULT_GITHUB_OWNER),
            repository=github_repository
            or (config.source.repository if current_github else DEFAULT_GITHUB_REPOSITORY),
            ref=github_ref or (config.source.ref if current_github else DEFAULT_GITHUB_REF),
        )

    updated = replace(config, source=source)
    if index_path is None:
        return updated
    resolved_index = Path(index_path).expanduser()
    if not resolved_index.is_absolute():
        resolved_index = working_directory / resolved_index
    return replace(updated, index=IndexConfig(resolved_index.resolve()))
