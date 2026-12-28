"""`skills diff`: the installed files compared with the source, without writing anything."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_tools.cli import main

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"
INSTALLED = Path(".claude/skills/alpha")


@pytest.fixture
def env(tmp_path: Path, make_repo, write_config):
    source = make_repo(tmp_path / "source").resolve()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {(tmp_path / 'store').resolve().as_posix()}\n")
    project = (tmp_path / "project").resolve()
    project.mkdir()
    return source / "plugins/one/skills/alpha", project, config


def _run(config: Path, project: Path, *argv: str) -> int:
    return main(["skills", *argv, "--config", str(config)], cwd=project)


def _tree(root: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.mark.parametrize("mode", ["copy", "link"])
def test_diff_goes_from_the_installed_files_to_the_source(env, mode: str, capsys) -> None:
    alpha, project, config = env
    assert _run(config, project, "install", "--mode", mode, "alpha") == 0
    capsys.readouterr()
    assert _run(config, project, "diff", "alpha") == 0
    assert capsys.readouterr().out == "(no differences)\n"

    # One file edited here, one changed in the source, one new, one not UTF-8.
    guide = project / INSTALLED / "references" / "guide.md"
    guide.write_text("mine\n", encoding="utf-8")
    with (alpha / "SKILL.md").open("a", encoding="utf-8") as stream:
        stream.write("more\n")
    (alpha / "new.md").write_text("new\n", encoding="utf-8")
    (alpha / "data.bin").write_bytes(b"\xff\xfe")
    (alpha / "CHANGELOG.md").write_text("# Log\n", encoding="utf-8")
    (project / INSTALLED / "scratch.txt").write_text("x\n", encoding="utf-8")
    before = _tree(project)

    assert _run(config, project, "diff", "alpha") == 0

    captured = capsys.readouterr()
    out = captured.out
    assert "-mine\n+alpha guide\n" in out
    assert "+more\n" in out
    assert "--- /dev/null\n+++ b/.claude/skills/alpha/new.md\n" in out
    assert ".claude/skills/alpha/data.bin: not UTF-8; contents not shown\n" in out
    assert "CHANGELOG" not in out and "scratch" not in out
    assert ALPHA_ID in captured.err
    assert _tree(project) == before


def test_diff_shows_a_file_gone_from_the_source(env, capsys) -> None:
    alpha, project, config = env
    assert _run(config, project, "install", "alpha") == 0
    (alpha / "references" / "guide.md").unlink()
    capsys.readouterr()

    assert _run(config, project, "diff", "alpha") == 0
    assert "+++ /dev/null\n@@ -1 +0,0 @@\n-alpha guide\n" in capsys.readouterr().out


def test_diff_of_a_github_source(env, fake_github, capsys) -> None:
    alpha, project, _ = env
    root = alpha.parents[3]
    args = fake_github.add_directory(root, ())
    assert main(["skills", "install", *args, "alpha"], cwd=project) == 0
    (alpha / "references" / "guide.md").write_text("newer\n", encoding="utf-8")
    fake_github.add_directory(root, ())
    capsys.readouterr()

    assert main(["skills", "diff", *args, "alpha"], cwd=project) == 0
    assert "-alpha guide\n+newer\n" in capsys.readouterr().out


def test_diff_errors(env, tmp_path: Path, make_repo, write_config, capsys) -> None:
    alpha, project, config = env
    assert _run(config, project, "diff", "alpha") == 4  # not installed
    assert _run(config, project, "install", "alpha") == 0
    other = make_repo(tmp_path / "other")
    elsewhere = write_config(tmp_path / "other.yaml", other, tmp_path / "other.json")
    assert _run(elsewhere, project, "diff", "alpha") == 4  # another source

    installed = project / INSTALLED
    installed.rename(tmp_path / "moved")
    capsys.readouterr()
    assert _run(config, project, "diff", "alpha") == 4
    assert "is missing" in capsys.readouterr().err
    (tmp_path / "moved").rename(installed)

    (alpha / "SKILL.md").unlink()
    assert _run(config, project, "diff", "alpha") == 2  # gone from the catalog
