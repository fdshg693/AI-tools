"""The generated CLI reference page (skill_tools.cli.help_doc).

Only the structure is checked: argparse's wording changes between Python minor
versions, so matching the committed docs/cli-reference.md byte for byte is left to
the umbrella's pre-commit, which runs on the pinned Python.
"""

from __future__ import annotations

import re

import pytest

from skill_tools.cli import build_parser, tool_version
from skill_tools.cli.help_doc import iter_commands, main, render


def _headings(page: str) -> list[str]:
    return re.findall(r"^#{2,3} (skill-tools.*)$", page, re.MULTILINE)


def test_every_command_has_a_heading() -> None:
    expected = [" ".join(("skill-tools", *path)) for path, _ in iter_commands(build_parser())]
    assert _headings(render()) == expected
    assert "skill-tools skills install" in expected
    assert "skill-tools projects report" in expected
    assert "skill-tools feedback add" in expected


def test_header_names_the_version_and_says_generated() -> None:
    page = render()
    assert page.startswith("# skill-tools CLI reference\n")
    assert tool_version("skill-tools") in page.splitlines()[2]
    assert "手編集しない" in page.splitlines()[2]


def test_output_does_not_depend_on_the_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "40")
    narrow = render()
    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert render() == narrow
    assert "\x1b[" not in narrow


def test_page_has_no_links() -> None:
    """tests/test_docs_links.py scans docs/*.md; the generated page must not add links."""

    prose = re.sub(r"```.*?```", "", render(), flags=re.DOTALL)
    assert "](" not in prose


def test_examples_keep_their_lines() -> None:
    page = render()
    assert "examples:\n  skill-tools skills sync --dry-run\n  skill-tools skills sync\n" in page


def test_write_and_check(tmp_path) -> None:
    target = tmp_path / "docs" / "cli-reference.md"
    assert main(["--check", str(target)]) == 1
    assert main(["--write", str(target)]) == 0
    data = target.read_bytes()
    assert b"\r\n" not in data
    assert main(["--check", str(target)]) == 0
    target.write_text(data.decode("utf-8") + "edited\n", encoding="utf-8")
    assert main(["--check", str(target)]) == 1
