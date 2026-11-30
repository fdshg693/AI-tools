"""The per-machine ledger of scopes skill-tools manages (``projects.json``).

The ledger only knows *where* skill-tools has worked: each project root (as a
resolved absolute path) and the ``global`` scope, with the first and last time
they were seen. What is installed there is always read from that scope's own
manifest, so the manifest stays the single source of truth.

Updates take a dedicated lock (``projects.lock`` beside the ledger). Callers
take it only after releasing the project/store lock, so it never nests inside
the existing store -> project lock order.

Writers that record as a side effect use ``record_scope``: any failure becomes
a warning string and never changes the command's outcome. Commands that show
the ledger use ``load_ledger`` and let ``LedgerError`` (a ``ConfigError``, exit
code 2) surface.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..config import projects_ledger_path
from ..fs_links import is_link_like, same_path
from ..models import ConfigError, SkillToolsError

LEDGER_SCHEMA_VERSION = 1
LOCK_FILE = "projects.lock"
PROJECT_SCOPE = "project"
GLOBAL_SCOPE = "global"


class LedgerError(ConfigError):
    """The ledger or event record is unreadable, invalid, or from a newer skill-tools."""


@dataclass(frozen=True)
class LedgerEntry:
    """One managed scope: a project root, or the global scope (``root`` is None)."""

    scope: str
    root: Path | None
    first_seen_at: float
    last_seen_at: float

    def matches(self, root: Path | None) -> bool:
        if root is None or self.root is None:
            return root is None and self.root is None
        return same_path(self.root, root)

    def to_json(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"scope": self.scope}
        if self.root is not None:
            payload["root"] = str(self.root)
        payload["firstSeenAt"] = self.first_seen_at
        payload["lastSeenAt"] = self.last_seen_at
        return payload


def _timestamp(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LedgerError(f"projects ledger has an invalid {label}")
    return float(value)


def _entry_from_json(value: object) -> LedgerEntry:
    if not isinstance(value, dict):
        raise LedgerError("projects ledger contains an invalid record")
    scope = value.get("scope")
    if scope == PROJECT_SCOPE:
        keys = {"scope", "root", "firstSeenAt", "lastSeenAt"}
    elif scope == GLOBAL_SCOPE:
        keys = {"scope", "firstSeenAt", "lastSeenAt"}
    else:
        raise LedgerError(f"projects ledger has an unknown scope: {scope!r}")
    if set(value) != keys:
        raise LedgerError("projects ledger contains an invalid record")
    root: Path | None = None
    if scope == PROJECT_SCOPE:
        raw = value["root"]
        if not isinstance(raw, str) or not raw or not Path(raw).is_absolute():
            raise LedgerError("projects ledger root must be an absolute path")
        root = Path(raw)
    return LedgerEntry(
        scope=scope,
        root=root,
        first_seen_at=_timestamp(value["firstSeenAt"], "firstSeenAt"),
        last_seen_at=_timestamp(value["lastSeenAt"], "lastSeenAt"),
    )


def _resolve_path(path: Path | None) -> Path:
    return projects_ledger_path() if path is None else path


def normalize_root(root: Path | None) -> Path | None:
    """Resolved absolute project root, or None for the global scope."""

    return None if root is None else Path(root).expanduser().resolve()


def load_ledger(path: Path | None = None) -> tuple[LedgerEntry, ...]:
    """Every recorded scope. A missing ledger is empty; anything unusable raises."""

    path = _resolve_path(path)
    if is_link_like(path):
        raise LedgerError(f"projects ledger must not be a symlink: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ()
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LedgerError(f"projects ledger is unreadable: {path}: {exc}") from exc
    if (
        not isinstance(raw, dict)
        or set(raw) != {"schemaVersion", "scopes"}
        or raw["schemaVersion"] != LEDGER_SCHEMA_VERSION
        or not isinstance(raw["scopes"], list)
    ):
        raise LedgerError(f"projects ledger is invalid or from a newer skill-tools: {path}")
    return tuple(_entry_from_json(item) for item in raw["scopes"])


def _write_ledger(path: Path, entries: Iterable[LedgerEntry]) -> None:
    if is_link_like(path):
        raise LedgerError(f"projects ledger must not be a symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    payload = {
        "schemaVersion": LEDGER_SCHEMA_VERSION,
        "scopes": [entry.to_json() for entry in entries],
    }
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise LedgerError(f"could not write projects ledger: {exc}") from exc


@contextmanager
def _ledger_lock(path: Path) -> Iterator[None]:
    """Exclusive lock on ``projects.lock`` beside the ledger (never the project lock)."""

    lock_path = path.parent / LOCK_FILE
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if is_link_like(lock_path):
        raise LedgerError(f"projects ledger lock must not be a symlink: {lock_path}")
    with lock_path.open("a+b") as lock_file:
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt

            if lock_file.read(1) == b"":
                lock_file.write(b"0")
                lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def touch_scope(
    root: Path | None, *, now: float | None = None, path: Path | None = None
) -> LedgerEntry:
    """Register a scope or refresh its ``lastSeenAt``. ``root=None`` is the global scope."""

    return touch_scopes([root], now=now, path=path)[0]


def touch_scopes(
    roots: Iterable[Path | None], *, now: float | None = None, path: Path | None = None
) -> tuple[LedgerEntry, ...]:
    """``touch_scope`` for several scopes under one lock and one write (``projects scan``)."""

    path = _resolve_path(path)
    targets = [normalize_root(root) for root in roots]
    now = time.time() if now is None else now
    results: list[LedgerEntry] = []
    if not targets:
        return ()
    try:
        with _ledger_lock(path):
            entries = list(load_ledger(path))
            for root in targets:
                for index, entry in enumerate(entries):
                    if entry.matches(root):
                        entries[index] = replace(entry, last_seen_at=max(entry.last_seen_at, now))
                        results.append(entries[index])
                        break
                else:
                    added = LedgerEntry(
                        scope=GLOBAL_SCOPE if root is None else PROJECT_SCOPE,
                        root=root,
                        first_seen_at=now,
                        last_seen_at=now,
                    )
                    entries.append(added)
                    results.append(added)
            _write_ledger(path, entries)
    except OSError as exc:
        raise LedgerError(f"could not update projects ledger: {exc}") from exc
    return tuple(results)


def forget_scopes(
    roots: Iterable[Path | None], *, path: Path | None = None
) -> tuple[LedgerEntry, ...]:
    """Remove the given scopes; returns the entries that were removed."""

    path = _resolve_path(path)
    targets = [normalize_root(root) for root in roots]
    try:
        with _ledger_lock(path):
            entries = load_ledger(path)
            removed = tuple(e for e in entries if any(e.matches(t) for t in targets))
            if removed:
                _write_ledger(path, (e for e in entries if e not in removed))
    except OSError as exc:
        raise LedgerError(f"could not update projects ledger: {exc}") from exc
    return removed


def record_scope(
    root: Path | None, *, now: float | None = None, path: Path | None = None
) -> str | None:
    """``touch_scope`` for side-effect recording: returns a warning instead of raising."""

    try:
        touch_scope(root, now=now, path=path)
    except (SkillToolsError, OSError) as exc:
        return f"warning: projects ledger was not updated: {exc}"
    return None
