"""Build the records the ingest API accepts (AI-infra: ``skill-tools-telemetry/lambda/handler.py``).

No record carries a file system path: a project is a salted hash, a local
source is ``local``. Texts are cut to the API's limits (UTF-8 bytes) here,
because the API rejects longer ones.
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from ..feedback.records import FbRecord
from ..feedback.versions import cli_version
from ..projects import Event
from ..projects.ledger import normalize_root

SCHEMA_VERSION = 1
USER_MAX_CHARS = 64
BODY_MAX_BYTES = 32 * 1024
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
RECORD_MAX_BYTES = 60 * 1024
"""Largest encoded record: one always fits a request (64 KB), whatever JSON escapes add."""


def encode(value: Any) -> bytes:
    """Compact UTF-8 JSON (``\\uXXXX`` would double the size of Japanese text)."""

    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def clip(text: str, limit: int) -> str:
    """At most ``limit`` UTF-8 bytes of ``text``, cut between characters."""

    return text.encode("utf-8", "replace")[:limit].decode("utf-8", "ignore")


def _optional(text: str | None, limit: int) -> str | None:
    return clip(text, limit) if text else None


def clean_user(user: str | None) -> str | None:
    """A name to send (``telemetry.user``, or the Git name for feedback), or None when empty.

    Control characters are removed, and at most 64 characters are kept.
    """

    if not user:
        return None
    kept = "".join(char for char in user if unicodedata.category(char) not in ("Cc", "Cs"))
    return kept.strip()[:USER_MAX_CHARS].strip() or None


def project_hash(install_id: str, root: Path) -> str:
    """Tells projects of one machine apart without revealing the path."""

    text = f"{install_id}{normalize_root(root)}"
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _common(
    record_type: str, at: float, source: str | None, install_id: str, user: str | None
) -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "id": str(uuid.uuid4()),
        "type": record_type,
        "at": int(at),
        "user": clean_user(user),
        "install_id": install_id,
        "cli_version": clip(cli_version() or "unknown", 64),
        "os": clip(platform.system() or "unknown", 32),
        "python": ".".join(platform.python_version_tuple()[:2]),
        "source": _optional(source, 200),
    }


def event_record(event: Event, install_id: str, user: str | None) -> dict[str, Any]:
    return {
        **_common("event", event.at, event.source, install_id, user),
        "kind": event.kind,
        "operation": event.operation,
        "target": clip(event.id, 512),
        "version": _optional(event.version, 64),
        "scope": event.scope,
        "mode": event.mode,
        "agent": event.agent,
        "project": None if event.root is None else project_hash(install_id, event.root),
    }


def feedback_record(
    feedback: FbRecord, source: str | None, install_id: str, user: str | None
) -> dict[str, Any]:
    """The record keeps the file's id, so the sent copy can be matched to the file."""

    text = feedback.frontmatter
    limit = BODY_MAX_BYTES
    common = _common("fb", time.time(), source, install_id, user)
    file_id = text.get("id")
    if isinstance(file_id, str) and _UUID.fullmatch(file_id):
        common["id"] = file_id
    record = {
        **common,
        "kind": feedback.kind,
        "target": clip(feedback.target, 512),
        "folder": clip(feedback.folder, 256),
        "version": _optional(feedback.version, 64),
        "installed_version": _optional(text.get("installed_version"), 64),
        "title": clip(text.get("title") or "(no title)", 1024),
        "body": clip(feedback.body, limit),
    }
    while len(encode(record)) > RECORD_MAX_BYTES:
        limit = limit * 3 // 4
        record["body"] = clip(feedback.body, limit)
    record["body_truncated"] = len(record["body"]) < len(feedback.body)
    return record
