"""`notes list|show`: read repo notes in the source, whatever is installed."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from skill_tools.cli import main

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"
NOTES = Path("plugins/one/skills/alpha/repo-notes")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def source(tmp_path: Path, make_repo) -> Path:
    root = make_repo(tmp_path / "source").resolve()
    write(root / NOTES / "owner/a/README.md", "# A\n")
    write(root / NOTES / "owner/a/Auth.md", "login\n")
    write(root / NOTES / "owner/b/README.md", "# B と\n")
    return root


@pytest.fixture
def project(tmp_path: Path, source: Path) -> Path:
    root = (tmp_path / "project").resolve()
    configure(root, source, "repo_id: Owner/A\n")
    return root


def configure(root: Path, source: Path, extra: str = "") -> None:
    write(
        root / "skill-tools.yaml",
        f"source:\n  type: local\n  path: {source.as_posix()}\n{extra}",
    )


def rows(out: str) -> list[list[str]]:
    return [line.split() for line in out.splitlines()]


def test_list_shows_every_repository_and_needs_no_install(source, project, capsys) -> None:
    assert main(["notes", "list"], cwd=project) == 0

    header, a, b = rows(capsys.readouterr().out)
    assert header == ["skill", "from", "files", "bytes", "path"]
    assert a == ["alpha", "owner/a", "2", "10", str(source / NOTES / "owner/a")]
    # The size counts bytes, not characters.
    assert b[:4] == ["alpha", "owner/b", "1", str(len("# B と\n".encode()))]


def test_list_filters_by_skill_and_repository(source, project, capsys) -> None:
    assert main(["notes", "list", ALPHA_ID, "--from", "OWNER/B", "--json"], cwd=project) == 0
    [item] = json.loads(capsys.readouterr().out)
    assert (item["canonicalId"], item["from"]) == (ALPHA_ID, "owner/b")
    assert [file["name"] for file in item["files"]] == ["README.md"]

    assert main(["notes", "list", "--from", "."], cwd=project) == 0
    assert [row[1] for row in rows(capsys.readouterr().out)] == ["from", "owner/a"]

    assert main(["notes", "list", "--from", "owner/x"], cwd=project) == 0
    assert capsys.readouterr().out == "(no repo notes)\n"
    assert main(["notes", "list", "--from", "owner/x", "--json"], cwd=project) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_show_prints_the_own_notes_with_the_readme_first(source, project, capsys) -> None:
    assert main(["notes", "show", "alpha"], cwd=project) == 0

    folder = source / NOTES / "owner/a"
    assert capsys.readouterr().out == (
        f"==> {folder / 'README.md'} <==\n# A\n\n==> {folder / 'Auth.md'} <==\nlogin\n"
    )


def test_show_reads_another_repository_that_the_config_does_not_include(project, capsys) -> None:
    assert main(["notes", "show", "alpha", "--from", "owner/b"], cwd=project) == 0
    out = capsys.readouterr().out
    assert "# B と" in out and "# A" not in out


def test_show_without_notes_names_who_has_some(source, project, capsys) -> None:
    configure(project, source, "repo_id: owner/c\n")
    assert main(["notes", "show", "alpha"], cwd=project) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no repo notes of owner/c (repositories with notes: owner/a, owner/b)" in captured.err


@pytest.mark.parametrize("command", [("show", "alpha"), ("list", "--from", ".")])
def test_an_unknown_own_repository_is_an_error(source, project, capsys, command) -> None:
    configure(project, source)
    assert main(["notes", *command], cwd=project) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "--from owner/repo" in captured.err


def test_the_name_hidden_by_an_alias_is_not_printed(source, project, capsys) -> None:
    for command in (
        ("init", "-q"),
        ("remote", "add", "origin", "https://github.com/owner/secret.git"),
    ):
        subprocess.run(["git", *command], cwd=project, check=True)
    config = write(source.parent / "explicit.yaml", (project / "skill-tools.yaml").read_text())
    config.write_text(config.read_text().replace("repo_id: Owner/A\n", ""))

    assert main(["notes", "show", "alpha", "--config", str(config)], cwd=project) == 2
    captured = capsys.readouterr()
    assert "secret" not in captured.out + captured.err


@pytest.mark.parametrize(
    "command", [("show", "nope"), ("list", "nope"), ("show", "alpha", "--from", "bad")]
)
def test_a_wrong_skill_or_repository_is_an_error(project, command) -> None:
    assert main(["notes", *command], cwd=project) == 2


def test_notes_of_a_github_source(source, project, fake_github, capsys) -> None:
    args = fake_github.add_directory(source, ())
    assert main(["notes", "show", "alpha", *args], cwd=project) == 0
    out = capsys.readouterr().out
    assert "==> https://github.com/" in out and "# A" in out


def test_the_note_about_a_link_install_leads_to_a_command_that_works(
    tmp_path, source, project, capsys
) -> None:
    store = f"store:\n  path: {(tmp_path / 'store').as_posix()}\n"
    configure(project, source, f"repo_id: owner/a\n{store}")
    assert main(["skills", "install", "--mode", "link", "alpha"], cwd=project) == 0
    assert f"`skill-tools notes show {ALPHA_ID}`" in capsys.readouterr().err

    assert main(["notes", "show", ALPHA_ID], cwd=project) == 0
    assert "# A" in capsys.readouterr().out
