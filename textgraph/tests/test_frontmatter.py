"""``frontmatter_keys``: paths written as values in the front matter."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_moves import commit, git, move, read

from textgraph.cli import main
from textgraph.extract import extract_links
from textgraph.fix import replace_raw_in_line

KEYS = ("sources", "Related")
CONFIG = 'frontmatter_keys = ["sources", "downstreams", "Related"]\n'


def values(front: str, *, newline: str = "\n") -> list[tuple[str, int]]:
    text = f"---\n{front}---\n\nbody\n".replace("\n", newline)
    return [(link.raw, link.line) for link in extract_links(text, KEYS)]


def run(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    capsys.readouterr()
    code = main(["--path", str(root), *args])
    return code, capsys.readouterr().out


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    ("front", "expected"),
    [
        ("sources:\n  - a.md\n  - 'b c.md'\n  - \"d.md\" # note\n", ["a.md", "b c.md", "d.md"]),
        ("sources:\n- a.md # note\n\n# note\n- src/\nother:\n- no.md\n", ["a.md", "src/"]),
        ("sources: [a.md, 'b.md', \"c, d.md\"] # note\n", ["a.md", "b.md", "c, d.md"]),
        (
            "sources:\n  [\n    a.md, # x, y.md\n    'b.md',\n  ]\nother: [no.md]\n",
            ["a.md", "b.md"],
        ),
        ("sources: [\n  a.md,\n  b.md\n]\n", ["a.md", "b.md"]),
        ("sources: a.md\n'Related': \"b.md\"\n", ["a.md", "b.md"]),
        ("sources: # note\n  - a.md\n", ["a.md"]),
        ("sources:\n  - it's.md\n  - 'it''s.md'\n", ["it's.md", "it's.md"]),
        ("sources:\n  - a#b.md\n", ["a#b.md"]),
        # Not paths, or not under a listed top-level key.
        ("sources:\n  - https://e.com/a.md\n  - HTTP://e.com\n  - mailto:a@e.com\n", []),
        ("sources: []\nRelated:\n", []),
        ("paths: ['**/*.md']\nmeta:\n  sources: [no.md]\nrelated: no.md\n", []),
        ("sources:\n  - name: no.md\n    list:\n      - no.md\n  - a.md\n", ["a.md"]),
        ("sources: [{x: no.md}, [no.md], k: no.md, 'q': no.md, a.md]\n", ["a.md"]),
        ("sources: |\n  - no.md\n", []),
        ("sources: *alias\n", []),
        ("sources: {a: no.md}\n", []),
        ("sources: [a.md, b.md\n", ["a.md"]),
    ],
)
def test_values(front: str, expected: list[str], newline: str) -> None:
    assert [raw for raw, _line in values(front, newline=newline)] == expected


def test_lines_and_existing_syntax() -> None:
    assert values("x: 1\nsources:\n  - a.md\n  - b.md\n") == [("a.md", 4), ("b.md", 5)]
    text = '---\nsources: ["[[page]]", "[t](u.md)", "[t](https://e.com)"]\n---\n'
    assert [(link.raw, link.kind) for link in extract_links(text, KEYS)] == [
        ("page", "wiki"),
        ("u.md", "markdown"),
    ]


@pytest.mark.parametrize(
    "text",
    ["---\nsources: [a.md]\n", "\n---\nsources: [a.md]\n---\n", "# T\n\n---\nsources: a.md\n---\n"],
)
def test_only_a_closed_block_at_the_top(text: str) -> None:
    assert extract_links(text, KEYS) == []


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("  - a.md # a.md", "  - n.md # a.md"),
        ("  - 'a.md'", "  - 'n.md'"),
        ('k: ["x/a.md", "a.md"]', 'k: ["x/a.md", "n.md"]'),
        ("k: [my a.md, a.md.bak, a.md]", "k: [my a.md, a.md.bak, n.md]"),
        ("a.md: a.md", "a.md: n.md"),
        ("  a.md,", "  n.md,"),
        ("k: x/a.md", None),
    ],
)
def test_replaces_only_a_whole_value(line: str, expected: str | None) -> None:
    assert replace_raw_in_line(line, "a.md", "n.md", "frontmatter") == expected


def test_check_reads_values_from_the_root_only(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "src/app.py", "x = 1\n")
    write(git_repo, "docs/near.md", "near\n")
    write(
        git_repo,
        "docs/a.md",
        "---\nsources:\n  - src/app.py\n  - src/\n  - docs/near.md\n  - near.md\n  - gone/x.md\n"
        "paths: ['gone/**']\n---\n",
    )
    assert run(git_repo, capsys, "check") == (0, "0 broken links\n")
    write(git_repo, ".textgraph.toml", CONFIG)
    code, out = run(git_repo, capsys, "check")
    assert code == 1
    assert out == (
        "docs/a.md:6: near.md -> suggested (unique-basename): docs/near.md\n"
        "docs/a.md:7: gone/x.md -> unresolved\n2 broken links\n"
    )
    write(git_repo, ".textgraph.toml", CONFIG + 'ignore_targets = ["gone/**", "near.md"]\n')
    assert run(git_repo, capsys, "check")[0] == 0


def test_change_moves_the_target_and_the_document(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, ".textgraph.toml", CONFIG)
    write(git_repo, "src/app.py", "print('a file git can follow when it moves')\n")
    write(git_repo, "guide/g.md", "a guide with words of its own\n")
    front = (
        "---\r\nsources: ['src/app.py', \"guide/\"] # src/app.py\r\nRelated:\r\n  - {}\r\n---\r\n"
    )
    (git_repo / "docs").mkdir()
    (git_repo / "docs/a.md").write_bytes(front.format("guide/g.md").encode())
    write(git_repo, "docs/old.md", "---\nsources: [gone.md]\n---\n")
    commit(git_repo)
    move(git_repo, "src/app.py", "lib/app.py")
    move(git_repo, "guide", "book")

    data = json.loads(run(git_repo, capsys, "impact", "--changed", "--json")[1])
    assert [(t["target"], t["moved_to"], len(t["inbound"])) for t in data["targets"]] == [
        ("guide/g.md", "book/g.md", 1),
        ("src/app.py", "lib/app.py", 1),
    ]
    move(git_repo, "docs/a.md", "docs/deep/a.md")
    code, out = run(git_repo, capsys, "check", "--changed")
    assert (code, out.count("suggested (moved)"), "gone.md" in out) == (1, 3, False)
    git(git_repo, "add", "-A")
    assert run(git_repo, capsys, "check", "--staged") == (code, out)
    assert run(git_repo, capsys, "check", "--diff", "HEAD") == (code, out)

    assert run(git_repo, capsys, "fix", "--changed", "--apply")[0] == 0
    expected = front.replace("'src/app.py'", "'lib/app.py'").replace("guide/", "book/")
    assert (git_repo / "docs/deep/a.md").read_bytes() == expected.format("book/g.md").encode()
    out = run(git_repo, capsys, "impact", "book/g.md")[1]
    assert "docs/deep/a.md  book/g.md" in out


def test_fix_without_a_diff_follows_git_renames_from_the_root(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, ".textgraph.toml", CONFIG)
    write(git_repo, "src/one.md", "a page that is renamed\n")
    write(git_repo, "docs/a.md", "---\nsources: [./src/one.md]\n---\n")
    commit(git_repo)
    git(git_repo, "mv", "src/one.md", "src/two.md")
    commit(git_repo)
    assert run(git_repo, capsys, "fix", "--apply")[0] == 0
    assert read(git_repo, "docs/a.md") == "---\nsources: [./src/two.md]\n---\n"


@pytest.mark.parametrize("args", [("fix", "--changed", "--apply"), ("fix", "--apply")])
def test_path_that_would_need_quotes_is_only_suggested(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str], args: tuple[str, ...]
) -> None:
    write(git_repo, ".textgraph.toml", CONFIG)
    write(git_repo, "src/one.md", "a page that is renamed\n")
    text = "---\nsources: [src/one.md]\n---\n"
    write(git_repo, "a.md", text)
    commit(git_repo)
    git(git_repo, "mv", "src/one.md", "src/one, two.md")
    code, out = run(git_repo, capsys, *args)
    assert (code, "src/one, two.md" in out) == (1, True)
    assert read(git_repo, "a.md") == text


def test_body_link_broken_before_does_not_hide_a_new_break(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, ".textgraph.toml", CONFIG)
    write(git_repo, "docs/a.md", "---\nsources: []\n---\n[x](gone/x.md)\n")
    commit(git_repo)
    write(git_repo, "docs/a.md", "---\nsources: [gone/x.md]\n---\n[x](gone/x.md)\n")
    assert run(git_repo, capsys, "check", "--changed") == (
        1,
        "docs/a.md:2: gone/x.md -> unresolved\n1 broken link\n",
    )


def test_submodule_target(
    git_repo: Path, write, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lib = tmp_path / "origin"
    write(lib, "README.md", "# Lib\n")
    git(lib, "init", "-q")
    commit(lib)
    git(git_repo, "submodule", "add", "-q", str(lib), "lib")
    write(git_repo, ".textgraph.toml", CONFIG)
    write(git_repo, "docs/a.md", "---\nsources: [lib/README.md, lib/gone.md]\n---\n")
    commit(git_repo)
    for flags in ((), ("--staged",), ("--diff", "HEAD")):
        assert "README" not in run(git_repo, capsys, "check", *flags)[1]
    assert run(git_repo, capsys, "check")[1].startswith("docs/a.md:2: lib/gone.md -> unresolved")
    out = run(git_repo, capsys, "impact", "--recurse-submodules", "lib/README.md")[1]
    assert "docs/a.md  lib/README.md" in out
