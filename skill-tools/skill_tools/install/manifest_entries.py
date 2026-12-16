"""Building manifest entries for copy and link installs."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from ..models import InstallError, SkillBundle
from ..fs_links import is_link_like
from .manifest import _safe_relative, _validate_entry, with_version


def normalized_source(
    source: Mapping[str, str], project_root: Path, *, relativize: bool = True
) -> dict[str, str]:
    """Record a local source path relative to the project when it lies inside it.

    ``relativize=False`` (the global scope) always keeps the absolute path: the
    install root there is the home directory, not a project the source belongs to.
    """

    normalized = dict(source)
    if normalized.get("type") == "local" and normalized.get("path") and not relativize:
        normalized["path"] = str(Path(normalized["path"]).expanduser().resolve())
    elif normalized.get("type") == "local" and normalized.get("path"):
        source_path = Path(normalized["path"]).expanduser().resolve()
        try:
            normalized["path"] = source_path.relative_to(project_root.resolve()).as_posix()
        except ValueError:
            normalized["path"] = str(source_path)
    return normalized


def make_entry(
    *,
    canonical_id: str,
    bundle_name: str,
    target_name: str | None,
    destination: str,
    install_path: Path,
    project_root: Path,
    source_descriptor: Mapping[str, str],
    bundle: SkillBundle,
    relativize_source: bool = True,
) -> dict[str, Any]:
    project = project_root.resolve()
    target = install_path.resolve()
    if not target.is_relative_to(project):
        raise InstallError(f"managed install path resolves outside the project: {install_path}")
    files: dict[str, str] = {}
    for relative in bundle.files:
        safe = _safe_relative(relative.as_posix(), "bundle file")
        path = target.joinpath(*safe.parts)
        if is_link_like(path) or not path.is_file():
            raise InstallError(f"installed bundle file is missing or a symlink: {path}")
        files[safe.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    entry = {
        "canonicalId": canonical_id,
        "bundleName": bundle_name,
        "target": target_name,
        "destination": destination.replace("\\", "/"),
        "installPath": target.relative_to(project).as_posix(),
        "source": normalized_source(source_descriptor, project, relativize=relativize_source),
        "files": files,
    }
    return _validate_entry(with_version(entry, bundle.version))


def make_link_entry(
    *,
    canonical_id: str,
    bundle_name: str,
    target_name: str | None,
    destination: str,
    install_path: Path,
    project_root: Path,
    source_descriptor: Mapping[str, str],
    store_path: str,
    version: str | None = None,
    relativize_source: bool = True,
) -> dict[str, Any]:
    """A link entry for the link at ``install_path`` (its last component is not resolved).

    ``version`` is the store entry's recorded version, so the project shows what
    its link actually points at rather than what the catalog has now.
    """

    project = project_root.resolve()
    parent = install_path.parent.resolve()
    if not parent.is_relative_to(project):
        raise InstallError(f"managed install path resolves outside the project: {install_path}")
    link = parent / install_path.name
    if not is_link_like(link):
        raise InstallError(f"installed skill link is missing: {link}")
    entry = {
        "canonicalId": canonical_id,
        "bundleName": bundle_name,
        "target": target_name,
        "destination": destination.replace("\\", "/"),
        "installPath": link.relative_to(project).as_posix(),
        "source": normalized_source(source_descriptor, project, relativize=relativize_source),
        "files": {},
        "mode": "link",
        "store": store_path,
    }
    return _validate_entry(with_version(entry, version))


def bundle_file_hashes(source, bundle: SkillBundle) -> dict[str, str]:
    """SHA-256 of each bundle file as the source holds it (after the bundle policy).

    ``bundle.files`` is already the policy-filtered set, so this compares like
    for like with a manifest entry's ``files``.
    """

    directory = PurePosixPath(bundle.directory)
    return {
        relative.as_posix(): hashlib.sha256(source.read_file(directory / relative)).hexdigest()
        for relative in bundle.files
    }
