"""Record managed scopes and skill/hook events after a command has succeeded.

The CLI layer (not ``installer``) calls these, so store placements done through
the installer are never counted as project installs. Every call runs after the
project/store lock is released, and a failure only prints a warning: the ledger
and the event record are auxiliary and never change a command's outcome.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..config import projects_recording_enabled
from ..install.manifest import MANIFEST_RELATIVE_PATH
from ..install.scope import InstallScope, is_home_or_ancestor
from ..projects import Event, record_event, record_scope, source_label

_HOOK_INSTALL_VERBS = {"install", "seed", "keep-seed", "register"}
_HOOK_REMOVE_VERBS = {"remove", "unregister"}


@dataclass(frozen=True)
class SkillChange:
    """One skill operation to record: ``install`` / ``reinstall`` / ``update`` / ``remove``."""

    operation: str
    canonical_id: str
    mode: str | None
    source: Mapping[str, str] | None


def _enabled() -> bool:
    return projects_recording_enabled()[0]


def _recordable(scope: InstallScope) -> bool:
    """Recording is on and the scope is no home-rooted project (the old per-home manifest)."""

    if not _enabled():
        return False
    try:
        return scope.is_global or not is_home_or_ancestor(scope.root)
    except OSError:
        return False


def _warn(message: str | None) -> None:
    if message is not None:
        print(message, file=sys.stderr)


def _manifest_exists(scope: InstallScope) -> bool:
    try:
        return (scope.state_dir / MANIFEST_RELATIVE_PATH.name).is_file()
    except OSError:
        return False


def touch_scope(scope: InstallScope) -> None:
    """Register the scope / refresh its last-seen time when it has a manifest."""

    if not _recordable(scope) or not _manifest_exists(scope):
        return
    _warn(record_scope(None if scope.is_global else scope.root))


def _scope_fields(scope: InstallScope) -> tuple[str, Path | None]:
    return ("global", None) if scope.is_global else ("project", scope.root)


def record_skill_changes(scope: InstallScope, changes: Iterable[SkillChange]) -> None:
    """One event per skill (canonical ID); a skill placed in several targets counts once."""

    if not _recordable(scope):
        return
    kind, root = _scope_fields(scope)
    seen: set[tuple[str, str]] = set()
    for change in changes:
        key = (change.operation, change.canonical_id)
        if key in seen:
            continue
        seen.add(key)
        _warn(
            record_event(
                Event(
                    kind="skill",
                    operation=change.operation,
                    id=change.canonical_id,
                    scope=kind,
                    root=root,
                    mode=change.mode,
                    source=source_label(change.source),
                )
            )
        )


def record_store_updates(canonical_ids: Sequence[str], source: Mapping[str, str] | None) -> None:
    """``store update``: one ``store``-scope event per refreshed entry whose files changed."""

    if not _enabled():
        return
    for canonical_id in dict.fromkeys(canonical_ids):
        _warn(
            record_event(
                Event(
                    kind="skill",
                    operation="update",
                    id=canonical_id,
                    scope="store",
                    source=source_label(source),
                )
            )
        )


def hook_operations(actions: Iterable[tuple[str, ...]]) -> dict[tuple[str, str], str]:
    """The operation per (hook id, agent) from a hooks command's printed actions.

    ``update`` / ``unchanged`` lines already merge an update's remove + install.
    A key with only remove/unregister lines was removed; any placement or
    registration line means it was newly installed (an already managed hook is
    refused by ``hooks install``, so there is no reinstall for hooks).
    """

    verbs: dict[tuple[str, str], set[str]] = {}
    for verb, *fields in actions:
        if len(fields) >= 2:
            verbs.setdefault((fields[0], fields[1]), set()).add(verb)
    operations: dict[tuple[str, str], str] = {}
    for key, seen in verbs.items():
        if "update" in seen:
            operations[key] = "update"
        elif "unchanged" in seen:
            continue
        elif seen & _HOOK_INSTALL_VERBS:
            operations[key] = "install"
        elif seen & _HOOK_REMOVE_VERBS:
            operations[key] = "remove"
    return operations


def record_hook_changes(
    scope: InstallScope,
    actions: Iterable[tuple[str, ...]],
    sources: Mapping[tuple[str, str], Mapping[str, str] | None],
) -> None:
    """One event per (hook id, agent) that was installed, updated, or removed."""

    if not _recordable(scope):
        return
    kind, root = _scope_fields(scope)
    for (hook_id, agent), operation in hook_operations(actions).items():
        _warn(
            record_event(
                Event(
                    kind="hook",
                    operation=operation,
                    id=hook_id,
                    scope=kind,
                    root=root,
                    agent=agent,
                    source=source_label(sources.get((hook_id, agent))),
                )
            )
        )
