"""``skill-tools.templates.lock``: which templates a project holds, committed with them.

Unlike ``skill-tools.lock`` (derived from the manifest) this file is the only
record of installed templates: their files are committed, so a clone without
``.skill-tools/`` must still know the versions. It therefore holds nothing
machine-specific, and the state of a template is judged from its version and
hashes only; ``source`` just says where the recorded content came from.

Paths inside an entry are relative to its ``installTo``. A hash is the upstream
content last taken over (for ``sectioned``, only the part before the
project's own section). It is ``null`` when a file was in conflict before any
upstream version of it had been taken over.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ..fs_links import is_link_like
from ..install.lockfile import _validate_source
from ..install.manifest import _safe_relative
from ..models import InstallError
from .catalog import KIND_MANAGED, KIND_SECTIONED, KIND_SEED, parse_version

TEMPLATE_LOCK_NAME = "skill-tools.templates.lock"
TEMPLATE_LOCK_SCHEMA_VERSION = 1
KINDS = (KIND_MANAGED, KIND_SECTIONED, KIND_SEED)
_HASH = re.compile(r"sha256:[0-9a-f]{64}")
_ENTRY_KEYS = ("name", "version", "installTo", "source", "parent", *KINDS, "local", "conflicts")
_HEADER = (
    "# Written by `skill-tools templates`; commit it and do not edit it by hand.\n"
    "# It records which template versions this repository holds, so that\n"
    "# `skill-tools templates update` can tell your changes from upstream's.\n"
)

EntryKey = tuple[str, str]
"""``(installTo, name)``, which is also the order of the file."""


def template_lock_path(project_root: Path) -> Path:
    return project_root / TEMPLATE_LOCK_NAME


def has_template_lock(project_root: Path) -> bool:
    path = template_lock_path(project_root)
    try:
        return not is_link_like(path) and path.is_file()
    except OSError:
        return False


def entry_key(entry: Mapping[str, Any]) -> EntryKey:
    return entry["installTo"], entry["name"]


def join_path(install_to: str, relative: str) -> str:
    """The project-relative path of a template file (``installTo`` may be ``.``)."""

    return (PurePosixPath(install_to) / relative).as_posix()


def tracked_kinds(entry: Mapping[str, Any]) -> dict[str, str]:
    """``path -> kind`` of the files skill-tools updates (no seeds, no ``local`` files)."""

    return {
        path: kind
        for kind in (KIND_MANAGED, KIND_SECTIONED)
        for path in entry[kind]
        if path not in entry["local"]
    }


def parent_key(entries: Mapping[EntryKey, Mapping[str, Any]], key: EntryKey) -> EntryKey | None:
    """The entry that ``key`` was installed with, or None (also when that entry is gone)."""

    child = entries[key]
    if child["parent"] is None:
        return None
    place = PurePosixPath(child["installTo"])
    candidates = [
        other
        for other, entry in entries.items()
        if entry["name"] == child["parent"]
        and other != key
        and place.is_relative_to(PurePosixPath(entry["installTo"]))
    ]
    return max(candidates, key=lambda item: len(PurePosixPath(item[0]).parts), default=None)


def child_keys(entries: Mapping[EntryKey, Mapping[str, Any]], key: EntryKey) -> list[EntryKey]:
    return [other for other in entries if parent_key(entries, other) == key]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise InstallError(f"{TEMPLATE_LOCK_NAME}: {message}")


def _validate_paths(value: object, where: str, known: Iterable[str]) -> list[str]:
    _require(
        isinstance(value, list) and all(isinstance(item, str) for item in value),
        f"{where} must be a list of paths",
    )
    unknown = set(value) - set(known)
    _require(not unknown, f"{where} lists unknown files: {', '.join(sorted(unknown))}")
    return sorted(set(value))


def _validate_entry(value: object, index: int) -> dict[str, Any]:
    where = f"templates[{index}]"
    _require(
        isinstance(value, dict) and set(value) == set(_ENTRY_KEYS),
        f"{where} must contain exactly {', '.join(_ENTRY_KEYS)}",
    )
    _require(isinstance(value["name"], str) and bool(value["name"]), f"{where}: invalid name")
    _require(
        isinstance(value["version"], str) and parse_version(value["version"]) is not None,
        f"{where}: invalid version",
    )
    _require(
        value["parent"] is None or (isinstance(value["parent"], str) and bool(value["parent"])),
        f"{where}: invalid parent",
    )
    if value["installTo"] != ".":
        _safe_relative(value["installTo"], f"{TEMPLATE_LOCK_NAME} installTo")
    result = {key: value[key] for key in _ENTRY_KEYS}
    result["source"] = _validate_source(value["source"], f"{TEMPLATE_LOCK_NAME} {where}")
    seen: set[str] = set()
    for kind in KINDS:
        files = value[kind]
        _require(isinstance(files, dict), f"{where}: {kind} must be a mapping")
        for path, digest in files.items():
            _safe_relative(path, f"{TEMPLATE_LOCK_NAME} {kind}")
            _require(path not in seen, f"{where}: {path} is listed twice")
            seen.add(path)
            valid = digest is None or (isinstance(digest, str) and _HASH.fullmatch(digest))
            _require(bool(valid), f"{where}: invalid hash of {path}")
        result[kind] = dict(sorted(files.items()))
    tracked = {*value[KIND_MANAGED], *value[KIND_SECTIONED]}
    for key in ("local", "conflicts"):
        result[key] = _validate_paths(value[key], f"{where}: {key}", tracked)
    return result


def validate_template_lock(value: object) -> dict[EntryKey, dict[str, Any]]:
    version = value.get("schemaVersion") if isinstance(value, dict) else None
    _require(
        type(version) is int and version == TEMPLATE_LOCK_SCHEMA_VERSION,
        f"unsupported schema version {version!r} "
        "(it may have been written by a newer skill-tools; update skill-tools)",
    )
    _require(
        set(value) == {"schemaVersion", "templates"} and isinstance(value["templates"], list),
        "must contain exactly schemaVersion and a list of templates",
    )
    entries: dict[EntryKey, dict[str, Any]] = {}
    for index, item in enumerate(value["templates"]):
        entry = _validate_entry(item, index)
        key = entry_key(entry)
        _require(key not in entries, f"{key[1]} is listed twice at {key[0]}")
        entries[key] = entry
    return dict(sorted(entries.items()))


def load_template_lock(project_root: Path) -> dict[EntryKey, dict[str, Any]]:
    """Every recorded template; a project without the lock has none."""

    path = template_lock_path(project_root)
    _require(not is_link_like(path), f"must not be a symlink: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise InstallError(f"{path} is unreadable or invalid: {exc}") from exc
    return validate_template_lock(raw)


def render_template_lock(entries: Iterable[Mapping[str, Any]]) -> bytes:
    data = {
        "schemaVersion": TEMPLATE_LOCK_SCHEMA_VERSION,
        "templates": [dict(entry) for entry in entries],
    }
    checked = {**data, "templates": list(validate_template_lock(data).values())}
    body = yaml.safe_dump(checked, sort_keys=False, allow_unicode=True, width=1000)
    return (_HEADER + body).encode("utf-8")
