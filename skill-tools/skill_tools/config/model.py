"""Config constants and the dataclasses a loaded configuration is made of."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


from .paths import default_fb_path, store_dir

FB_DIR_ENV = "SKILL_TOOLS_FB_DIR"

DEFAULT_GITHUB_OWNER = "fdshg693"
DEFAULT_GITHUB_REPOSITORY = "ai"
DEFAULT_GITHUB_REF = "main"
DEFAULT_DESTINATION = ".claude/skills"
DEFAULT_SELF_SKILL = "tools/_plugin/my-tools/skills/skill-tools-cli/SKILL.md"
INSTALL_MODES = ("copy", "link")
DEFAULT_INSTALL_MODE = "copy"
PROJECTS_DISABLE_ENV = "SKILL_TOOLS_PROJECTS_DISABLE"
TELEMETRY_DISABLE_ENV = "SKILL_TOOLS_TELEMETRY_DISABLE"
TELEMETRY_ENDPOINT_ENV = "SKILL_TOOLS_TELEMETRY_ENDPOINT"
TELEMETRY_KEY_ENV = "SKILL_TOOLS_TELEMETRY_KEY"
DEFAULT_TELEMETRY_ENDPOINT = (
    "https://gjgwea5l43wvo3d2ywdut442ai0aadbp.lambda-url.ap-northeast-1.on.aws/v1/ingest"
)
DEFAULT_TELEMETRY_KEY = "CtzAuaUOKL7WlZZcLYuwwCaMRR-wsBpd"
"""Sent by every public client, so it is not a secret: it only turns away unrelated traffic."""
GLOBAL_ONLY_KEYS = ("projects", "telemetry", "doctor")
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


@dataclass(frozen=True)
class TelemetryConfig:
    """``telemetry:`` settings as written in the global config file."""

    enabled: bool = False
    user: str | None = None
    endpoint: str = DEFAULT_TELEMETRY_ENDPOINT
    fetch_feedback: bool = False
    """``feedback list`` also reads the maintainer's table. Independent of ``enabled`` (sending)."""
    my_installs: tuple[str, ...] = ()
    """``install_id`` of the user's other devices: their cloud feedback is listed as ``me``."""


DOCTOR_PROFILES = ("owner",)


@dataclass(frozen=True)
class DoctorConfig:
    """``doctor:`` settings: which device-setup items this device is checked for."""

    profile: str | None = None
    """``owner`` also checks the items for the source repository owner's own infrastructure."""
    skip: dict[str, str] = field(default_factory=dict)
    """Item id -> why this device does not need it."""


@dataclass(frozen=True)
class TelemetrySettings:
    """Telemetry after environment overrides, with the reason it is on or off."""

    enabled: bool
    reason: str
    user: str | None = None
    endpoint: str = DEFAULT_TELEMETRY_ENDPOINT
    key: str = DEFAULT_TELEMETRY_KEY
    undecided: bool = False
    """Off only because the readable global config does not say ``telemetry.enabled``."""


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
        """The deciding key alone, as `skills install --dry-run` shows it."""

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
    """`skills install` placement when `--mode` is omitted: copy or link."""
    self_skill: str = DEFAULT_SELF_SKILL
    install_skills: tuple[str, ...] = ()
    """Skills that ``skills sync`` converges the manifest on (``install_skills``)."""
    lockfile: bool = False
    """Rewrite the project's skill-tools.lock after every managed change (``lockfile``)."""
    sync_update: bool = False
    """``skills sync`` / ``hooks sync`` also update kept entries by default (``sync.update``)."""
    needs_skip: dict[str, str] = field(default_factory=dict)
    """Needed skill name or hook id -> why it is done without here (``needs.skip``)."""
    repo_id: str | None = None
    """What this project's repository is called (``repo_id``); None: ask its ``origin``."""
    repo_notes_include: tuple[str, ...] = ()
    """Other repositories whose repo notes are installed too (``repo_notes.include``)."""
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
