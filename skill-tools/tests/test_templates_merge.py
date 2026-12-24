"""The merge table, section splitting, and the parts of a CHANGELOG an update shows."""

from __future__ import annotations

import pytest

from skill_tools.templates.changelog import migration_only, releases_between
from skill_tools.templates.merge import (
    CONFLICT,
    FORGET,
    KEEP,
    MATCH,
    TAKE,
    UNSPLIT,
    decide,
    file_diff,
    file_hash,
    merged_content,
    split_section,
)

AGENTS = "# x\n\nrules\n\n## 導入先固有の運用\n\nmine\n"


@pytest.mark.parametrize(
    ("base", "local", "upstream", "expected"),
    [
        ("a", "a", "a", MATCH),
        ("a", "a", "b", TAKE),
        ("a", "a", None, TAKE),
        ("a", "x", "a", KEEP),
        ("a", None, "a", KEEP),
        ("a", "b", "b", MATCH),
        ("a", None, None, FORGET),
        ("a", "x", "b", CONFLICT),
        ("a", None, "b", CONFLICT),
        ("a", "x", None, CONFLICT),
        (None, None, "a", TAKE),
        (None, "a", "a", MATCH),
        (None, "x", "a", CONFLICT),
        (None, "x", None, FORGET),
    ],
)
def test_decide(base, local, upstream, expected) -> None:
    assert decide(base, local, upstream) == expected


def test_section_split_ignores_code_blocks_and_needs_exactly_one_heading() -> None:
    fenced = "```md\n## 導入先固有の運用\n```\n" + AGENTS
    head, tail = split_section(fenced.encode())
    assert tail.decode() == "## 導入先固有の運用\n\nmine\n"
    assert head + tail == fenced.encode()
    assert split_section(b"# x\n") is None
    assert split_section((AGENTS + AGENTS).encode()) is None
    assert file_hash("sectioned", b"# x\n") == UNSPLIT


def test_only_the_template_part_of_a_sectioned_file_counts() -> None:
    edited = AGENTS.replace("mine", "much more\n\n## Another heading")
    assert file_hash("sectioned", edited.encode()) == file_hash("sectioned", AGENTS.encode())
    new = AGENTS.replace("rules", "new rules").replace("mine", "sample")
    assert merged_content("sectioned", edited.encode(), new.encode()).decode() == edited.replace(
        "rules", "new rules"
    )


def test_line_endings() -> None:
    crlf = AGENTS.replace("\n", "\r\n").encode()
    assert file_hash("sectioned", crlf) == file_hash("sectioned", AGENTS.encode())
    new = AGENTS.replace("rules", "new\nrules").encode()
    assert (
        merged_content("sectioned", crlf, new)
        == AGENTS.replace("rules", "new\nrules").replace("\n", "\r\n").encode()
    )
    assert merged_content("managed", b"a\r\n", b"b\r\n") == b"b\n"
    binary = b"\0\r\n"
    assert merged_content("managed", None, binary) == binary
    assert file_hash("managed", binary) != file_hash("managed", b"\0\n")


def test_diff_has_the_projects_line_numbers() -> None:
    lines = [f"{number}\n" for number in range(1, 30)]
    local = "".join(["added\n", *lines])
    upstream = "".join([*lines[:19], "changed\n", *lines[20:]])
    diff = file_diff("managed", "g.md", local.encode(), upstream.encode(), "upstream")
    assert diff[:2] == ["--- g.md (yours)", "+++ g.md (upstream)"]
    assert "@@ -18,7 +17,7 @@" in diff
    assert file_diff("managed", "g", b"\xff", b"a", "u") == ["(binary files differ)"]


CHANGELOG = """\
# Changelog

## 2.0.0 - 2026-03-01

### Changed

- big

### 導入先の作業

- rewrite

```text
## 1.5.0 - 2026-02-02
```

## 1.1.0 - 2026-02-01

- small

## 1.0.0 - 2026-01-01

- first
"""


def test_releases_between() -> None:
    both = releases_between(CHANGELOG.replace("\n", "\r\n"), "1.0.0", "2.0.0")
    assert [item.split("\n")[0] for item in both] == [
        "## 2.0.0 - 2026-03-01",
        "## 1.1.0 - 2026-02-01",
    ]
    assert releases_between(CHANGELOG, "1.0.0", "1.1.0") == ["## 1.1.0 - 2026-02-01\n\n- small"]
    steps = migration_only(both[0])
    assert steps.startswith("## 2.0.0 - 2026-03-01\n\n### 導入先の作業\n\n- rewrite")
    assert "big" not in steps
    assert migration_only(both[1]) is None
