"""Install counts per skill, hook, or template on this machine: ``skill-tools projects report``.

A rough indicator of which skills are used, from what skill-tools already
keeps: never whether a skill was actually invoked.

- **current**: scopes whose manifest manages the ID now (projects and global
  apart). Read from every ledger scope's manifest each time, never derived
  from events: events miss installs from before the ledger and removals made
  by hand. One scope counts once, however many targets (or agents, for hooks)
  it placed the ID in. Templates are read from ``skill-tools.templates.lock``
  instead of the manifest, and have no global scope.
- **unmanaged**: scopes holding an unmanaged copy that unmanaged discovery
  matched to the ID (``identical``, or ``modified`` with a single same-named
  candidate). One scope counts once.
- **installs / removes / updates**: ``install`` / ``remove`` / ``update``
  events in the ``project`` and ``global`` scopes. ``reinstall``, ``skills adopt`` and
  the ``store`` scope are not counted.

The unit is the canonical ID (the hook id for hooks, the name for templates): a skill whose canonical
ID changed counts as two skills. Nothing here holds a path, so the JSON form
can be shared or summed across machines.
"""

from __future__ import annotations

import datetime as _dt
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ..install.scope import InstallScope
from ..install.state import load_project_manifest
from ..install.unmanaged import IDENTICAL, MODIFIED
from ..models import SkillToolsError
from ..templates.lock import load_template_lock
from .events import Event
from .fleet import SCOPE_OK, FleetScope, ledger_scopes
from .ledger import GLOBAL_SCOPE, PROJECT_SCOPE

KINDS = ("skill", "hook", "template")
SORT_KEYS = ("current", "total", "name")
COUNTED_OPERATIONS = ("install", "remove", "update")
COUNTED_SCOPES = (PROJECT_SCOPE, GLOBAL_SCOPE)
SKIP_UNREADABLE = "unreadable"


@dataclass
class ReportRow:
    """The counts of one canonical ID (or hook id)."""

    id: str
    project: int = 0
    global_: int = 0
    unmanaged: int | None = None
    """None when not counted (``--offline``, hooks, or templates)."""
    installs: int = 0
    removes: int = 0
    updates: int = 0
    in_catalog: bool | None = None
    """None when the catalog was not read (``--offline``)."""

    @property
    def current(self) -> int:
        return self.project + self.global_

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "current": {"project": self.project, "global": self.global_, "total": self.current},
            "unmanaged": self.unmanaged,
            "installs": self.installs,
            "removes": self.removes,
            "updates": self.updates,
            "inCatalog": self.in_catalog,
        }


@dataclass
class CurrentCounts:
    """Per-ID scope counts from the manifests, and the scopes that could not be read."""

    project: dict[str, int] = field(default_factory=dict)
    global_: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    """Skip reason (``missing`` / ``no-manifest`` / ``unreadable``) -> number of scopes."""
    usable: list[FleetScope] = field(default_factory=list)
    """Scopes whose manifest was read (for the unmanaged scan)."""

    def total(self, identifier: str) -> int:
        return self.project.get(identifier, 0) + self.global_.get(identifier, 0)

    def skipped_message(self) -> str | None:
        if not self.skipped:
            return None
        parts = ", ".join(f"{n} {reason}" for reason, n in sorted(self.skipped.items()))
        count = sum(self.skipped.values())
        return (
            f"warning: {count} ledger scope(s) not counted ({parts}); "
            "`skill-tools projects list` shows them"
        )


def managed_ids(manifest: Mapping[str, Any], kind: str) -> set[str]:
    """The IDs a manifest manages: canonical IDs for skills, hook ids for hooks."""

    if kind == "hook":
        return {str(entry["hookId"]) for entry in manifest.get("hooks", ())}
    return {str(entry["canonicalId"]) for entry in manifest.get("entries", ())}


def _scope_ids(scope: InstallScope, kind: str) -> set[str]:
    if kind == "template":
        return {entry["name"] for entry in load_template_lock(scope.root).values()}
    return managed_ids(load_project_manifest(scope.root, state_dir=scope.state_dir), kind)


def count_current(kind: str, items: Iterable[FleetScope] | None = None) -> CurrentCounts:
    """Read every ledger scope's manifest or templates lock (without locking or recovering anything)."""

    counts = CurrentCounts()
    for item in ledger_scopes() if items is None else items:
        if kind == "template" and item.entry.root is None:
            continue
        if item.status != SCOPE_OK or item.scope is None:
            counts.skipped[item.status] = counts.skipped.get(item.status, 0) + 1
            continue
        try:
            identifiers = _scope_ids(item.scope, kind)
        except (SkillToolsError, OSError):
            counts.skipped[SKIP_UNREADABLE] = counts.skipped.get(SKIP_UNREADABLE, 0) + 1
            continue
        counts.usable.append(item)
        target = counts.global_ if item.scope.is_global else counts.project
        for identifier in identifiers:
            target[identifier] = target.get(identifier, 0) + 1
    return counts


def unmanaged_ids(skills: Iterable[Any]) -> set[str]:
    """The canonical IDs one scope holds an unmanaged copy of (``UnmanagedSkill`` items).

    A ``modified`` copy with several same-named candidates cannot be attributed
    to one skill and is left out.
    """

    result: set[str] = set()
    for item in skills:
        if item.status == IDENTICAL or (item.status == MODIFIED and len(item.candidates) == 1):
            result.add(item.candidates[0])
    return result


def parse_since(value: str) -> float:
    """``YYYY-MM-DD`` -> the timestamp of that day's local midnight."""

    try:
        day = _dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"--since must be YYYY-MM-DD: {value!r}") from exc
    return _dt.datetime(day.year, day.month, day.day).timestamp()


def build_report(
    kind: str,
    current: CurrentCounts,
    events: Iterable[Event],
    *,
    since: float | None = None,
    unmanaged: Mapping[str, int] | None = None,
    catalog: Iterable[str] | None = None,
) -> list[ReportRow]:
    """One row per ID seen in a manifest, an event, an unmanaged copy, or the catalog."""

    rows: dict[str, ReportRow] = {}

    def row(identifier: str) -> ReportRow:
        if identifier not in rows:
            rows[identifier] = ReportRow(identifier)
        return rows[identifier]

    for identifier, n in current.project.items():
        row(identifier).project = n
    for identifier, n in current.global_.items():
        row(identifier).global_ = n
    for event in events:
        if event.kind != kind or event.scope not in COUNTED_SCOPES:
            continue
        if event.operation not in COUNTED_OPERATIONS:
            continue
        if since is not None and event.at < since:
            continue
        target = row(event.id)
        if event.operation == "install":
            target.installs += 1
        elif event.operation == "remove":
            target.removes += 1
        else:
            target.updates += 1
    if unmanaged is not None:
        for identifier, n in unmanaged.items():
            row(identifier).unmanaged = n
    if catalog is not None:
        known = set(catalog)
        for identifier in known:
            row(identifier)
        for identifier, item in rows.items():
            item.in_catalog = identifier in known
    if unmanaged is not None:
        for item in rows.values():
            if item.unmanaged is None:
                item.unmanaged = 0
    return list(rows.values())


def sort_rows(rows: Iterable[ReportRow], key: str = "current") -> list[ReportRow]:
    """``current`` / ``total`` (installs) descending, ties by ID; ``name`` by ID."""

    if key == "name":
        return sorted(rows, key=lambda r: r.id)
    if key == "total":
        return sorted(rows, key=lambda r: (-r.installs, -r.current, r.id))
    return sorted(rows, key=lambda r: (-r.current, -(r.unmanaged or 0), -r.installs, r.id))


def report_payload(
    kind: str,
    rows: Iterable[ReportRow],
    *,
    since: str | None,
    offline: bool,
    skipped_scopes: int,
    skipped_events: int,
) -> dict[str, Any]:
    """The ``--json`` document: IDs and numbers only (no paths, no source location)."""

    return {
        "kind": kind,
        "since": since,
        "offline": offline,
        "skippedScopes": skipped_scopes,
        "skippedEvents": skipped_events,
        "items": [item.to_json() for item in rows],
    }
