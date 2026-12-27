"""Local side of telemetry: ``<state directory>/telemetry/``.

- ``outbox/<id>.json``: one waiting record per file. Files are written whole and
  only ever deleted, so concurrent commands need no lock; a record two of them
  send at once is stored once by the API.
- ``sent.jsonl``: every record that left the outbox after a request, for the user to read.
- ``install_id``: a random id for this machine's skill-tools.
- ``state.json``: when consent was first seen, when the notice was shown, and when
  sending may be tried again.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import telemetry_dir
from .records import RECORD_MAX_BYTES, encode

MAX_PENDING = 1000
BATCH_MAX_RECORDS = 10
"""The API takes 50, but answers in proportion to the count; 10 stay well below the timeout."""
BATCH_MAX_BYTES = 64 * 1024 - 64
"""The API's 64 KB limit, less the ``{"records":[...]}`` around the records."""
SENT_MAX_BYTES = 1_000_000

_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


@dataclass(frozen=True)
class Pending:
    path: Path
    record: dict[str, Any]


def outbox_dir() -> Path:
    return telemetry_dir() / "outbox"


def _write_whole(path: Path, data: bytes) -> None:
    """Write through a temporary file, so a reader never sees a partial one."""

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temporary, path)
    except OSError:
        Path(temporary).unlink(missing_ok=True)
        raise


# --- install id -------------------------------------------------------------


def _read_install_id(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text if _UUID.fullmatch(text) else None


def known_install_id() -> str | None:
    """This machine's id when it has one; never creates it."""

    return _read_install_id(telemetry_dir() / "install_id")


def install_id() -> str:
    """The random id, created on first use. Concurrent first uses agree on one."""

    path = telemetry_dir() / "install_id"
    found = _read_install_id(path)
    if found:
        return found
    created = str(uuid.uuid4())
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        # Another command is between creating and writing it, or it is damaged.
        for _ in range(20):
            found = _read_install_id(path)
            if found:
                return found
            time.sleep(0.01)
        _write_whole(path, created.encode("ascii"))
        return created
    try:
        os.write(fd, created.encode("ascii"))
    finally:
        os.close(fd)
    return created


# --- outbox -----------------------------------------------------------------


def add(record: dict[str, Any]) -> None:
    _write_whole(outbox_dir() / f"{record['id']}.json", encode(record))


def pending() -> list[Path]:
    """Waiting records, oldest first."""

    found = []
    try:
        for path in outbox_dir().glob("*.json"):
            try:
                found.append((path.stat().st_mtime_ns, path.name, path))
            except OSError:
                continue  # sent by another command meanwhile
    except OSError:
        return []
    return [path for _, _, path in sorted(found)]


def pending_count() -> int:
    return len(pending())


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def clear() -> None:
    """Delete every waiting record; raises when one stays."""

    for path in pending():
        path.unlink(missing_ok=True)


def prune() -> None:
    """Drop the oldest records beyond ``MAX_PENDING``."""

    for path in pending()[:-MAX_PENDING]:
        _remove(path)


def next_batch() -> list[Pending]:
    """The oldest records that fit one request. Files that cannot be a record are deleted."""

    batch: list[Pending] = []
    size = 0
    for path in pending():
        if len(batch) == BATCH_MAX_RECORDS:
            break
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        try:
            record = json.loads(raw)
        except ValueError:
            record = None
        if (
            not isinstance(record, dict)
            or record.get("id") != path.stem
            or len(raw) > RECORD_MAX_BYTES
        ):
            _remove(path)
            continue
        if size + len(raw) + 1 > BATCH_MAX_BYTES:
            break
        size += len(raw) + 1
        batch.append(Pending(path, record))
    return batch


def settle(item: Pending, error: str | None = None) -> None:
    """Log a record the API has answered for, and take it out of the outbox."""

    entry = {"settled_at": int(time.time()), "status": "rejected" if error else "sent"}
    if error:
        entry["error"] = error
    try:
        _append_sent({**entry, "record": item.record})
    except OSError:
        pass
    _remove(item.path)


def _append_sent(entry: dict[str, Any]) -> None:
    path = telemetry_dir() / "sent.jsonl"
    line = encode(entry) + b"\n"
    try:
        if path.stat().st_size + len(line) > SENT_MAX_BYTES:
            os.replace(path, path.with_name("sent.1.jsonl"))
    except OSError:
        pass
    with path.open("ab") as handle:
        handle.write(line)


# --- state ------------------------------------------------------------------


def read_state() -> dict[str, Any]:
    try:
        data = json.loads((telemetry_dir() / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(state: dict[str, Any]) -> None:
    _write_whole(telemetry_dir() / "state.json", encode(state))
