"""Parse and validate GitHub recursive tree API responses."""

from __future__ import annotations

from pathlib import PurePosixPath

from ..models import SourceError


def _safe_remote_path(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts or "." in path.parts:
        raise SourceError(f"GitHub returned an unsafe repository path: {value!r}")
    return path


def _tree_entries(data: object) -> list[object]:
    if not isinstance(data, dict) or data.get("truncated") is True:
        raise SourceError(
            "GitHub recursive tree is unavailable or truncated; refusing incomplete catalog"
        )
    tree = data.get("tree")
    if not isinstance(tree, list):
        raise SourceError("GitHub tree response did not contain a tree list")
    return tree


def _submodule_entry(entry: dict) -> tuple[str, str]:
    raw_path, sha = entry.get("path"), entry.get("sha")
    if not isinstance(raw_path, str) or not isinstance(sha, str):
        raise SourceError("GitHub tree contained an invalid submodule entry")
    return _safe_remote_path(raw_path).as_posix(), sha


def _blob_entry(entry: dict) -> tuple[PurePosixPath, str]:
    raw_path, sha = entry.get("path"), entry.get("sha")
    if not isinstance(raw_path, str) or not isinstance(sha, str):
        raise SourceError("GitHub tree contained an invalid blob entry")
    if entry.get("mode") == "120000":
        raise SourceError(f"GitHub tree contains an unsupported symlink: {raw_path}")
    return _safe_remote_path(raw_path), sha


def parse_tree_response(data: object) -> tuple[dict[PurePosixPath, str], dict[str, str]]:
    """Return (blob path -> sha, submodule path -> commit sha) from a recursive tree response."""

    blobs: dict[PurePosixPath, str] = {}
    gitlinks: dict[str, str] = {}
    for entry in _tree_entries(data):
        if not isinstance(entry, dict):
            continue
        kind = entry.get("type")
        if kind == "commit":
            submodule_path, commit_sha = _submodule_entry(entry)
            gitlinks[submodule_path] = commit_sha
        elif kind == "blob":
            path, blob_sha = _blob_entry(entry)
            if path in blobs:
                raise SourceError(f"GitHub tree contains duplicate file path: {path}")
            blobs[path] = blob_sha
    return blobs, gitlinks
