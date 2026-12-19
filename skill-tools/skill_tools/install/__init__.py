"""Install plans, manifests, and bundle copy policy."""

from __future__ import annotations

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

_BY_NAME = {name: module for module, names in _EXPORTS.items() for name in names}


def __getattr__(name: str):
    module_name = _BY_NAME.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    module = importlib.import_module(f"{__name__}.{module_name}")
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_BY_NAME))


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
