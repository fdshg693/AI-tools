"""Project-local records for skill bundles and hooks installed by skill-tools.

Schema v2 adds a ``hooks`` array next to the skill ``entries``. Schema v3 adds
``mode`` to every skill entry (``copy`` or ``link``) and, for a link entry, the
store-relative ``store`` path of the store entry its link points at. A link
entry's ``files`` is empty: the store's own manifest holds the hashes. v1 and
v2 files are still read (their entries are copies). Schema v4 adds an optional
``version`` to a skill entry: the SKILL.md ``meta.version`` of what was placed
(for a link entry, of the store entry it points at). v1-v3 files are upgraded
to v4 on the next write, so every writer must carry the other array forward
instead of rebuilding the manifest from one side.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from ..locations import STATE_DIR_NAME, is_reserved_state_path
from ..models import InstallError

MANIFEST_SCHEMA_VERSION = 4
_READABLE_SCHEMA_VERSIONS = (1, 2, 3, 4)
INSTALL_MODES = ("copy", "link")
MANIFEST_RELATIVE_PATH = PurePosixPath(STATE_DIR_NAME, "manifest.json")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def empty_manifest() -> dict[str, Any]:
    return {"schemaVersion": MANIFEST_SCHEMA_VERSION, "entries": [], "hooks": []}


def _safe_relative(value: object, label: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value:
        raise InstallError(f"managed manifest has an invalid {label} path")
    path = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if (
        path.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or not path.parts
        or any(part in {".", ".."} for part in path.parts)
    ):
        raise InstallError(
            f"managed manifest {label} path must stay inside the install root: {value!r}"
        )
    if path.as_posix() != value:
        raise InstallError(f"managed manifest {label} path is not canonical: {value!r}")
    return path


def _check_entry_keys(value: object) -> dict[str, Any]:
    """Return ``value`` if it is a dict with exactly the allowed entry keys."""
    required = {
        "canonicalId",
        "bundleName",
        "target",
        "destination",
        "installPath",
        "source",
        "files",
    }
    if (
        not isinstance(value, dict)
        or not required <= set(value)
        or not set(value) - required <= {"mode", "store", "version"}
    ):
        raise InstallError("managed manifest contains an invalid entry")
    return value


def _check_entry_names(value: dict[str, Any]) -> None:
    """Check the canonicalId, bundleName and target fields of an entry."""
    for key in ("canonicalId", "bundleName"):
        if not isinstance(value[key], str) or not value[key]:
            raise InstallError(f"managed manifest entry has an invalid {key}")
    name = value["bundleName"]
    if "/" in name or "\\" in name or name in {".", ".."}:
        raise InstallError("managed manifest bundleName must be a directory name")
    target = value["target"]
    if target is not None and (not isinstance(target, str) or not target):
        raise InstallError("managed manifest entry has an invalid target")


def _validate_install_path(value: dict[str, Any]) -> tuple[PurePosixPath, PurePosixPath]:
    """Return the validated (destination, install_path) of an entry."""
    name = value["bundleName"]
    destination = _safe_relative(value["destination"], "destination")
    install_path = _safe_relative(value["installPath"], "install")
    if is_reserved_state_path(install_path):
        raise InstallError("managed install path overlaps skill-tools metadata")
    if install_path.name != name or install_path.parent != destination:
        raise InstallError(
            "managed manifest install path does not match its destination and bundle"
        )
    return destination, install_path


def _validate_store(value: dict[str, Any], mode: str) -> str | None:
    """Return the store path of a link entry (None for copy), checking its files."""
    name = value["bundleName"]
    files = value["files"]
    store: str | None = None
    if mode == "link":
        if "store" not in value:
            raise InstallError("managed manifest link entry has no store path")
        store_path = _safe_relative(value["store"], "store")
        if store_path.name != name or len(store_path.parts) < 2:
            raise InstallError("managed manifest store path does not match its bundle")
        store = store_path.as_posix()
        if files != {}:
            raise InstallError("managed manifest link entry must not record files")
    elif "store" in value:
        raise InstallError("managed manifest copy entry must not have a store path")
    elif not isinstance(files, dict) or not files:
        raise InstallError("managed manifest entry has an invalid files mapping")
    return store


def _validate_file_hashes(files: dict[Any, Any], label: str) -> dict[str, str]:
    """Return ``files`` with canonical relative paths and checked SHA-256 digests."""
    validated_files: dict[str, str] = {}
    for relative, digest in files.items():
        file_path = _safe_relative(relative, label)
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise InstallError(f"managed manifest has an invalid SHA-256 for {relative!r}")
        validated_files[file_path.as_posix()] = digest
    return validated_files


def _validate_entry(value: object) -> dict[str, Any]:
    value = _check_entry_keys(value)
    if "version" in value:
        _validate_version(value["version"])
    mode = value.get("mode", "copy")
    if mode not in INSTALL_MODES:
        raise InstallError(f"managed manifest entry has an invalid mode: {mode!r}")
    _check_entry_names(value)
    destination, install_path = _validate_install_path(value)

    _validate_source(value["source"])

    store = _validate_store(value, mode)
    validated_files = _validate_file_hashes(value["files"], "file")
    validated = {
        **{key: item for key, item in value.items() if key != "store"},
        "destination": destination.as_posix(),
        "installPath": install_path.as_posix(),
        "files": validated_files,
        "mode": mode,
    }
    if store is not None:
        validated["store"] = store
    return validated


def _validate_version(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(char in value for char in "\t\r\n")
    ):
        raise InstallError("managed manifest entry has an invalid version")
    return value


def with_version(entry: Mapping[str, Any], version: str | None) -> dict[str, Any]:
    """``entry`` recording ``version`` (None drops the key: the skill has no version)."""

    updated = {key: item for key, item in entry.items() if key != "version"}
    if version is not None:
        updated["version"] = _validate_version(version)
    return updated


def _validate_source(source: object) -> dict[str, str]:
    valid_source = isinstance(source, dict) and all(
        isinstance(key, str) and key and isinstance(item, str) and item
        for key, item in source.items()
    )
    if valid_source:
        source_type = source.get("type")
        valid_source = (set(source) == {"type", "path"} and source_type == "local") or (
            set(source) == {"type", "owner", "repository", "ref", "commit"}
            and source_type == "github"
        )
    if not valid_source:
        raise InstallError("managed manifest entry has an invalid source descriptor")
    return dict(source)


def _validate_registration(value: object) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {"file", "event", "matcher", "sha256"}:
        raise InstallError("managed manifest hook entry has an invalid registration")
    if not isinstance(value["event"], str) or not value["event"]:
        raise InstallError("managed manifest hook registration has an invalid event")
    matcher = value["matcher"]
    if matcher is not None and (not isinstance(matcher, str) or not matcher):
        raise InstallError("managed manifest hook registration has an invalid matcher")
    if not isinstance(value["sha256"], str) or not _SHA256.fullmatch(value["sha256"]):
        raise InstallError("managed manifest hook registration has an invalid SHA-256")
    return {**value, "file": _safe_relative(value["file"], "hook registration").as_posix()}


def _validate_hook_entry(value: object) -> dict[str, Any]:
    required = {"hookId", "agent", "installDir", "files", "seedFiles", "registrations", "source"}
    if not isinstance(value, dict) or set(value) != required:
        raise InstallError("managed manifest contains an invalid hook entry")
    for key in ("hookId", "agent"):
        if not isinstance(value[key], str) or not value[key]:
            raise InstallError(f"managed manifest hook entry has an invalid {key}")
    install_dir = _safe_relative(value["installDir"], "hook install")
    if is_reserved_state_path(install_dir):
        raise InstallError("managed hook install directory overlaps skill-tools metadata")
    files = value["files"]
    if not isinstance(files, dict) or not files:
        raise InstallError("managed manifest hook entry has an invalid files mapping")
    validated_files = _validate_file_hashes(files, "hook file")
    seeds = value["seedFiles"]
    if not isinstance(seeds, list):
        raise InstallError("managed manifest hook entry has an invalid seedFiles list")
    registrations = value["registrations"]
    if not isinstance(registrations, list):
        raise InstallError("managed manifest hook entry has an invalid registrations list")
    return {
        **value,
        "installDir": install_dir.as_posix(),
        "files": validated_files,
        "seedFiles": [_safe_relative(item, "hook seed").as_posix() for item in seeds],
        "registrations": [_validate_registration(item) for item in registrations],
        "source": _validate_source(value["source"]),
    }


def hook_file_paths(entry: Mapping[str, Any]) -> tuple[str, ...]:
    """Project-relative POSIX paths of the files a hook entry owns (seeds excluded)."""

    return tuple(f"{entry['installDir']}/{relative}" for relative in entry["files"])


def _check_schema(value: object) -> dict[str, Any]:
    """Check the manifest top level: schemaVersion, supported version and key set."""

    if not isinstance(value, dict) or "schemaVersion" not in value:
        raise InstallError("managed manifest must contain schemaVersion and entries")
    version = value["schemaVersion"]
    if type(version) is not int or version not in _READABLE_SCHEMA_VERSIONS:
        raise InstallError(
            f"managed manifest schema version is unsupported: {version!r} "
            "(it may have been written by a newer skill-tools; update skill-tools)"
        )
    expected_keys = {"schemaVersion", "entries"} | ({"hooks"} if version >= 2 else set())
    if set(value) != expected_keys:
        raise InstallError(
            f"managed manifest v{version} must contain exactly {', '.join(sorted(expected_keys))}"
        )
    return value


def _check_entries_fit_version(entries: list[Any], version: int) -> None:
    """Reject entry fields that the manifest schema version does not allow."""

    if version < 3 and any(
        isinstance(entry, dict) and ({"mode", "store"} & set(entry)) for entry in entries
    ):
        raise InstallError(f"managed manifest v{version} entries must not have mode or store")
    if version < 4 and any(isinstance(entry, dict) and "version" in entry for entry in entries):
        raise InstallError(f"managed manifest v{version} entries must not have version")


def _check_install_paths(paths: list[str]) -> None:
    """Reject duplicate or nested casefolded install paths."""

    if len(paths) != len(set(paths)):
        raise InstallError("managed manifest contains duplicate entries")
    for index, path in enumerate(paths):
        for other in paths[index + 1 :]:
            if path.startswith(other.rstrip("/") + "/") or other.startswith(path.rstrip("/") + "/"):
                raise InstallError("managed manifest entries contain overlapping install paths")


def _validate_entries(entries: object, version: int) -> list[dict[str, Any]]:
    """Validate the entries list and return the validated entries."""

    if not isinstance(entries, list):
        raise InstallError("managed manifest entries must be a list")
    _check_entries_fit_version(entries, version)
    validated = [_validate_entry(entry) for entry in entries]
    _check_install_paths([entry["installPath"].casefold() for entry in validated])
    return validated


def _validate_hooks(hooks: object, skill_paths: list[str]) -> list[dict[str, Any]]:
    """Validate the hooks list against itself and the casefolded skill paths."""

    if not isinstance(hooks, list):
        raise InstallError("managed manifest hooks must be a list")
    validated = [_validate_hook_entry(entry) for entry in hooks]
    keys = [(entry["hookId"], entry["agent"]) for entry in validated]
    if len(keys) != len(set(keys)):
        raise InstallError("managed manifest contains duplicate hook entries")
    hook_paths = [path.casefold() for entry in validated for path in hook_file_paths(entry)]
    if len(hook_paths) != len(set(hook_paths)):
        raise InstallError("managed manifest hook entries share an installed file")
    for path in hook_paths:
        if any(path.startswith(skill.rstrip("/") + "/") for skill in skill_paths):
            raise InstallError("managed manifest hook file lies inside a managed skill")
    return validated


def validate_manifest(value: object) -> dict[str, Any]:
    """Validate a v1-v4 manifest and return it in the current (v4) shape."""

    value = _check_schema(value)
    entries = _validate_entries(value["entries"], value["schemaVersion"])
    skill_paths = [entry["installPath"].casefold() for entry in entries]
    hooks = _validate_hooks(value.get("hooks", []), skill_paths)
    return {"schemaVersion": MANIFEST_SCHEMA_VERSION, "entries": entries, "hooks": hooks}


def load_manifest(path: Path) -> dict[str, Any]:
    """Load and fully validate a manifest, treating absence as no managed installs."""

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty_manifest()
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InstallError(f"managed manifest is unreadable or invalid: {path}: {exc}") from exc
    return validate_manifest(raw)


def write_manifest(path: Path, value: Mapping[str, Any]) -> None:
    """Validate then atomically replace a manifest in its own directory."""

    validated = validate_manifest(dict(value))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(validated, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise InstallError(f"could not atomically write managed manifest: {exc}") from exc
