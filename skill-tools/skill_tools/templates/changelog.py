"""Pick the releases an update passes through out of a template's CHANGELOG.md."""

from __future__ import annotations

import re

from .catalog import parse_version
from .merge import headings

MIGRATION_SECTION = "導入先の作業"
_RELEASE = re.compile(r"(\S+) - \d{4}-\d{2}-\d{2}")


def releases_between(text: str, old: str, new: str) -> list[str]:
    """The sections of the releases after ``old`` up to ``new``, in the file's order."""

    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    starts = [(index, title) for index, level, title in headings(text) if level == 2]
    lower, upper = parse_version(old), parse_version(new)
    result = []
    for position, (start, title) in enumerate(starts):
        match = _RELEASE.fullmatch(title)
        version = parse_version(match[1]) if match else None
        if version is None or not lower < version <= upper:
            continue
        end = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        result.append("\n".join(lines[start:end]).strip())
    return result


def migration_only(release: str) -> str | None:
    """The release's heading and its ``導入先の作業`` section, or None without one."""

    lines = release.split("\n")
    marks = [(index, level, title) for index, level, title in headings(release)]
    for position, (start, level, title) in enumerate(marks):
        if level != 3 or title != MIGRATION_SECTION:
            continue
        end = next((index for index, lv, _ in marks[position + 1 :] if lv <= 3), len(lines))
        return f"{lines[0]}\n\n" + "\n".join(lines[start:end]).strip()
    return None
