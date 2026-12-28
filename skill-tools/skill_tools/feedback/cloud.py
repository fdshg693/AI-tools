"""Read the feedback that reached the maintainer's DynamoDB table (AI-infra: ``skill-tools-telemetry``).

The AWS CLI does the reading, so only someone logged in to that account with read
access gets anything. Fetched feedback is stored as ordinary feedback files under
``cloud_feedback_dir()``, apart from the feedback root.

Anyone can send records (the ingest key is public): every field is untrusted. A
record that is not usable is skipped and counted, never quoted.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from shutil import which
from subprocess import DEVNULL, TimeoutExpired, run
from typing import Any

from ..file_lock import exclusive_file_lock
from ..models import SkillToolsError
from . import is_safe_name, write_feedback_file
from .records import KIND_DIRS, STATUS_OPEN, FbRecord, iter_records, render, utc_text

TABLE_NAME = "skill-tools-telemetry"
REGION = "ap-northeast-1"
TIMEOUT_SECONDS = 20
ORIGIN = "cloud"

_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_ERROR_MAX_CHARS = 300
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_HINT = (
    "Log in with the AWS CLI (`aws login`, or AWS_PROFILE for another profile) to the account "
    f"that owns the table; reading needs dynamodb:Scan on {TABLE_NAME}."
)


class CloudFeedbackError(SkillToolsError):
    """The feedback in the table could not be read."""


@dataclass(frozen=True)
class Fetched:
    records: list[FbRecord]
    """What the table holds now, read from the stored files (so with their local status)."""
    skipped: int
    """Records that could not be used or stored."""


def fetch_feedback(root: Path) -> Fetched:
    """Read the table, store what is new under ``root``, and return what the table holds."""

    items = _scan()
    try:
        root.mkdir(parents=True, exist_ok=True)
        # Two commands storing one record at once would leave two files with the same id.
        with exclusive_file_lock(root / ".lock"):
            return _store(root, items)
    except OSError as exc:
        raise CloudFeedbackError(f"could not store cloud feedback in {root}: {exc}") from exc


def without_local_copies(
    cloud: Iterable[FbRecord], local: Iterable[FbRecord], install_id: str | None
) -> list[FbRecord]:
    """Drop the cloud records that are the sent copy of a local file.

    Pass every local record, resolved ones too: a resolved file must not come back
    as open. Records sent by 0.34.2 or older have an id of their own; they match by
    this machine's ``install_id``, the target, and the body.
    """

    ids: set[str] = set()
    bodies: defaultdict[tuple[str, str], list[str]] = defaultdict(list)
    for record in local:
        ids.add(str(record.frontmatter.get("id")))
        bodies[record.kind, record.target].append(_clean(record.body, keep="\n\t"))

    def is_copy(record: FbRecord) -> bool:
        if str(record.frontmatter.get("id")) in ids:
            return True
        if install_id is None or record.frontmatter.get("install_id") != install_id:
            return False
        candidates = bodies.get((record.kind, record.target), ())
        if record.frontmatter.get("body_truncated") is True:
            return any(body.startswith(record.body) for body in candidates)
        return record.body in candidates

    return [record for record in cloud if not is_copy(record)]


# --- reading the table ------------------------------------------------------


def _scan() -> list[Any]:
    executable = which("aws")
    if executable is None:
        raise CloudFeedbackError(f"cloud feedback needs the AWS CLI, which is not on PATH. {_HINT}")
    command = [
        executable,
        "dynamodb",
        "scan",
        "--region",
        REGION,
        "--table-name",
        TABLE_NAME,
        "--filter-expression",
        "begins_with(pk, :fb)",
        "--expression-attribute-values",
        '{":fb":{"S":"fb#"}}',
        "--output",
        "json",
        "--no-cli-pager",
    ]
    try:
        done = run(
            command,
            stdin=DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
            # Without it the AWS CLI writes the ANSI code page on Windows.
            env={**os.environ, "AWS_CLI_OUTPUT_ENCODING": "UTF-8"},
        )
    except TimeoutExpired:
        raise CloudFeedbackError(
            f"could not read cloud feedback: no answer within {TIMEOUT_SECONDS} seconds. {_HINT}"
        ) from None
    except OSError as exc:
        raise CloudFeedbackError(f"could not run the AWS CLI: {exc}. {_HINT}") from exc
    if done.returncode != 0:
        raise CloudFeedbackError(
            f"could not read cloud feedback: {_error_summary(done.stderr)} {_HINT}"
        )
    try:
        items = json.loads(done.stdout.decode("utf-8"))["Items"]
    except (ValueError, KeyError, TypeError):
        items = None
    if not isinstance(items, list):
        raise CloudFeedbackError("could not read cloud feedback: unexpected AWS CLI output")
    return items


def _error_summary(stderr: bytes) -> str:
    """The last line of the AWS CLI's message, without ARNs and account ids.

    The run log keeps stderr, and an access error names the account and the user.
    """

    lines = [line.strip() for line in stderr.decode("utf-8", "replace").splitlines()]
    text = _clean(next((line for line in reversed(lines) if line), "the AWS CLI failed"))
    text = re.sub(r"\barn:\S+", "arn:***", text)
    return re.sub(r"\d{12}", "***", text)[:_ERROR_MAX_CHARS]


# --- storing ----------------------------------------------------------------


def _store(root: Path, items: list[Any]) -> Fetched:
    known = {record.frontmatter.get("id") for record in iter_records(root)}
    wanted: set[str] = set()
    skipped = 0
    for item in items:
        parsed = _parse(item)
        if parsed is None:
            skipped += 1
            continue
        folder, when, frontmatter, body = parsed
        record_id = frontmatter["id"]
        if record_id not in known:
            directory = root / KIND_DIRS[frontmatter["kind"]] / folder
            try:
                write_feedback_file(
                    directory, when.strftime("%Y%m%d-%H%M%S"), render(frontmatter, body)
                )
            except SkillToolsError:
                skipped += 1  # e.g. a name the file system refuses
                continue
            known.add(record_id)
        wanted.add(record_id)
    records = [r for r in iter_records(root) if r.frontmatter.get("id") in wanted]
    return Fetched(records, skipped)


def _parse(item: Any) -> tuple[str, datetime, dict[str, Any], str] | None:
    """``(folder, time, frontmatter, body)`` of one table item; None when it is not usable."""

    if not isinstance(item, dict):
        return None

    def text(name: str, keep: str = "") -> str | None:
        typed = item.get(name)
        value = typed.get("S") if isinstance(typed, dict) else None
        return (_clean(value, keep) or None) if isinstance(value, str) else None

    record_id, kind, target, folder = (text(name) for name in ("id", "kind", "target", "folder"))
    body = text("body", keep="\n\t")
    if record_id is None or not _UUID.fullmatch(record_id) or kind not in KIND_DIRS:
        return None
    if target is None or body is None or folder is None or not is_safe_name(folder):
        return None
    try:
        when = datetime.fromtimestamp(int(item["at"]["N"]), timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    truncated = item.get("body_truncated")
    frontmatter = {
        "id": record_id,
        "status": STATUS_OPEN,
        "kind": kind,
        "target": target,
        "version": text("version"),
        "installed_version": text("installed_version"),
        "cli_version": text("cli_version"),
        "created": utc_text(when),
        "title": text("title") or "",
        "origin": ORIGIN,
        "user": text("user"),
        "install_id": text("install_id"),
        "body_truncated": isinstance(truncated, dict) and truncated.get("BOOL") is True,
    }
    return folder, when, frontmatter, body


def _clean(text: str, keep: str = "") -> str:
    """``text`` without characters that could rewrite what a terminal shows."""

    return "".join(
        char
        for char in text
        if char in keep
        or (unicodedata.category(char) not in ("Cc", "Cs") and char not in _BIDI_CONTROLS)
    )
