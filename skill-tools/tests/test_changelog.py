"""CHANGELOG.md: heading format, descending versions, and no version ahead of pyproject.toml."""

from __future__ import annotations

import re
import tomllib
from datetime import date
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = TOOL_ROOT / "CHANGELOG.md"
PYPROJECT = TOOL_ROOT / "pyproject.toml"

HEADING = re.compile(r"^## (?P<version>\d+\.\d+\.\d+) - (?P<date>\d{4}-\d{2}-\d{2})$")
SECTIONS = {"Added", "Changed", "Fixed", "Removed", "Deprecated", "Security"}


def _version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def _lines() -> list[str]:
    return CHANGELOG.read_text(encoding="utf-8").splitlines()


def _releases() -> list[tuple[tuple[int, ...], date]]:
    releases = []
    for line in _lines():
        if not line.startswith("## "):
            continue
        match = HEADING.match(line)
        assert match, f"version heading must be '## <x.y.z> - <YYYY-MM-DD>': {line!r}"
        releases.append((_version_tuple(match["version"]), date.fromisoformat(match["date"])))
    return releases


def test_changelog_has_releases() -> None:
    assert _releases(), "CHANGELOG.md has no version headings"


def test_versions_are_strictly_descending() -> None:
    versions = [version for version, _ in _releases()]
    assert versions == sorted(versions, reverse=True)
    assert len(versions) == len(set(versions)), "duplicate version heading"


def test_dates_are_not_increasing_downwards() -> None:
    dates = [released for _, released in _releases()]
    assert dates == sorted(dates, reverse=True)


def test_latest_version_does_not_exceed_pyproject() -> None:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    current = _version_tuple(project["version"])
    latest = _releases()[0][0]
    assert latest <= current, f"CHANGELOG top version {latest} is ahead of pyproject.toml {current}"


def test_subsections_use_keep_a_changelog_names() -> None:
    for line in _lines():
        if line.startswith("### "):
            assert line[4:] in SECTIONS, f"unknown changelog section: {line!r}"
