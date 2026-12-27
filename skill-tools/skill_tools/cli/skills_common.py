"""Helpers shared by the `skills` subcommands: versions, managed entries, selectors."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from ..catalog import discover_catalog
from ..config import create_source
from ..install.manifest_verify import (
    unmanaged_paths,
)
from ..install.scope import (
    InstallScope,
)
from ..install.state import _project_install_lock, load_project_manifest
from ..install.store import Store
from ..install.transaction import recover_transaction
from ..models import (
    InstallError,
    SkillBundle,
)
from ..projects.fleet import (
    SourceCache,
)
from ..repo_notes import (
    NOTES_DIRECTORY,
    is_note_path,
    note_owner,
    note_selection,
    unknown_includes,
)

SELF_SELECTOR = "self"
NO_VERSION = "(none)"


def _version_column(version: str | None) -> str:
    """A trailing TSV column with the skill's version; nothing when it has none."""

    return f"\t{version}" if version is not None else ""


def _version_change(old: str | None, new: str | None) -> str:
    """The version column of a changed skill: ``old -> new``, or "not bumped"."""

    if old is None and new is None:
        return ""
    if old == new:
        return f"\t{new} (content changed, version not bumped)"
    return f"\t{old or NO_VERSION} -> {new or NO_VERSION}"


def _source_and_catalog(config, sources: SourceCache | None):
    """The configured source and its skill catalog; ``sources`` shares them across scopes."""

    if sources is None:
        source = create_source(config)
        return source, discover_catalog(source)
    return sources.source(config), sources.catalog(config, "skills", discover_catalog)


def warn_unknown_note_repositories(records, config, scope: InstallScope) -> None:
    if scope.is_global:
        return
    for repo_id in unknown_includes(records, config):
        print(
            f"warning: repo_notes.include: no skill in the source has notes of {repo_id}",
            file=sys.stderr,
        )


def note_omitted_repo_notes(
    bundles: Sequence[SkillBundle], config, scope: InstallScope, *, link: bool
) -> None:
    """Say which skills have repo notes that a shared copy (link, ``--global``) leaves out."""

    bundles = [bundle for bundle in bundles if bundle.notes]
    if not bundles or not (link or scope.is_global):
        return
    if not scope.is_global:
        selection = note_selection(config, scope.root)
        bundles = [
            bundle
            for bundle in bundles
            if any(selection.covers(note_owner(path)) for path in bundle.notes)
        ]
    how = "with --global" if scope.is_global else "in link mode"
    for bundle in dict.fromkeys(bundles):
        print(
            f"note: the repo notes of {bundle.name} are not installed {how}; they are in the "
            f"source at {bundle.directory}/{NOTES_DIRECTORY}/ (read them with "
            f"`skill-tools notes show {bundle.canonical_id}`)",
            file=sys.stderr,
        )


def _forget_referrers(store: Store, root: Path, install_paths: Sequence[str]) -> None:
    """Best effort: a record left behind is dropped by `store gc` once no link exists."""

    try:
        store.remove_referrers(root, install_paths)
    except (InstallError, OSError) as exc:
        print(
            f"warning: could not update the skill store's referrer records: {exc}",
            file=sys.stderr,
        )


def _selector_matches(entries: Sequence[dict], selector: str) -> list[dict]:
    for key in ("canonicalId", "installPath", "bundleName"):
        matches = [entry for entry in entries if entry[key] == selector]
        if matches:
            return matches
    return []


def managed_skill_selectors(scope: InstallScope, selectors: Sequence[str]) -> list[str]:
    """The selectors that match a skill managed in ``scope`` (``--all-projects`` targeting)."""

    entries = _managed_entries(scope)
    return [selector for selector in selectors if _selector_matches(entries, selector)]


def _select_managed_entries(entries: Sequence[dict], selectors: Sequence[str]) -> tuple[dict, ...]:
    if not selectors:
        return tuple(entries)
    selected: list[dict] = []
    for selector in selectors:
        matches = _selector_matches(entries, selector)
        if not matches:
            raise InstallError(f"no managed installation matches {selector!r}")
        if len({entry["canonicalId"] for entry in matches}) > 1:
            raise InstallError(f"managed installation selector is ambiguous: {selector!r}")
        selected.extend(entry for entry in matches if entry not in selected)
    return tuple(selected)


def _managed_entries(scope: InstallScope) -> list[dict]:
    with _project_install_lock(scope.root, state_dir=scope.state_dir):
        recover_transaction(scope.root, state_dir=scope.state_dir)
        return load_project_manifest(scope.root, state_dir=scope.state_dir)["entries"]


_UNMANAGED_PREVIEW = 5


def _print_unmanaged_notice(target: Path, entry: dict, verb: str, *, force: bool) -> None:
    """Announce files outside the manifest (e.g. .venv/) that go away with the directory."""

    extra = [
        path
        for path in unmanaged_paths(target, entry)
        # Without --force the command stops rather than lose a repo note.
        if force or not (path == NOTES_DIRECTORY or is_note_path(path))
    ]
    if not extra:
        return
    shown = ", ".join(extra[:_UNMANAGED_PREVIEW])
    more = (
        f", ... (+{len(extra) - _UNMANAGED_PREVIEW} more)"
        if len(extra) > _UNMANAGED_PREVIEW
        else ""
    )
    print(f"  note: unmanaged files will be {verb}: {shown}{more}")


def _missing_hint(entry: dict) -> str:
    """How to put a vanished installation back, or stop managing it."""

    name = entry["canonicalId"]
    if entry["mode"] == "link":
        restore = f"`skill-tools skills install --overwrite {name}` re-creates the link"
    else:
        restore = f"`skill-tools skills update --force {name}` reinstalls it"
    return f"{restore}; `skill-tools skills remove {name}` stops managing it"
