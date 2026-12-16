"""Store keys, referrer records and the value types the store returns."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from ..models import InstallError, SkillBundle
from .manifest import (
    _safe_relative,
)

REFERRERS_FILE = "referrers.json"
REFERRERS_SCHEMA_VERSION = 1
GC_GRACE_SECONDS = 3600
"""A referrer younger than this survives GC even before its link exists.

Taking a store entry and creating the project link are separate transactions
(store lock, then project lock), so a concurrent ``store gc`` must not remove an
entry in that window.
"""


_UNSAFE_KEY_CHARS = re.compile(r"[^a-z0-9._-]+")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def source_key(descriptor: Mapping[str, str]) -> str:
    """Directory name for a source identity (the same elements ``update-skills`` compares).

    Local sources hash the resolved absolute path (case-folded on Windows, where
    paths are case-insensitive). GitHub sources keep a readable owner/repository
    and hash the exact owner/repository/ref, so identities that differ only in
    case still get different directories on a case-insensitive file system.
    """

    source_type = descriptor.get("type")
    if source_type == "local":
        raw = descriptor.get("path")
        if not raw:
            raise InstallError("local source descriptor has no path")
        path = os.path.normcase(str(Path(raw).expanduser().resolve()))
        return f"local-{_sha256(path)[:12]}"
    if source_type == "github":
        owner, repository, ref = (descriptor.get(key) for key in ("owner", "repository", "ref"))
        if not owner or not repository or not ref:
            raise InstallError("GitHub source descriptor needs owner, repository and ref")
        readable = "-".join(
            _UNSAFE_KEY_CHARS.sub("_", part.casefold()).strip("._") or "_"
            for part in (owner, repository)
        )
        return f"github-{readable}-{_sha256(f'{owner}/{repository}@{ref}')[:8]}"
    raise InstallError(f"unsupported source type for the store: {source_type!r}")


def entry_relative_path(descriptor: Mapping[str, str], bundle: SkillBundle) -> str:
    """Store-relative POSIX path of one skill's entry."""

    return "/".join((source_key(descriptor), _sha256(bundle.canonical_id)[:8], bundle.name))


@dataclass(frozen=True)
class Referrer:
    """One project path that links to a store entry."""

    project_root: Path
    install_path: str
    """Project-relative POSIX path of the link."""
    canonical_id: str
    store_path: str
    """Store-relative POSIX path of the entry the link points at."""
    added_at: float = 0.0

    @property
    def link(self) -> Path:
        return self.project_root.joinpath(*PurePosixPath(self.install_path).parts)

    def key(self) -> tuple[str, str]:
        return (
            os.path.normcase(os.path.normpath(str(self.project_root))),
            self.install_path.casefold(),
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "projectRoot": str(self.project_root),
            "installPath": self.install_path,
            "canonicalId": self.canonical_id,
            "storePath": self.store_path,
            "addedAt": self.added_at,
        }


def _referrer_from_json(value: object) -> Referrer:
    keys = {"projectRoot", "installPath", "canonicalId", "storePath", "addedAt"}
    if not isinstance(value, dict) or set(value) != keys:
        raise InstallError("store referrers file contains an invalid record")
    root = value["projectRoot"]
    if not isinstance(root, str) or not root or not Path(root).is_absolute():
        raise InstallError("store referrer projectRoot must be an absolute path")
    if not isinstance(value["canonicalId"], str) or not value["canonicalId"]:
        raise InstallError("store referrer has an invalid canonicalId")
    added_at = value["addedAt"]
    if isinstance(added_at, bool) or not isinstance(added_at, (int, float)):
        raise InstallError("store referrer has an invalid addedAt")
    return Referrer(
        project_root=Path(root),
        install_path=_safe_relative(value["installPath"], "referrer install").as_posix(),
        canonical_id=value["canonicalId"],
        store_path=_safe_relative(value["storePath"], "referrer store").as_posix(),
        added_at=float(added_at),
    )


@dataclass(frozen=True)
class StoreEntry:
    """A store entry as ``ensure`` / ``list_entries`` report it."""

    canonical_id: str
    store_path: str
    path: Path
    entry: dict[str, Any]
    referrers: tuple[Referrer, ...] = ()


@dataclass(frozen=True)
class GcResult:
    removed: tuple[StoreEntry, ...]
    pruned_referrers: tuple[Referrer, ...]
