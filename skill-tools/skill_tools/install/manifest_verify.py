"""Locating installed entries and checking them for drift before changing them."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from ..models import InstallError
from ..fs_links import is_link_like, link_target, same_path
from .manifest import _safe_relative, _validate_entry


def link_install_path(project_root: Path, entry: Mapping[str, Any]) -> Path:
    """Project path of an entry without following its last component (the link itself).

    Every ancestor inside the project must be a real directory, as for
    ``resolve_install_path``; only the final component may be a link.
    """

    relative = _safe_relative(entry.get("installPath"), "install")
    root = project_root.resolve()
    current = root
    for part in relative.parts[:-1]:
        current = current / part
        if is_link_like(current):
            raise InstallError(f"managed install path contains a symlink: {current}")
    parent = current.resolve()
    if not parent.is_relative_to(root):
        raise InstallError(f"managed install path resolves outside the project: {current}")
    return parent / relative.name


def link_store_root(link: Path, entry: Mapping[str, Any]) -> Path | None:
    """The store root a link entry's link points into, or None when it is not such a link.

    The link must point at ``<store root>/<entry store path>``; the store root
    is what remains after stripping the recorded store path from the target.
    """

    target = link_target(link)
    store = entry.get("store")
    if target is None or not isinstance(store, str):
        return None
    parts = PurePosixPath(store).parts
    base = target
    for _ in parts:
        base = base.parent
    if not same_path(target, base.joinpath(*parts)):
        return None
    return base


def verify_link_entry(
    project_root: Path,
    entry: Mapping[str, Any],
    *,
    store_root: Path | None = None,
    force: bool = False,
) -> Path:
    """Check a link entry's link and return its (unresolved) project path.

    Drift is: the path is not a link, the link points somewhere other than the
    recorded store entry (under ``store_root`` when given), or the store entry
    directory is gone. Only the last one is accepted by ``force``: skill-tools
    holds no hashes for a real directory in place of the link, so it cannot
    tell whether the files there belong to the user.
    """

    validated = _validate_entry(dict(entry))
    if validated["mode"] != "link":
        raise InstallError(f"managed entry is not a link: {validated['installPath']}")
    link = link_install_path(project_root, validated)
    if not os.path.lexists(link):
        raise InstallError(f"managed skill link is missing: {link}")
    if not is_link_like(link):
        raise InstallError(
            f"managed skill link was replaced by a real directory or file: {link}; "
            "skill-tools does not know whether its contents are yours, so move or delete "
            "it by hand (--force does not remove it)"
        )
    base = link_store_root(link, validated)
    if base is None:
        raise InstallError(
            f"managed skill link points at {link_target(link)}, not at the recorded store "
            f"entry {validated['store']}: {link}"
        )
    if store_root is not None and not same_path(base, store_root):
        raise InstallError(
            f"managed skill link points into {base}, not into the configured skill store "
            f"{store_root} (store.path changed?): {link}"
        )
    if not force and not base.joinpath(*PurePosixPath(validated["store"]).parts).is_dir():
        raise InstallError(f"managed skill link points at a missing store entry: {link}")
    return link


def verify_managed_entry(
    project_root: Path,
    entry: Mapping[str, Any],
    *,
    store_root: Path | None = None,
    force: bool = False,
) -> Path:
    """``verify_entry`` for a copy entry, ``verify_link_entry`` for a link entry."""

    if entry.get("mode", "copy") == "link":
        return verify_link_entry(project_root, entry, store_root=store_root, force=force)
    return verify_entry(project_root, entry, force=force)


def installation_missing(project_root: Path, entry: Mapping[str, Any]) -> bool:
    """True when nothing at all is at an entry's install path (no directory, file or link).

    This is the only drift that ``remove-skills`` / ``sync-skills`` accept without
    ``--force``: there is nothing to delete, so the entry is just forgotten. A
    symlink among the ancestors still raises ``InstallError`` as in
    ``resolve_install_path`` / ``link_install_path``.
    """

    return not os.path.lexists(install_path_of(project_root, _validate_entry(dict(entry))))


def install_path_of(project_root: Path, entry: Mapping[str, Any]) -> Path:
    """The project path of an entry (the link itself for a link entry), unverified."""

    if entry.get("mode", "copy") == "link":
        return link_install_path(project_root, entry)
    return resolve_install_path(project_root, entry)


def resolve_install_path(project_root: Path, entry: Mapping[str, Any]) -> Path:
    relative = _safe_relative(entry.get("installPath"), "install")
    root = project_root.resolve()
    path = root.joinpath(*relative.parts)
    # Reject every symlink component, including a symlinked ancestor directory.
    current = root
    for part in relative.parts:
        current = current / part
        if is_link_like(current):
            raise InstallError(f"managed install path contains a symlink: {current}")
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise InstallError(f"managed install path resolves outside the project: {path}")
    return resolved


def copy_entry_drift(target: Path, entry: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """``(modified, missing)``: recorded files of a copy entry whose content differs or is gone.

    ``target`` is the resolved install directory. A symlink on any recorded
    file's path raises ``InstallError`` (that is never a plain drift). Nothing
    is written, and files outside the manifest are ignored.
    """

    modified: list[str] = []
    missing: list[str] = []
    for relative, expected_hash in sorted(entry["files"].items()):
        current = _recorded_file_path(target, relative)
        if not current.is_file():
            missing.append(relative)
        elif hashlib.sha256(current.read_bytes()).hexdigest() != expected_hash:
            modified.append(relative)
    return modified, missing


def _recorded_file_path(target: Path, relative: str) -> Path:
    current = target
    for part in PurePosixPath(relative).parts:
        current = current / part
        if is_link_like(current):
            raise InstallError(f"managed installation contains a symlink: {current}")
    return current


def verify_entry(project_root: Path, entry: Mapping[str, Any], *, force: bool = False) -> Path:
    """Reject drift in the files the manifest records; ignore everything else.

    Only manifest-recorded files (the bundle's files) are checked: every path
    component from the install directory down must not be a symlink, and unless
    ``force`` the file must exist as a regular file with the recorded hash.
    Unmanaged files such as ``.venv/`` or ``__pycache__/`` are neither scanned
    nor treated as drift; they disappear with the directory on update/remove
    (see :func:`unmanaged_paths`). ``copy_entry_drift`` returns the same
    findings as lists instead of raising.
    """

    validated = _validate_entry(dict(entry))
    if validated["mode"] != "copy":
        raise InstallError(f"managed entry is a link, not a copy: {validated['installPath']}")
    target = resolve_install_path(project_root, validated)
    if not target.is_dir():
        raise InstallError(f"managed installation is missing: {target}")
    if force:
        for relative in sorted(validated["files"]):
            _recorded_file_path(target, relative)
        return target
    modified, missing = copy_entry_drift(target, validated)
    drift = [
        (label, paths) for label, paths in (("modified", modified), ("missing", missing)) if paths
    ]
    if drift:
        details = "; ".join(f"{label}: {', '.join(paths)}" for label, paths in drift)
        raise InstallError(f"managed installation has drifted: {target} ({details})")
    return target


def unmanaged_paths(target: Path, entry: Mapping[str, Any]) -> list[str]:
    """Return install-relative paths not recorded in the manifest, shallowest first.

    Only directories that contain managed files are listed; an unmanaged
    directory is reported as a single path and never descended into, so large
    trees such as ``.venv/`` cost one entry and symlinks inside them are not followed.
    """

    files = set(entry["files"])
    managed_dirs = {
        PurePosixPath(*PurePosixPath(relative).parts[:depth]).as_posix()
        for relative in files
        for depth in range(1, len(PurePosixPath(relative).parts))
    }
    found: list[str] = []
    pending = [""]
    while pending:
        base = pending.pop(0)
        directory = target / Path(*PurePosixPath(base).parts) if base else target
        try:
            names = sorted(child.name for child in os.scandir(directory))
        except OSError:
            continue
        for name in names:
            relative = f"{base}/{name}" if base else name
            if relative in files:
                continue
            if relative in managed_dirs and not is_link_like(directory / name):
                pending.append(relative)
            else:
                found.append(relative)
    return found
