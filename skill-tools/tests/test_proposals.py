"""`proposals`: copy a skill as a proposal without registering or running anything."""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

import pytest

from skill_tools import proposals
from skill_tools.cli import main
from skill_tools.proposals import read_proposal


@pytest.fixture
def env(tmp_path: Path, make_repo, write_config, monkeypatch: pytest.MonkeyPatch):
    source = make_repo(tmp_path / "source").resolve()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(source / "fb"))
    project = (tmp_path / "project").resolve()
    skill = project / ".claude" / "skills" / "gamma"
    (skill / "scripts").mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: gamma\ndescription: gamma skill\n---\n\n# gamma\n", encoding="utf-8"
    )
    (skill / "scripts" / "run.bin").write_bytes(b"\x00\xff\r\n")
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    subprocess.run(
        ["git", "-C", str(project), "remote", "add", "origin", "https://github.com/Me/App.git"],
        check=True,
    )
    return source, project, config, skill


def _run(env, *argv: str, cwd: Path | None = None) -> int:
    _, project, config, _ = env
    return main(["proposals", *argv, "--config", str(config)], cwd=cwd or project)


def _add(env, capsys, *extra: str, reason: str = "Any uv repo\n\nmore") -> Path:
    assert _run(env, "add", ".claude/skills/gamma", "--reason", reason, *extra) == 0
    return Path(capsys.readouterr().out.splitlines()[-1])


def test_add_copies_the_files_and_records_where_they_came_from(env, capsys) -> None:
    source, project, _, skill = env
    (skill / ".env").write_text("TOKEN=x\n", encoding="utf-8")
    (skill / ".venv").mkdir()
    (skill / ".venv" / "lib.py").write_text("x\n", encoding="utf-8")
    (skill / "CHANGELOG.md").write_text("# Log\n", encoding="utf-8")

    # From a subfolder: the recorded path is still relative to the repository.
    assert (
        _run(env, "add", "../skills/gamma", "--reason", "Any uv repo\n\nmore", cwd=skill.parent)
        == 0
    )

    captured = capsys.readouterr()
    *copied, last = captured.out.splitlines()
    size = (skill / "SKILL.md").stat().st_size
    assert copied == [f"copy\tSKILL.md\t{size}", "copy\tscripts/run.bin\t4"]
    folder = Path(last)
    assert folder.parent == source / "fb" / "proposals" / "gamma"
    assert captured.err == "note: CHANGELOG.md is not copied\n"
    written = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
    assert written == ["files/SKILL.md", "files/scripts/run.bin", "proposal.md"]
    assert (folder / "files/scripts/run.bin").read_bytes() == b"\x00\xff\r\n"
    proposal = read_proposal(folder)
    data = proposal.frontmatter
    assert proposal.reason == "Any uv repo\n\nmore\n"
    assert (data["name"], data["status"], data["title"]) == ("gamma", "open", "Any uv repo")
    assert (data["from"], data["origin_path"]) == ("me/app", ".claude/skills/gamma")
    assert data["files"]["scripts/run.bin"] == hashlib.sha256(b"\x00\xff\r\n").hexdigest()
    assert str(project) not in (folder / "proposal.md").read_text(encoding="utf-8")


def test_a_folder_outside_the_repository_is_recorded_without_its_path(
    env, capsys, tmp_path: Path
) -> None:
    outside = tmp_path / "elsewhere"
    env[3].rename(outside)
    assert _run(env, "add", str(outside), "--reason", "r") == 0
    folder = Path(capsys.readouterr().out.splitlines()[-1])
    assert read_proposal(folder).frontmatter["origin_path"] is None
    assert str(tmp_path) not in (folder / "proposal.md").read_text(encoding="utf-8")


def test_dry_run_lists_the_files_and_writes_nothing(env, capsys) -> None:
    assert _run(env, "add", ".claude/skills/gamma", "--reason", "r", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "would copy\tscripts/run.bin\t4\n" in out
    assert not (env[0] / "fb").exists()


def _no_skill_md(skill: Path) -> None:
    (skill / "SKILL.md").unlink()


def _no_description(skill: Path) -> None:
    (skill / "SKILL.md").write_text("---\nname: gamma\n---\n", encoding="utf-8")


def _unsafe_name(skill: Path) -> None:
    (skill / "SKILL.md").write_text("---\nname: ../up\ndescription: d\n---\n", encoding="utf-8")


def _registered_name(skill: Path) -> None:
    (skill / "SKILL.md").write_text("---\nname: Alpha\ndescription: d\n---\n", encoding="utf-8")


def _file_link(skill: Path) -> None:
    (skill / "key").symlink_to(skill.parents[2] / ".git" / "config")


def _folder_link(skill: Path) -> None:
    moved = skill.rename(skill.with_name("real"))
    skill.symlink_to(moved, target_is_directory=True)


def _too_many(skill: Path) -> None:
    for index in range(proposals.MAX_FILES):
        (skill / f"{index}.txt").write_text("x", encoding="utf-8")


def _too_large(skill: Path) -> None:
    with (skill / "big").open("wb") as stream:
        stream.truncate(proposals.MAX_BYTES + 1)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_no_skill_md, "no SKILL.md"),
        (_no_description, "'description'"),
        (_unsafe_name, "not usable as a folder name"),
        (_registered_name, "plugins/one/skills/alpha/SKILL.md"),
        pytest.param(
            _file_link, "holds links", marks=pytest.mark.skipif(os.name == "nt", reason="symlink")
        ),
        pytest.param(
            _folder_link, "is a link", marks=pytest.mark.skipif(os.name == "nt", reason="symlink")
        ),
        (_too_many, "too many files"),
        (_too_large, "too large"),
    ],
)
def test_a_refused_folder_leaves_nothing(env, capsys, change, message: str) -> None:
    change(env[3])
    assert _run(env, "add", ".claude/skills/gamma", "--reason", "r") == 2
    captured = capsys.readouterr()
    assert message in captured.err
    assert captured.out == ""
    assert not (env[0] / "fb").exists()


def test_an_empty_reason_is_refused(env, capsys) -> None:
    assert _run(env, "add", ".claude/skills/gamma", "--reason", " \n") == 2
    assert not (env[0] / "fb").exists()


def test_a_failed_write_leaves_neither_the_record_nor_the_copy(
    env, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(proposals.os, "rename", fail)
    assert _run(env, "add", ".claude/skills/gamma", "--reason", "r") == 1
    assert "disk full" in capsys.readouterr().err
    assert not (env[0] / "fb" / "proposals").exists()


def test_a_second_proposal_warns_and_keeps_the_first(env, capsys) -> None:
    first = _add(env, capsys)
    assert _run(env, "add", ".claude/skills/gamma", "--reason", "again") == 0
    captured = capsys.readouterr()
    assert f"gamma already has an open proposal: {first}" in captured.err
    second = Path(captured.out.splitlines()[-1])
    assert second != first
    assert (first / "proposal.md").is_file() and (second / "proposal.md").is_file()


def test_a_feedback_root_outside_the_source_is_pointed_out(
    env, capsys, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(tmp_path / "cache"))
    assert _run(env, "add", ".claude/skills/gamma", "--reason", "r") == 0
    assert "stays on this machine" in capsys.readouterr().err


def test_proposals_are_not_listed_as_feedback(env, capsys) -> None:
    _add(env, capsys)
    assert main(["feedback", "list", "--config", str(env[2])], cwd=env[1]) == 0
    assert capsys.readouterr().out == "(no feedback)\n"
