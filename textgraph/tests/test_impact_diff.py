"""``impact`` with a diff, and across submodules."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_moves import commit, git, move

from textgraph.cli import main


def impact(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict:
    capsys.readouterr()
    assert main(["--path", str(root), "impact", "--json", *args]) == 0
    return json.loads(capsys.readouterr().out)


def by_target(data: dict) -> dict[str, tuple[str, str | None, list[str]]]:
    return {
        item["target"]: (
            item["change"],
            item["moved_to"],
            [f"{link['source']}:{link['line']}" for link in item["inbound"]],
        )
        for item in data["targets"]
    }


@pytest.mark.parametrize("flag", ["--changed", "--staged"])
def test_lists_files_the_change_left_alone(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    write(git_repo, "README.md", "[c](conf.toml)\n[m](m.md) [d](d.md) [k](keep.md)\n")
    write(git_repo, "also.md", "[c](conf.toml)\n")
    write(git_repo, "conf.toml", "a = 1\n")
    write(git_repo, "m.md", "this one is moved\n")
    write(git_repo, "d.md", "deleted, with other words\n")
    write(git_repo, "keep.md", "kept [self](#x)\n")
    commit(git_repo)
    write(git_repo, "conf.toml", "a = 2\n")
    write(git_repo, "also.md", "[c](conf.toml) edited in the same change\n")
    move(git_repo, "m.md", "sub/m.md")
    (git_repo / "d.md").unlink()
    git(git_repo, "add", "-A")
    assert by_target(impact(git_repo, capsys, flag)) == {
        "conf.toml": ("modified", None, ["README.md:1"]),
        "d.md": ("deleted", None, ["README.md:2"]),
        "m.md": ("moved", "sub/m.md", ["README.md:2"]),
    }
    assert main(["--path", str(git_repo), "impact", flag]) == 0
    assert "m.md (moved to sub/m.md)\n  README.md:2: m.md\n" in capsys.readouterr().out


def test_nothing_changed(git_repo: Path, write, capsys: pytest.CaptureFixture[str]) -> None:
    write(git_repo, "README.md", "x\n")
    commit(git_repo)
    assert main(["--path", str(git_repo), "impact", "--changed"]) == 0
    assert capsys.readouterr().out == "(none)\n"


@pytest.mark.parametrize("args", [(), ("README.md", "--changed")])
def test_needs_a_file_or_a_diff(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str], args: tuple[str, ...]
) -> None:
    write(git_repo, "README.md", "x\n")
    assert main(["--path", str(git_repo), "impact", *args]) == 2
    assert "either" in capsys.readouterr().err


def test_own_headings_are_not_references(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "# A\n[a](#a)\n")
    data = impact(git_repo, capsys, "README.md")
    assert (data["inbound"], data["outbound"]) == ([], [])


def test_recurse_follows_links_between_repositories(
    git_repo: Path, write, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    git(lib, "init", "-q")
    write(lib, "guide.md", "guide\n")
    write(lib, "in.md", "[g](guide.md) [p](../README.md)\n")
    commit(lib)
    git(git_repo, "submodule", "add", "-q", str(lib), "lib")
    write(git_repo, "README.md", "[g](lib/guide.md)\n")
    commit(git_repo)

    data = impact(git_repo, capsys, "lib/guide.md", "--recurse-submodules")
    assert [link["source"] for link in data["inbound"]] == ["README.md", "lib/in.md"]
    data = impact(git_repo, capsys, "README.md", "--recurse-submodules")
    assert [link["source"] for link in data["inbound"]] == ["lib/in.md"]
    assert [link["resolved"] for link in data["outbound"]] == ["lib/guide.md"]

    write(git_repo / "lib", "guide.md", "guide, edited\n")
    assert by_target(impact(git_repo, capsys, "--changed", "--recurse-submodules")) == {
        "lib/guide.md": ("modified", None, ["README.md:1", "lib/in.md:1"])
    }
    assert impact(git_repo, capsys, "--changed") == {"targets": []}
