"""Relative links and anchors in skill-tools' own Markdown must resolve.

Only links that stay inside ``tools/skill-tools`` are checked: the ``tools``
repository is also cloned on its own, so files of the umbrella repository may
be absent.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = sorted(
    [ROOT / "README.md", ROOT / "AGENTS.md", ROOT / "CHANGELOG.md", *(ROOT / "docs").glob("*.md")]
)

FENCE = re.compile(r"^\s*(```|~~~)")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
EXPLICIT_ANCHOR = re.compile(r"""<a\s+(?:id|name)=["']([^"']+)["']""")
LINK = re.compile(r"\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
INLINE_CODE = re.compile(r"`[^`]*`")


def _prose_lines(path: Path) -> list[str]:
    """Return the lines of ``path`` outside fenced code blocks."""
    lines = []
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            lines.append(line)
    return lines


def github_slug(heading: str) -> str:
    """Build the anchor GitHub generates for ``heading``."""
    text = re.sub(r"<[^>]+>", "", heading).replace("`", "")
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def anchors(path: Path) -> set[str]:
    """Return heading slugs (with GitHub's duplicate suffixes) and explicit ids."""
    found: set[str] = set()
    seen: Counter[str] = Counter()
    for line in _prose_lines(path):
        found.update(EXPLICIT_ANCHOR.findall(line))
        match = HEADING.match(line)
        if match:
            slug = github_slug(match.group(2))
            found.add(slug if not seen[slug] else f"{slug}-{seen[slug]}")
            seen[slug] += 1
    return found


def local_links(path: Path) -> list[tuple[str, Path, str]]:
    """Return ``(raw, target file, anchor)`` for links that stay inside skill-tools."""
    result = []
    for line in _prose_lines(path):
        for raw in LINK.findall(INLINE_CODE.sub("", line)):
            if re.match(r"^[a-z][a-z0-9+.-]*:", raw, re.IGNORECASE):
                continue
            target, _, anchor = raw.partition("#")
            file = (path.parent / target).resolve() if target else path
            if not file.is_relative_to(ROOT):
                continue
            result.append((raw, file, anchor))
    return result


def test_github_slug() -> None:
    assert github_slug("インストール数の集計（`report`）") == "インストール数の集計report"
    assert (
        github_slug("全スコープへの操作（`--all-projects`）") == "全スコープへの操作--all-projects"
    )
    assert github_slug("`sync-skills --locked`") == "sync-skills---locked"
    assert github_slug("sync.update") == "syncupdate"


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_links_resolve(doc: Path) -> None:
    broken = []
    for raw, file, anchor in local_links(doc):
        if not file.exists():
            broken.append(f"{raw} (missing file)")
        elif anchor and file.suffix == ".md" and anchor not in anchors(file):
            broken.append(f"{raw} (missing anchor)")
    assert not broken, f"{doc.relative_to(ROOT)}: " + ", ".join(broken)
