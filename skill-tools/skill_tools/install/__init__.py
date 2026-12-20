"""Install plans, manifests, and bundle copy policy."""

from __future__ import annotations

from ..lazy_exports import lazy_exports

_EXPORTS = {
    "state": (
        "manifest_path",
        "load_project_manifest",
    ),
    "transaction": (
        "JOURNAL_SCHEMA_VERSIONS",
        "recover_transaction",
        "execute_file_transaction",
    ),
    "plan": (
        "InstallPlan",
        "resolve_install_target",
        "build_plan",
    ),
    "installer": (
        "execute_install",
        "execute_remove",
    ),
    "manifest": (
        "MANIFEST_SCHEMA_VERSION",
        "INSTALL_MODES",
        "MANIFEST_RELATIVE_PATH",
        "empty_manifest",
        "hook_file_paths",
        "validate_manifest",
        "load_manifest",
        "write_manifest",
    ),
    "manifest_entries": (
        "normalized_source",
        "make_entry",
        "make_link_entry",
    ),
    "manifest_verify": (
        "link_install_path",
        "link_store_root",
        "verify_link_entry",
        "verify_managed_entry",
        "resolve_install_path",
        "verify_entry",
    ),
    "scope": (
        "InstallScope",
        "resolve_scope",
    ),
    "policy": (
        "GITIGNORE_PATH",
        "INCLUDE_PATH",
        "DEFAULT_EXCLUDED_DIRECTORIES",
        "DEFAULT_EXCLUDES",
        "BundlePolicy",
        "load_bundle_policy",
    ),
}

__getattr__, __dir__ = lazy_exports(__name__, _EXPORTS, globals())


__all__ = [
    "JOURNAL_SCHEMA_VERSIONS",
    "InstallPlan",
    "manifest_path",
    "load_project_manifest",
    "recover_transaction",
    "resolve_install_target",
    "build_plan",
    "execute_file_transaction",
    "execute_install",
    "execute_remove",
    "INSTALL_MODES",
    "MANIFEST_SCHEMA_VERSION",
    "MANIFEST_RELATIVE_PATH",
    "empty_manifest",
    "hook_file_paths",
    "validate_manifest",
    "load_manifest",
    "normalized_source",
    "make_entry",
    "resolve_install_path",
    "verify_entry",
    "write_manifest",
    "InstallScope",
    "resolve_scope",
    "GITIGNORE_PATH",
    "INCLUDE_PATH",
    "DEFAULT_EXCLUDED_DIRECTORIES",
    "DEFAULT_EXCLUDES",
    "BundlePolicy",
    "load_bundle_policy",
]
