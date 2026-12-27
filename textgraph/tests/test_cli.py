from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from textgraph.cli import main
from textgraph.scan import is_script_file, is_text_file

# pre-commit auto-bumps the patch version, so read it instead of hard-coding.
MANIFEST_VERSION = tomllib.loads(
    (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8")
)["project"]["version"]


def test_version_prints_command_and_manifest_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Outside any repository: --version needs neither git nor a config.
    monkeypatch.chdir(tmp_path)
    assert main(["--version"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.splitlines() == [f"textgraph {MANIFEST_VERSION}"]


def test_gitignored_files_are_not_link_sources(git_repo: Path, write) -> None:
    write(git_repo, ".gitignore", "secret.md\n")
    write(git_repo, "secret.md", "[x](./nope.md)\n")
    write(git_repo, "README.md", "hi\n")
    assert main(["--path", str(git_repo), "check"]) == 0


def test_checks_default_text_extensions_and_skips_code(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("a.md", "b.mdc", "c.txt", "d.rst", "skip.py"):
        write(git_repo, name, "[x](./no.md)\n")
    assert main(["--path", str(git_repo), "check"]) == 1
    out = capsys.readouterr().out
    assert all(name in out for name in ("a.md", "b.mdc", "c.txt", "d.rst"))
    assert "skip.py" not in out


def test_walks_up_to_git_root_from_subdirectory(
    git_repo: Path, write, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write(git_repo, "README.md", "[x](./missing.md)\n")
    nested = git_repo / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)
    assert main(["check"]) == 1
    assert "README.md" in capsys.readouterr().out


@pytest.mark.parametrize("command", [["check"], ["fix"], ["impact", "a.md"], ["urls", "--dry-run"]])
def test_outside_a_repository_exits_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    assert main(["--path", str(tmp_path), *command]) == 2
    assert "not a git repository" in capsys.readouterr().err


def test_script_file_classification() -> None:
    assert is_script_file("tools/foo.py")
    assert is_script_file("src/app.ts")
    assert is_script_file("Justfile")
    assert is_script_file("path/Makefile")
    assert not is_script_file("README.md")
    assert not is_script_file("notes.txt")
    assert not is_text_file("foo.py")
    assert not is_text_file("justfile")


@pytest.mark.parametrize(
    "command", [["check"], ["fix"], ["impact", "README.md"], ["urls", "--dry-run"]]
)
def test_invalid_config_exits_two_with_path(
    git_repo: Path, write, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    write(git_repo, "README.md", "ok\n")
    write(git_repo, ".textgraph.toml", 'exclude = "a/**"\n')
    assert main(["--path", str(git_repo), *command]) == 2
    err = capsys.readouterr().err
    assert str((git_repo / ".textgraph.toml").resolve()) in err
    assert "array of strings" in err
