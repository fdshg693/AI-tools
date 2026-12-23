"""Decide what ``Store.ensure`` does to each store entry.

For every bundle this decides whether its entry is copied in, replaced, or has
its version recorded. Nothing here writes to the store, and the caller must hold
the store lock.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..models import SkillBundle
from .plan import InstallPlan
from .manifest_entries import bundle_file_hashes
from .manifest_verify import verify_entry


@dataclass(frozen=True)
class StoreCopyPlan:
    """The store writes needed to satisfy one ``Store.ensure`` call."""

    to_copy: tuple[InstallPlan, ...]
    """Entries to copy from the source, whether new or replacing."""
    managed: tuple[dict[str, Any], ...]
    """Manifest entries of the copies that replace an existing, verified entry."""
    versions: dict[str, str | None]
    """Source versions to record on kept entries, keyed by installPath."""


def plan_store_copies(
    source,
    slots: Sequence[tuple[SkillBundle, Path, dict[str, Any] | None]],
    *,
    root: Path,
    refresh: bool,
    force: bool,
) -> StoreCopyPlan:
    """Drift-check the existing entries and plan the copies and version records.

    Each slot is a bundle, its target directory under ``root``, and the manifest
    entry already there (``None`` if there is none).
    """

    to_copy: list[InstallPlan] = []
    managed: list[dict[str, Any]] = []
    versions: dict[str, str | None] = {}
    for bundle, target, entry in slots:
        # An entry deleted by hand is not verified: --force re-creates it from the source.
        if entry is not None and not (refresh and force and not os.path.lexists(target)):
            verify_entry(root, entry, force=force and refresh)
            if not refresh:
                if entry.get("version") != bundle.version and (
                    bundle_file_hashes(source, bundle) == entry["files"]
                ):
                    versions[entry["installPath"]] = bundle.version
                continue
            managed.append(entry)
        to_copy.append(InstallPlan(bundle=bundle, target=target, target_name=None, overwrite=True))
    return StoreCopyPlan(to_copy=tuple(to_copy), managed=tuple(managed), versions=versions)
