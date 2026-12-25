"""Links to headings: the anchors a document has, and links that miss them."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from textgraph.anchors import anchors_of, has_anchor, names_heading, slugify
from textgraph.cli import main

IDENTITY = ("-c", "user.email=textgraph@example.com", "-c", "user.name=textgraph")


@pytest.mark.parametrize(
    ("heading", "slug"),
    [
        ("Getting Started", "getting-started"),
        ("A & B", "a--b"),
        ("C# / .NET", "c--net"),
        ("会話をフォークする（fork）", "会話をフォークするfork"),
        ("7. `repo.yaml` と `<b>` — 表", "7-repoyaml-と-b--表"),
        ("snake_case と _強調_ と **太字**", "snake_case-と-強調-と-太字"),
        ("`_private_` name", "_private_-name"),
        ("See [the guide](docs/a.md#x) now", "see-the-guide-now"),
        ("![logo](logo.png) Name", "name"),
        ('Title <a id="t"></a>', "title"),
        (r"a \_b\_ &amp; c", "a-_b_--c"),
        ("①手順", "手順"),
    ],
)
def test_slugify_follows_github(heading: str, slug: str) -> None:
    assert slugify(heading) == slug


def test_anchors_cover_every_way_to_write_a_heading() -> None:
    text = (
        "---\n# comment in front matter\ntitle: x\n---\n\n"
        "# Top #\n\nTwo\nlines\n===\n\nSub\n---\n\n"
        "## Same\n## Same\n\n> ## Quoted\n\n- ### Listed\n\n"
        '<a name="Named"></a> <h2 align="center" id=\'by-id\'>x</h2>\n'
    )
    assert anchors_of(text) == {
        "top",
        "two-lines",
        "sub",
        "same",
        "same-1",
        "quoted",
        "listed",
        "Named",
        "by-id",
    }


def test_what_only_looks_like_a_heading_has_no_anchor() -> None:
    text = (
        "```sh\n# in a fence\n```\n\n"
        "````md\n```\n# in the outer fence\n```\n# still inside\n````\n\n"
        "~~~\n# tilde\n~~~\n\n"
        "<!--\n# in a comment\n-->\n\n"
        "    # indented code\n\n"
        "#no-space\n\n- item\n---\n\n"
        '`<a id="in-code">`\n'
    )
    assert anchors_of(text) == frozenset()


def test_written_anchor_may_be_encoded_or_lack_the_invisible_emoji_part() -> None:
    known = anchors_of("## ⚠️ 注意\n")
    assert has_anchor("-注意", known)
    assert has_anchor("-%E6%B3%A8%E6%84%8F", known)
    assert not has_anchor("注意", known)


@pytest.mark.parametrize("anchor", ["L10", "L10-L20", "L3C1-L4C2", ":~:text=a", "top"])
def test_anchors_that_name_no_heading(anchor: str) -> None:
    assert not names_heading(anchor)


def _check(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> list[dict]:
    capsys.readouterr()
    code = main(["--path", str(root), "check", "--json", *args])
    findings = json.loads(capsys.readouterr().out)["findings"]
    assert code == int(bool(findings))
    return findings


def test_check_reports_missing_headings_with_candidates(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(
        git_repo,
        "README.md",
        "# Top\n[a](docs/guide.md#7-setup) [b](docs/guide.md#6-setup) [c](#top) [d](#gone)\n"
        "[e](docs/guide.md#L3) [f](tool.py#x) [g](docs#6-setup) [[docs/guide.md#6. Setup]]\n"
        "@./docs/guide.md#nope\n\n[ref]: docs/guide.md#zzz\n",
    )
    write(git_repo, "docs/guide.md", "## 6. Setup\n")
    write(git_repo, "docs/README.md", "## 6. Setup\n")
    write(git_repo, "tool.py", "x = 1\n")
    found = _check(git_repo, capsys)
    assert {(f["raw"], f["status"], tuple(f["suggested"])) for f in found} == {
        ("docs/guide.md#7-setup", "missing-anchor", ("docs/guide.md#6-setup",)),
        ("#gone", "missing-anchor", ()),
        ("docs/guide.md#zzz", "missing-anchor", ()),
    }
    assert all(f["replacement"] is None for f in found)


def test_file_that_only_includes_another_has_no_headings_of_its_own(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "[x](CLAUDE.md#rules)\n")
    write(git_repo, "CLAUDE.md", "@./AGENTS.md\n")
    write(git_repo, "AGENTS.md", "## Rules\n")
    assert [f["status"] for f in _check(git_repo, capsys)] == ["missing-anchor"]


def test_fix_never_rewrites_an_anchor(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "[x](a.md#old-name)\n")
    write(git_repo, "a.md", "# Old names\n")
    assert main(["--path", str(git_repo), "fix", "--apply"]) == 1
    assert "missing-anchor: a.md#old-names" in capsys.readouterr().out
    assert (git_repo / "README.md").read_text(encoding="utf-8") == "[x](a.md#old-name)\n"


@pytest.mark.parametrize("flag", ["--changed", "--staged"])
def test_renamed_heading_breaks_an_untouched_file(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    write(git_repo, "README.md", "[x](a.md#one) [y](a.md#never)\n")
    write(git_repo, "a.md", "# One\n")
    subprocess.run(["git", "add", "-A"], cwd=git_repo, check=True)
    subprocess.run(["git", *IDENTITY, "commit", "-qm", "x"], cwd=git_repo, check=True)
    write(git_repo, "a.md", "# Two\n")
    subprocess.run(["git", "add", "-A"], cwd=git_repo, check=True)
    assert [f["raw"] for f in _check(git_repo, capsys, flag)] == ["a.md#one"]
