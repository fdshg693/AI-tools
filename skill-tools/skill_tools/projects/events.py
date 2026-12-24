"""Append-only record of skill, hook, and template operations (``events.jsonl``).

One JSON object per line. Lines are only ever appended, never rewritten, so
concurrent runs cannot drop each other's records. Each append is a single
``write`` on an ``O_APPEND`` descriptor, made while holding ``events.lock``
beside the record: on Windows an append is a seek plus a write, so two
processes could otherwise overwrite each other's line. The lock is separate
from ``projects.lock`` (appends never wait for a ledger update) and is taken
without blocking, retried for about two seconds; when it cannot be taken the
event is not recorded and the caller only warns. It is taken after the
store/project locks are released, so it never joins that lock order.

The record carries no file contents and no local source path: a local source is
recorded as ``local``, a GitHub source as ``owner/repository``. Project scopes
keep their absolute root, so the file itself is machine-local and never leaves
the machine; ``telemetry`` sends separate records without the path.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..config import events_path
from ..fs_links import is_link_like
from ..models import SkillToolsError
from .ledger import LedgerError, normalize_root

EVENTS_SCHEMA_VERSION = 1
LOCK_FILE = "events.lock"
LOCK_TIMEOUT_SECONDS = 2.0
_LOCK_RETRY_SECONDS = 0.05
KINDS = ("skill", "hook", "template")
VERSIONED_KINDS = ("skill", "template")
OPERATIONS = ("install", "reinstall", "update", "remove", "adopt")
SCOPES = ("project", "global", "store")
MODES = ("copy", "link")


class EventsError(LedgerError):
    """An event is invalid, or the event record cannot be read or appended to."""


@dataclass(frozen=True)
class Event:
    """One operation on a skill (canonical ID), a hook (hook id x agent), or a template (name)."""

    kind: str
    operation: str
    id: str
    scope: str
    at: float = 0.0
    root: Path | None = None
    """Project root; only for ``scope == "project"``."""
    agent: str | None = None
    """Hook agent; only for ``kind == "hook"``."""
    mode: str | None = None
    """``copy`` / ``link`` placement; only for skills."""
    source: str | None = None
    """``local`` or ``owner/repository``."""
    version: str | None = None
    """The skill's ``meta.version`` or the template's version (the removed one for ``remove``);
    not for hooks."""

    def validate(self) -> None:
        if self.kind not in KINDS:
            raise EventsError(f"unknown event kind: {self.kind!r}")
        if self.operation not in OPERATIONS:
            raise EventsError(f"unknown event operation: {self.operation!r}")
        if not isinstance(self.id, str) or not self.id:
            raise EventsError("event id must be a non-empty string")
        if self.scope not in SCOPES:
            raise EventsError(f"unknown event scope: {self.scope!r}")
        if isinstance(self.at, bool) or not isinstance(self.at, (int, float)):
            raise EventsError("event time must be a number")
        if (self.scope == "project") != (self.root is not None):
            raise EventsError("event root is required for, and only for, the project scope")
        if self.root is not None and not Path(self.root).is_absolute():
            raise EventsError("event root must be an absolute path")
        if (self.kind == "hook") != (self.agent is not None):
            raise EventsError("event agent is required for, and only for, hooks")
        if self.agent is not None and (not isinstance(self.agent, str) or not self.agent):
            raise EventsError("event agent must be a non-empty string")
        if self.mode is not None and (self.kind != "skill" or self.mode not in MODES):
            raise EventsError(f"invalid event mode: {self.mode!r}")
        if self.source is not None and (not isinstance(self.source, str) or not self.source):
            raise EventsError("event source must be a non-empty string")
        if self.version is not None and (
            self.kind not in VERSIONED_KINDS
            or not isinstance(self.version, str)
            or not self.version
        ):
            raise EventsError(f"invalid event version: {self.version!r}")

    def to_json(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schemaVersion": EVENTS_SCHEMA_VERSION,
            "at": self.at,
            "kind": self.kind,
            "operation": self.operation,
            "id": self.id,
            "scope": self.scope,
        }
        optional = {
            "root": None if self.root is None else str(self.root),
            "agent": self.agent,
            "mode": self.mode,
            "source": self.source,
            "version": self.version,
        }
        payload.update({key: value for key, value in optional.items() if value is not None})
        return payload


_REQUIRED_KEYS = {"schemaVersion", "at", "kind", "operation", "id", "scope"}
_OPTIONAL_KEYS = {"root", "agent", "mode", "source", "version"}


def _event_from_json(value: object) -> Event:
    if not isinstance(value, dict):
        raise EventsError("event is not a JSON object")
    if value.get("schemaVersion") != EVENTS_SCHEMA_VERSION:
        raise EventsError("event is from a newer skill-tools or has no schemaVersion")
    keys = set(value)
    if not keys >= _REQUIRED_KEYS or not keys <= _REQUIRED_KEYS | _OPTIONAL_KEYS:
        raise EventsError("event has missing or unknown fields")
    root = value.get("root")
    if root is not None and not isinstance(root, str):
        raise EventsError("event root must be a string")
    event = Event(
        kind=value["kind"],
        operation=value["operation"],
        id=value["id"],
        scope=value["scope"],
        at=value["at"],
        root=None if root is None else Path(root),
        agent=value.get("agent"),
        mode=value.get("mode"),
        source=value.get("source"),
        version=value.get("version"),
    )
    event.validate()
    return event


def source_label(descriptor: Mapping[str, str] | None) -> str | None:
    """The source as events record it: ``local`` (never the path) or ``owner/repository``."""

    if not descriptor:
        return None
    source_type = descriptor.get("type")
    if source_type == "local":
        return "local"
    if source_type == "github":
        owner, repository = descriptor.get("owner"), descriptor.get("repository")
        if owner and repository:
            return f"{owner}/{repository}"
    return None


def _resolve_path(path: Path | None) -> Path:
    return events_path() if path is None else path


def _try_lock(lock_file) -> bool:
    if os.name == "nt":
        import msvcrt

        try:
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(lock_file) -> None:
    if os.name == "nt":
        import msvcrt

        lock_file.seek(0)
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


@contextmanager
def _append_lock(path: Path) -> Iterator[None]:
    """Exclusive ``events.lock`` beside the record, retried briefly without blocking."""

    lock_path = path.parent / LOCK_FILE
    if is_link_like(lock_path):
        raise EventsError(f"event record lock must not be a symlink: {lock_path}")
    with lock_path.open("a+b") as lock_file:
        if os.name == "nt":
            lock_file.seek(0)
            if lock_file.read(1) == b"":
                lock_file.write(b"0")
                lock_file.flush()
            lock_file.seek(0)
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while not _try_lock(lock_file):
            if time.monotonic() >= deadline:
                raise EventsError(f"event record is locked by another process: {lock_path}")
            time.sleep(_LOCK_RETRY_SECONDS)
        try:
            yield
        finally:
            _unlock(lock_file)


def append_event(event: Event, *, path: Path | None = None) -> Event:
    """Append one event (stamped with the current time when ``at`` is 0) as one line."""

    path = _resolve_path(path)
    if not event.at:
        event = replace(event, at=time.time())
    if event.root is not None:
        event = replace(event, root=normalize_root(event.root))
    event.validate()
    line = (json.dumps(event.to_json(), ensure_ascii=False) + "\n").encode("utf-8")
    if is_link_like(path):
        raise EventsError(f"event record must not be a symlink: {path}")
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _append_lock(path):
            descriptor = os.open(path, flags, 0o644)
            try:
                written = os.write(descriptor, line)
            finally:
                os.close(descriptor)
    except OSError as exc:
        raise EventsError(f"could not append to event record: {path}: {exc}") from exc
    if written != len(line):
        raise EventsError(f"event record write was cut short: {path}")
    return event


def read_events(*, path: Path | None = None) -> tuple[Event, ...]:
    """Every recorded event in order. A missing record is empty.

    A last line without a trailing newline is a write still in progress (or one
    a crash cut off) and is skipped; any other unusable line raises.
    """

    path = _resolve_path(path)
    if is_link_like(path):
        raise EventsError(f"event record must not be a symlink: {path}")
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return ()
    except (OSError, UnicodeDecodeError) as exc:
        raise EventsError(f"event record is unreadable: {path}: {exc}") from exc
    lines = text.split("\n")
    # The final element is "" after a trailing newline, or an unfinished line.
    events: list[Event] = []
    for number, line in enumerate(lines[:-1], start=1):
        if not line.strip():
            continue
        try:
            events.append(_event_from_json(json.loads(line)))
        except json.JSONDecodeError as exc:
            raise EventsError(f"event record line {number} is not JSON: {path}") from exc
        except EventsError as exc:
            raise EventsError(f"event record line {number}: {exc}: {path}") from exc
    return tuple(events)


def read_events_lenient(*, path: Path | None = None) -> tuple[tuple[Event, ...], int]:
    """``(events, skipped)``: like ``read_events`` but an unusable line is counted, not raised.

    For aggregation (``skill-tools projects report``), where one broken line must not
    stop the whole count. An unreadable file still raises ``EventsError``.
    """

    path = _resolve_path(path)
    if is_link_like(path):
        raise EventsError(f"event record must not be a symlink: {path}")
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return (), 0
    except OSError as exc:
        raise EventsError(f"event record is unreadable: {path}: {exc}") from exc
    events: list[Event] = []
    skipped = 0
    for line in text.split("\n")[:-1]:
        if not line.strip():
            continue
        try:
            events.append(_event_from_json(json.loads(line)))
        except (json.JSONDecodeError, EventsError, TypeError, ValueError):
            skipped += 1
    return tuple(events), skipped


def record_event(event: Event, *, path: Path | None = None) -> str | None:
    """``append_event`` for side-effect recording: returns a warning instead of raising."""

    try:
        append_event(event, path=path)
    except (SkillToolsError, OSError) as exc:
        return f"warning: event was not recorded: {exc}"
    return None
