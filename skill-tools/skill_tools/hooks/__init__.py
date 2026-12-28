"""Agent hook catalog, installation, and registration."""

from __future__ import annotations

from ..lazy_exports import lazy_exports
from .catalog import (
    REPO_HOOKS_FILENAME,
    CATALOG_SCHEMA_VERSIONS,
    AGENTS,
    RUNNERS,
    parse_hook_catalog,
    load_hook_catalog,
    filter_hooks,
    hook_payload,
)

_EXPORTS = {
    "install": (
        "HookTarget",
        "HookChangeSet",
        "parse_agents",
        "ensure_installable",
        "global_agents",
        "select_install_targets",
        "select_managed_hooks",
        "apply_hook_changes",
    ),
    "registrars": (
        "DEFAULT_INSTALL_DIRS",
        "GLOBAL_INSTALL_DIRS",
        "supports_global",
        "command_path",
        "install_dir_for",
        "registration_file_for",
        "entry_hash",
        "build_entry",
        "RegistrationDocument",
    ),
}

__getattr__, __dir__ = lazy_exports(__name__, _EXPORTS, globals())


__all__ = [
    "REPO_HOOKS_FILENAME",
    "CATALOG_SCHEMA_VERSIONS",
    "AGENTS",
    "RUNNERS",
    "parse_hook_catalog",
    "load_hook_catalog",
    "filter_hooks",
    "hook_payload",
    "HookTarget",
    "HookChangeSet",
    "parse_agents",
    "ensure_installable",
    "global_agents",
    "select_install_targets",
    "select_managed_hooks",
    "apply_hook_changes",
    "DEFAULT_INSTALL_DIRS",
    "GLOBAL_INSTALL_DIRS",
    "supports_global",
    "command_path",
    "install_dir_for",
    "registration_file_for",
    "entry_hash",
    "build_entry",
    "RegistrationDocument",
]
