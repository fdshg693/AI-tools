"""Feedback file frontmatter: write it on save, read it (or infer it) for `feedback list` / `feedback resolve`.

A file saved by skill-tools 0.16.0 or later starts with a YAML frontmatter
holding the keys in ``FRONTMATTER_KEYS``. Older files are the bare body; their
kind and target come from the path, their time from the file name, and their
title from the first non-empty line. A ``---`` block is only taken as our
frontmatter when it parses to a mapping holding every ``REQUIRED_KEYS`` key, so
an old body that happens to start with ``---`` stays an old body.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from ..fs_links import is_link_like
from ..models import ConfigError, SkillToolsError

KIND_DIRS = {
    "skill": "skills",
    "tool": "tools",
    "hook": "hooks",
    "template": "templates",
}
_DIR_KINDS = {folder: kind for kind, folder in KIND_DIRS.items()}

FRONTMATTER_KEYS = (
    "id",
    "status",
    "kind",
    "target",
    "version",
    "installed_version",
    "cli_version",
    "from",
    "created",
    "title",
)
REQUIRED_KEYS = frozenset({"id", "status", "kind", "target", "created"})
RESOLUTIONS = ("fixed", "wontfix", "invalid", "duplicate")
STATUS_OPEN = "open"
STATUS_RESOLVED = "resolved"
TITLE_LIMIT = 80

FB_FILE_RE = re.compile(r"^(?P<stamp>\d{8}-\d{6})(?:-(?P<n>\d+))?-fb\.md$")
_FRONTMATTER_RE = re.compile(r"\A---\r?\n(?P<block>.*?)\r?\n---\r?\n", re.DOTALL)


def utc_text(when: datetime) -> str:
    """``2026-09-13T12:34:56Z``."""

    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_title(body: str) -> str:
    """The first non-empty line, without a leading Markdown heading mark, cut to 80 chars.

    A line of dashes only (a rule, or an old body's ``---`` block marker) is skipped.
    """

    for line in body.splitlines():
        text = line.strip().lstrip("#").strip()
        if text and set(text) != {"-"}:
            return text[:TITLE_LIMIT]
    return ""


def render(frontmatter: dict[str, Any], body: str) -> str:
    block = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True, width=1000)
    return f"---\n{block}---\n{body}"


@dataclass
class FbRecord:
    """One feedback file with its frontmatter (inferred for the old format)."""

    path: Path
    kind: str
    folder: str
    frontmatter: dict[str, Any]
    body: str
    legacy: bool
    current_version: str | None = None
    mine: bool = False
    """Written on one of the user's own devices. `feedback list` decides it."""

    @property
    def status(self) -> str:
        return str(self.frontmatter.get("status") or STATUS_OPEN)

    @property
    def created(self) -> str:
        return str(self.frontmatter.get("created") or "")

    @property
    def target(self) -> str:
        return str(self.frontmatter.get("target") or self.folder)

    @property
    def version(self) -> str | None:
        value = self.frontmatter.get("version")
        return None if value is None else str(value)

    @property
    def sender(self) -> str | None:
        """The ``repo_id`` it was written in (``from``); None before 0.38.0 and for cloud feedback."""

        value = self.frontmatter.get("from")
        return str(value).lower() if value else None

    @property
    def origin(self) -> str:
        """``cloud`` for feedback fetched from the maintainer's table, else ``local``."""

        return "cloud" if self.frontmatter.get("origin") == "cloud" else "local"

    @property
    def by(self) -> str:
        """Who sent it: ``me``, or the name the sender gave with the start of the ``install_id``.

        Anyone can send any name, so only the id tells senders apart.
        """

        if self.mine:
            return "me"
        name = str(self.frontmatter.get("user") or "").strip() or "anonymous"
        return f"{name} ({str(self.frontmatter.get('install_id') or '')[:8] or 'no id'})"

    def to_json(self) -> dict[str, Any]:
        payload = {key: _plain(self.frontmatter.get(key)) for key in FRONTMATTER_KEYS}
        payload["kind"] = self.kind
        payload["target"] = self.target
        payload["status"] = self.status
        payload["origin"] = self.origin
        payload["mine"] = self.mine
        for key in ("resolution", "fixed_in", "note", "resolved_at", "user", "install_id"):
            if key in self.frontmatter:
                payload[key] = _plain(self.frontmatter[key])
        payload["current_version"] = self.current_version
        payload["legacy"] = self.legacy
        payload["path"] = str(self.path)
        return payload


def _plain(value: Any) -> Any:
    """YAML may hand back dates for hand-edited unquoted values; keep everything text."""

    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _created_from_name(name: str) -> str | None:
    match = FB_FILE_RE.match(name)
    if match is None:
        return None
    try:
        when = datetime.strptime(match["stamp"], "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return utc_text(when)


def split_frontmatter(text: str, path: Path) -> tuple[dict[str, Any] | None, str]:
    """``(frontmatter, body)``; ``(None, text)`` when the file has no frontmatter of ours."""

    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return None, text
    block = match["block"]
    looks_ours = re.search(r"^id:", block, re.MULTILINE) is not None
    try:
        data = yaml.safe_load(block)
    except yaml.YAMLError as exc:
        if looks_ours:
            print(f"warning: broken feedback frontmatter in {path}: {exc}", file=sys.stderr)
        return None, text
    if not isinstance(data, dict) or not set(data) >= REQUIRED_KEYS:
        if looks_ours:
            print(
                f"warning: feedback frontmatter in {path} lacks "
                f"{', '.join(sorted(REQUIRED_KEYS - set(data or {})))}; read as the old format",
                file=sys.stderr,
            )
        return None, text
    return {key: _plain(value) for key, value in data.items()}, text[match.end() :]


def read_record(path: Path, kind: str, folder: str) -> FbRecord:
    text = path.read_text(encoding="utf-8")
    frontmatter, body = split_frontmatter(text, path)
    if frontmatter is not None:
        return FbRecord(path, kind, folder, frontmatter, body, legacy=False)
    inferred = {
        "id": None,
        "status": STATUS_OPEN,
        "kind": kind,
        "target": folder,
        "version": None,
        "installed_version": None,
        "cli_version": None,
        "from": None,
        "created": _created_from_name(path.name),
        "title": default_title(text),
    }
    return FbRecord(path, kind, folder, inferred, text, legacy=True)


def iter_records(root: Path, kind: str | None = None) -> Iterator[FbRecord]:
    """Every ``<root>/<kind dir>/<target>/*-fb.md``, skipping links and unreadable files."""

    kinds = (kind,) if kind else tuple(KIND_DIRS)
    for item in kinds:
        base = root / KIND_DIRS[item]
        if not base.is_dir() or is_link_like(base):
            continue
        for folder in sorted(base.iterdir()):
            if not folder.is_dir() or is_link_like(folder):
                continue
            for path in sorted(folder.glob("*-fb.md")):
                if is_link_like(path) or not path.is_file():
                    continue
                try:
                    yield read_record(path, item, folder.name)
                except (OSError, UnicodeDecodeError) as exc:
                    print(f"warning: could not read feedback file {path}: {exc}", file=sys.stderr)


def locate(roots: Sequence[Path], raw: str, cwd: Path) -> tuple[Path, str, str]:
    """Validate a path given to `feedback resolve`: ``(path, kind, folder)`` inside one of ``roots``."""

    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = cwd / candidate
    candidate = Path(os.path.abspath(candidate))
    bases = [Path(os.path.abspath(root)) for root in roots]
    base = next((base for base in bases if candidate.is_relative_to(base)), None)
    if base is None:
        places = " or ".join(map(str, bases))
        raise ConfigError(f"not inside the feedback root {places}: {raw}")
    parts = candidate.relative_to(base).parts
    if len(parts) != 3 or parts[0] not in _DIR_KINDS or not FB_FILE_RE.match(parts[2]):
        raise ConfigError(
            f"not a feedback file (<root>/{'|'.join(_DIR_KINDS)}/<name>/<stamp>-fb.md): {raw}"
        )
    current = base
    for part in parts:
        current = current / part
        if is_link_like(current):
            raise ConfigError(f"refusing a feedback path through a link: {current}")
    if not candidate.is_file():
        raise ConfigError(f"no such feedback file: {raw}")
    if not candidate.resolve().is_relative_to(base.resolve()):
        raise ConfigError(f"not inside the feedback root {base}: {raw}")
    return candidate, _DIR_KINDS[parts[0]], parts[1]


def resolve_record(
    record: FbRecord,
    *,
    resolution: str,
    fixed_in: str | None,
    note: str | None,
    now: datetime,
) -> None:
    """Write ``status: resolved`` and the resolution keys; the body stays byte-for-byte."""

    frontmatter = dict(record.frontmatter)
    if record.legacy:
        frontmatter["id"] = str(uuid.uuid4())
    frontmatter["status"] = STATUS_RESOLVED
    frontmatter["resolution"] = resolution
    frontmatter["fixed_in"] = fixed_in
    frontmatter["note"] = note
    frontmatter["resolved_at"] = utc_text(now)
    replace_file(record.path, render(frontmatter, record.body))
    record.frontmatter = frontmatter
    record.legacy = False


def replace_file(path: Path, text: str) -> None:
    """Write a sibling temporary file, then rename it over ``path``."""

    fd, temporary = tempfile.mkstemp(prefix=".fb-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(temporary, path)
    except OSError as exc:
        Path(temporary).unlink(missing_ok=True)
        raise SkillToolsError(f"could not update feedback file {path}: {exc}") from exc
