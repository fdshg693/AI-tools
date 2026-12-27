"""``fix`` with a diff: links are repaired from the moves, not from guesses."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from textgraph.cli import main

IDENTITY = ("-c", "user.email=textgraph@example.com", "-c", "user.name=textgraph")


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", *IDENTITY, "-c", "protocol.file.allow=always", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def commit(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-qm", "x")


def read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


def move(root: Path, old: str, new: str) -> None:
    (root / new).parent.mkdir(parents=True, exist_ok=True)
    (root / old).rename(root / new)


def test_folder_moved_one_level_deeper(
    git_repo: Path, write, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lib = tmp_path / "origin"
    lib.mkdir()
    git(lib, "init", "-q")
    write(lib, "README.md", "# Lib\n")
    commit(lib)
    git(git_repo, "submodule", "add", "-q", str(lib), "lib")
    write(git_repo, ".gitignore", "/out/\n")
    write(git_repo, "out/made.md", "made\n")
    write(git_repo, "top.md", "# Top\n")
    write(
        git_repo,
        "README.md",
        "[d](pkg/) [r](./pkg/a.md#part-a) [r](pkg/a.md) [n](pkg/a) ![i](pkg/i.png)\n@./pkg/a.md\n",
    )
    write(
        git_repo,
        "pkg/a.md",
        "# Part A\n[same](b.md) [up](../top.md#top) [lib](../lib/README.md) [out](../out/made.md)"
        " [root](docs/x.md)\n",
    )
    write(git_repo, "pkg/b.md", "b, a longer text so that git can tell it apart\n")
    write(git_repo, "pkg/i.png", "not really a picture\n")
    write(git_repo, "docs/x.md", "[a](../pkg/a.md)\n")
    commit(git_repo)
    move(git_repo, "pkg", "group/pkg")

    assert main(["--path", str(git_repo), "check", "--changed"]) == 1
    assert "-> suggested (moved): group/pkg/a.md" in capsys.readouterr().out
    assert main(["--path", str(git_repo), "fix", "--changed"]) == 1
    assert main(["--path", str(git_repo), "fix", "--changed", "--apply"]) == 0
    assert read(git_repo, "README.md") == (
        "[d](group/pkg/) [r](./group/pkg/a.md#part-a) [r](group/pkg/a.md) [n](group/pkg/a)"
        " ![i](group/pkg/i.png)\n@./group/pkg/a.md\n"
    )
    assert read(git_repo, "group/pkg/a.md") == (
        "# Part A\n[same](b.md) [up](../../top.md#top) [lib](../../lib/README.md)"
        " [out](../../out/made.md) [root](docs/x.md)\n"
    )
    assert read(git_repo, "docs/x.md") == "[a](../group/pkg/a.md)\n"
    capsys.readouterr()
    assert main(["--path", str(git_repo), "check"]) == 0


def test_bare_link_stays_relative_to_its_file(git_repo: Path, write) -> None:
    write(git_repo, "docs/a.md", "[b](b.md)\n")
    write(git_repo, "docs/b.md", "b\n")
    commit(git_repo)
    move(git_repo, "docs/b.md", "docs/sub/c.md")
    assert main(["--path", str(git_repo), "fix", "--changed", "--apply"]) == 0
    assert read(git_repo, "docs/a.md") == "[b](sub/c.md)\n"


def test_extensionless_link_of_a_moved_file_to_a_page_that_stayed(git_repo: Path, write) -> None:
    write(git_repo, "docs/a.md", "[b](b) and a longer text so that git can tell it apart\n")
    write(git_repo, "docs/b.md", "b\n")
    commit(git_repo)
    move(git_repo, "docs/a.md", "docs/deep/a.md")
    assert main(["--path", str(git_repo), "fix", "--changed", "--apply"]) == 0
    assert read(git_repo, "docs/deep/a.md").startswith("[b](../b) ")


def test_same_named_files_do_not_confuse_the_move(git_repo: Path, write) -> None:
    write(git_repo, "README.md", "[a](a/SKILL.md) [a](a/SKILL.md#x)\n")
    write(git_repo, "a/SKILL.md", "# X\nskill a\n")
    write(git_repo, "b/SKILL.md", "another skill, b\n")
    commit(git_repo)
    move(git_repo, "a/SKILL.md", "c/SKILL.md")
    assert main(["--path", str(git_repo), "fix", "--diff", "HEAD", "--apply"]) == 0
    assert read(git_repo, "README.md") == "[a](c/SKILL.md) [a](c/SKILL.md#x)\n"


def test_link_out_of_a_submodule_follows_its_moved_file(
    git_repo: Path, write, tmp_path: Path
) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    git(lib, "init", "-q")
    write(lib, "docs/a.md", "[p](../../README.md)\n")
    commit(lib)
    write(git_repo, "README.md", "parent\n")
    git(git_repo, "submodule", "add", "-q", str(lib), "lib")
    commit(git_repo)
    sub = git_repo / "lib"
    move(sub, "docs/a.md", "docs/deep/a.md")
    assert main(["--path", str(sub), "fix", "--changed", "--apply"]) == 0
    assert read(sub, "docs/deep/a.md") == "[p](../../../README.md)\n"


def test_name_that_needs_brackets_is_suggested_but_not_written(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "[a](a.md)\n")
    write(git_repo, "a.md", "text\n")
    commit(git_repo)
    move(git_repo, "a.md", "a b.md")
    assert main(["--path", str(git_repo), "fix", "--changed", "--apply"]) == 1
    assert "suggested (moved): a b.md" in capsys.readouterr().out
    assert read(git_repo, "README.md") == "[a](a.md)\n"


def test_earlier_breaks_are_left_alone(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "[old](x/deep/f.md)\n")
    write(git_repo, "y/x/deep/f.md", "f\n")
    write(git_repo, "z/f.md", "another f\n")
    commit(git_repo)
    assert main(["--path", str(git_repo), "fix", "--changed", "--apply"]) == 0
    assert "1 broken link already there" in capsys.readouterr().err
    assert read(git_repo, "README.md") == "[old](x/deep/f.md)\n"


@pytest.mark.parametrize("args", [("--staged",), ("--diff", "HEAD..HEAD")])
def test_fix_refuses_what_it_cannot_write(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str], args: tuple[str, ...]
) -> None:
    write(git_repo, "README.md", "x\n")
    commit(git_repo)
    assert main(["--path", str(git_repo), "fix", *args]) == 2
    assert "--changed" in capsys.readouterr().err
