"""Configuration discovery and platform-specific cache path resolution.

The package re-exports the names other modules import; the code lives in
``model`` (constants, dataclasses), ``paths`` (cache/state/config locations),
``defaults`` (embedded defaults, ``config init``), ``parse`` (per-key parsers),
``load`` (layer loading and merging) and ``sources`` (source creation, CLI overrides).
"""

from __future__ import annotations

from .defaults import default_config_text, initialize_user_config
from .load import (
    doctor_settings,
    fetch_feedback_enabled,
    load_config,
    my_installs,
    projects_recording_enabled,
    telemetry_settings,
)
from .model import (
    CLAUDE_SETTINGS_FILES,
    DEFAULT_GITHUB_OWNER,
    DEFAULT_SELF_SKILL,
    FB_DIR_ENV,
    INSTALL_MODES,
    LAYER_LABELS,
    DoctorConfig,
    HooksConfig,
    IndexConfig,
    SkillToolsConfig,
    SourceConfig,
    TelemetrySettings,
)
from .paths import (
    cloud_feedback_dir,
    default_index_path,
    events_path,
    global_state_dir,
    projects_ledger_path,
    store_dir,
    telemetry_dir,
    user_config_path,
)
from .sources import apply_cli_overrides, create_source, source_identity

__all__ = [
    "CLAUDE_SETTINGS_FILES",
    "DEFAULT_GITHUB_OWNER",
    "DEFAULT_SELF_SKILL",
    "FB_DIR_ENV",
    "INSTALL_MODES",
    "LAYER_LABELS",
    "DoctorConfig",
    "HooksConfig",
    "IndexConfig",
    "SkillToolsConfig",
    "SourceConfig",
    "TelemetrySettings",
    "apply_cli_overrides",
    "cloud_feedback_dir",
    "create_source",
    "default_config_text",
    "default_index_path",
    "doctor_settings",
    "events_path",
    "fetch_feedback_enabled",
    "global_state_dir",
    "initialize_user_config",
    "load_config",
    "my_installs",
    "projects_recording_enabled",
    "projects_ledger_path",
    "source_identity",
    "store_dir",
    "telemetry_dir",
    "telemetry_settings",
    "user_config_path",
]
