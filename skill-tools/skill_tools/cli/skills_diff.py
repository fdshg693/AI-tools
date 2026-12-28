"""`skills diff`: how one installed skill differs from its source now."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from ..catalog import discover_catalog
from ..config import create_source
from ..install.manifest_verify import (
    _recorded_file_path,
    install_path_of,
    installation_missing,
)
from ..install.scope import InstallScope
from ..install.upstream import unified_patch
from ..models import CatalogError, InstallError, SkillBundle
from ..repo_notes import project_records, without_notes
from .arguments import _load_runtime_config, _source_description
from .skills_common import (
    _managed_entries,
    _missing_hint,
    _select_managed_entries,
    _version_change,
    _version_column,
)
from .skills_update import _entries_matching_source
from .skills_upstream import _patch_location
from .templates_cmd import _tolerate_any_text

_MODE = "100644"
"""Shown for every file: the comparison is about the contents only."""


def _command_diff(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    entries = _select_managed_entries(_managed_entries(scope), [args.skill])
    config = _load_runtime_config(args, cwd, scope=scope)
    source = create_source(config)
    _entries_matching_source(entries, source, scope.root, explicit=True)
    canonical_id = entries[0]["canonicalId"]
    record = next(
        (item for item in discover_catalog(source) if item.canonical_id == canonical_id), None
    )
    if record is None:
        raise CatalogError(f"{canonical_id} is no longer in the catalog")
    [record] = project_records([record], config, scope)
    _tolerate_any_text()
    for entry in entries:
        shown_path = scope.display(install_path_of(scope.root, entry))
        if installation_missing(scope.root, entry):
            raise InstallError(f"managed skill is missing: {shown_path}; {_missing_hint(entry)}")
        directory, recorded = _patch_location(scope.root, entry)
        old, new = entry.get("version"), record.version
        version = _version_column(new) if old == new else _version_change(old, new)
        print(f"{canonical_id}\t{shown_path}{version}", file=sys.stderr)
        bundle = without_notes(record.bundle) if entry["mode"] == "link" else record.bundle
        differences = _differences(source, bundle, directory, recorded, shown_path)
        print("\n".join(differences) if differences else "(no differences)")
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return 0


def _differences(
    source, bundle: SkillBundle, directory: Path, recorded: Mapping[str, str], shown_path: str
) -> list[str]:
    """One diff per differing file, from the installed file to the source's.

    Files that neither the manifest nor the source knows (.venv/ and the like)
    are not looked at.
    """

    bundled = {path.as_posix() for path in bundle.files}
    found: list[str] = []
    for relative in sorted(bundled | set(recorded)):
        path = _recorded_file_path(directory, relative)
        installed = path.read_bytes() if path.is_file() else None
        current = (
            source.read_file(PurePosixPath(bundle.directory) / relative)
            if relative in bundled
            else None
        )
        if installed == current:
            continue
        name = f"{shown_path}/{relative}"
        try:
            old, new = (
                None if content is None else content.decode("utf-8")
                for content in (installed, current)
            )
        except UnicodeDecodeError:
            found.append(f"{name}: not UTF-8; contents not shown")
            continue
        found.append(unified_patch(name, old, new, old_mode=_MODE, new_mode=_MODE).rstrip("\n"))
    return found
