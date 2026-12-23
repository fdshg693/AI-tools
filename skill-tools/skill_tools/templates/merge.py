"""Decide what an update does to one template file. Nothing here touches the disk.

Three states of a file are compared by hash: ``base`` (the upstream content last
taken over, from the lock), ``local`` (the project), and ``upstream`` (the
source now). ``None`` stands for "no such file", and for ``base`` also for
"never taken over". The decision is per file; there is no line-level merge
because the lock holds only hashes. docs/templates.md has the same table.
"""

from __future__ import annotations

import difflib
import hashlib
import re
from collections.abc import Iterator

from .catalog import KIND_SECTIONED

LOCAL_SECTION = "導入先固有の運用"
"""The last ``##`` of a sectioned file; from there on it belongs to the project."""

TAKE = "take"  # write the upstream content (or delete what upstream dropped)
KEEP = "keep"  # upstream did not change: whatever the project has stays
MATCH = "match"  # already the upstream content
CONFLICT = "conflict"  # changed on both sides
FORGET = "forget"  # nothing left to track

UNSPLIT = "unsplit"
"""Stands in for the hash of a sectioned file without exactly one boundary heading."""

_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_HEADING = re.compile(r"(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*")


def decide(base: str | None, local: str | None, upstream: str | None) -> str:
    if upstream is None:
        if base is None or local is None:
            return FORGET
        return TAKE if local == base else CONFLICT
    if local == upstream:
        return MATCH
    if base == upstream:
        return KEEP
    if local == base:  # unchanged, or a new upstream file the project does not have
        return TAKE
    return CONFLICT


def normalize(content: bytes) -> bytes:
    """LF line endings, so an autocrlf checkout equals its source; binary files stay as is."""

    return content if b"\0" in content else content.replace(b"\r\n", b"\n")


def content_hash(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(normalize(content)).hexdigest()


def headings(text: str) -> Iterator[tuple[int, int, str]]:
    """``(line index, level, title)`` of every ATX heading outside fenced code blocks."""

    fence = ""
    for index, line in enumerate(text.split("\n")):
        match = _FENCE.fullmatch(line.rstrip("\r"))
        if match and not fence:
            fence = match[1]
            continue
        if fence:
            closes = match and match[1].startswith(fence) and not match[2].strip()
            fence = "" if closes else fence
            continue
        heading = _HEADING.fullmatch(line.rstrip("\r"))
        if heading:
            yield index, len(heading[1]), heading[2]


def split_section(content: bytes) -> tuple[bytes, bytes] | None:
    """The template's part and the project's part, or None when the boundary is unclear."""

    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return None
    found = [
        index for index, level, title in headings(text) if level == 2 and title == LOCAL_SECTION
    ]
    if len(found) != 1:
        return None
    lines = text.split("\n")
    head = "".join(f"{line}\n" for line in lines[: found[0]])
    return head.encode("utf-8"), "\n".join(lines[found[0] :]).encode("utf-8")


def file_hash(kind: str, content: bytes) -> str:
    """The hash that is recorded and compared for a file of ``kind``."""

    if kind != KIND_SECTIONED:
        return content_hash(content)
    parts = split_section(content)
    return UNSPLIT if parts is None else content_hash(parts[0])


def merged_content(kind: str, local: bytes | None, upstream: bytes) -> bytes:
    """What taking over ``upstream`` writes: LF, or the project's own section kept as it is."""

    new = normalize(upstream)
    if kind != KIND_SECTIONED or local is None:
        return new
    mine, theirs = split_section(local), split_section(new)
    if mine is None or theirs is None:
        return new
    head = theirs[0].replace(b"\n", b"\r\n") if b"\r\n" in local else theirs[0]
    return head + mine[1]


def file_diff(
    kind: str, path: str, local: bytes | None, upstream: bytes | None, label: str
) -> list[str]:
    """Unified diff from the project's file to upstream's, with the project's line numbers.

    Of a sectioned file only the template's part is compared (it comes first, so
    the line numbers still hold).
    """

    if local is None:
        return ["(you deleted this file; upstream has changed it)"]
    if upstream is None:
        return ["(upstream removed this file; you have changed it)"]
    if kind == KIND_SECTIONED:
        mine, theirs = split_section(local), split_section(upstream)
        if mine is not None and theirs is not None:
            local, upstream = mine[0], theirs[0]
    try:
        old, new = (normalize(item).decode("utf-8").split("\n") for item in (local, upstream))
    except UnicodeDecodeError:
        return ["(binary files differ)"]
    return list(difflib.unified_diff(old, new, f"{path} (yours)", f"{path} ({label})", lineterm=""))
