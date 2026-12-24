"""Record managed scopes and skill/hook/template events after a command has succeeded.

The CLI layer (not ``installer``) calls these, so store placements done through
the installer are never counted as project installs. Every call runs after the
project/store lock is released, and a failure only prints a warning: the ledger
and the event record are auxiliary and never change a command's outcome.

The same events are queued for telemetry. That is switched separately
(``telemetry.enabled``), so it also happens with ``projects.record: false``.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from ..config import projects_recording_enabled
from ..install.manifest import MANIFEST_RELATIVE_PATH
from ..install.scope import InstallScope, is_home_or_ancestor
from ..projects import Event, record_event, record_scope, source_label
from ..telemetry import queue_event
from ..templates.install import TemplateOperation
from ..templates.lock import has_template_lock

_HOOK_INSTALL_VERBS = {"install", "seed", "keep-seed", "register"}
_HOOK_REMOVE_VERBS = {"remove", "unregister"}


@dataclass(frozen=True)
class SkillChange:
    """One skill operation to record: ``install`` / ``reinstall`` / ``update`` / ``remove``."""

    operation: str
    canonical_id: str
    mode: str | None
    source: Mapping[str, str] | None
    version: str | None = None
    """``meta.version`` now in place (the removed one for ``remove``)."""


def _enabled() -> bool:
    return projects_recording_enabled()[0]


def _is_managed_scope(scope: InstallScope) -> bool:
    """False for a home-rooted project (the old per-home manifest), which is never recorded."""

    try:
        return scope.is_global or not is_home_or_ancestor(scope.root)
    except OSError:
        return False


def _warn(message: str | None) -> None:
    if message is not None:
        print(message, file=sys.stderr)


def _record(event: Event) -> None:
    """Append to the local record and queue for telemetry, each when it is on."""

    event = replace(event, at=time.time())
    if _enabled():
        _warn(record_event(event))
    queue_event(event)


def _holds_something(scope: InstallScope) -> bool:
    """True with a manifest or, in a project, a templates lock (all a fresh clone has)."""

    try:
        return (scope.state_dir / MANIFEST_RELATIVE_PATH.name).is_file() or (
            not scope.is_global and has_template_lock(scope.root)
        )
    except OSError:
        return False


def touch_scope(scope: InstallScope) -> None:
    """Register the scope / refresh its last-seen time when it has a manifest or templates."""

    if not _enabled() or not _is_managed_scope(scope) or not _holds_something(scope):
        return
    _warn(record_scope(None if scope.is_global else scope.root))


def _scope_fields(scope: InstallScope) -> tuple[str, Path | None]:
    return ("global", None) if scope.is_global else ("project", scope.root)


def record_skill_changes(scope: InstallScope, changes: Iterable[SkillChange]) -> None:
    """One event per skill (canonical ID); a skill placed in several targets counts once."""

    if not _is_managed_scope(scope):
        return
    kind, root = _scope_fields(scope)
    seen: set[tuple[str, str]] = set()
    for change in changes:
        key = (change.operation, change.canonical_id)
        if key in seen:
            continue
        seen.add(key)
        _record(
            Event(
                kind="skill",
                operation=change.operation,
                id=change.canonical_id,
                scope=kind,
                root=root,
                mode=change.mode,
                source=source_label(change.source),
                version=change.version,
            )
        )


def record_store_updates(
    versions: Mapping[str, str | None], source: Mapping[str, str] | None
) -> None:
    """``store update``: one ``store``-scope event per refreshed entry whose files changed.

    ``versions`` maps each canonical ID to its new version.
    """

    for canonical_id, version in versions.items():
        _record(
            Event(
                kind="skill",
                operation="update",
                id=canonical_id,
                scope="store",
                source=source_label(source),
                version=version,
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

    if not _is_managed_scope(scope):
        return
    kind, root = _scope_fields(scope)
    for (hook_id, agent), operation in hook_operations(actions).items():
        _record(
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


def record_template_changes(scope: InstallScope, operations: Iterable[TemplateOperation]) -> None:
    """One event per template that a templates command installed, updated, or removed."""

    if not _is_managed_scope(scope):
        return
    kind, root = _scope_fields(scope)
    for item in operations:
        _record(
            Event(
                kind="template",
                operation=item.operation,
                id=item.name,
                scope=kind,
                root=root,
                source=source_label(item.source),
                version=item.version,
            )
        )
