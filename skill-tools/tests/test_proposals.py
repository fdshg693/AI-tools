"""`proposals`: copy a skill as a proposal without registering or running anything."""

from __future__ import annotations

import hashlib
import json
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


ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"


def test_list_shows_open_proposals_and_filters_by_repository(env, capsys, tmp_path: Path) -> None:
    mine = _add(env, capsys)
    elsewhere = tmp_path / "plain"
    elsewhere.mkdir()
    assert _run(env, "add", str(env[3]), "--reason", "no repo", cwd=elsewhere) == 0
    capsys.readouterr()

    assert _run(env, "list") == 0
    header, *rows = capsys.readouterr().out.splitlines()
    assert header.split() == ["created", "name", "status", "from", "files", "title", "path"]
    assert len(rows) == 2

    assert _run(env, "list", "--from", ".", "--json") == 0
    captured = capsys.readouterr()
    (item,) = json.loads(captured.out)
    assert "1 more without a recorded repository" in captured.err
    assert (item["path"], item["from"]) == (str(mine), "me/app")
    assert item["reason"] == "Any uv repo\n\nmore\n"

    assert _run(env, "list", "--from", "other/repo") == 0
    assert capsys.readouterr().out == "(no proposals)\n"
    assert _run(env, "list", "--from", ".", cwd=elsewhere) == 2


def test_list_goes_on_past_a_broken_record(env, capsys) -> None:
    good = _add(env, capsys)
    broken = _add(env, capsys)
    (broken / "proposal.md").write_text("---\nid: [\n---\n", encoding="utf-8")
    assert _run(env, "list") == 0
    captured = capsys.readouterr()
    assert str(good) in captured.out and str(broken) not in captured.out
    assert "broken frontmatter" in captured.err


def test_resolve_records_the_outcome_and_keeps_the_rest(env, capsys) -> None:
    folder = _add(env, capsys)
    before = read_proposal(folder)
    copy = (folder / "files" / "SKILL.md").read_bytes()

    argv = ["--as", "registered", "--id", ALPHA_ID, "--note", "renamed"]
    assert _run(env, "resolve", str(folder / "proposal.md"), *argv) == 0

    captured = capsys.readouterr()
    assert (captured.out, captured.err) == (f"{folder}\n", "")
    after = read_proposal(folder)
    assert after.reason == before.reason
    assert (folder / "files" / "SKILL.md").read_bytes() == copy
    assert (
        after.frontmatter.items()
        >= {
            **before.frontmatter,
            "status": "resolved",
            "resolution": "registered",
            "canonical_id": ALPHA_ID,
            "note": "renamed",
        }.items()
    )
    assert _run(env, "list") == 0
    assert capsys.readouterr().out == "(no proposals)\n"
    assert _run(env, "list", "--all") == 0
    assert f"resolved:registered ({ALPHA_ID})" in capsys.readouterr().out


def test_resolve_warns_about_an_id_outside_the_catalog(env, capsys) -> None:
    folder = _add(env, capsys)
    assert _run(env, "resolve", str(folder), "--as", "registered", "--id", "gamma") == 0
    assert "gamma is not in the catalog" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["--as", "registered"], ["--as", "declined", "--id", ALPHA_ID]])
def test_resolve_refuses_a_wrong_use_of_id(env, capsys, argv: list[str]) -> None:
    folder = _add(env, capsys)
    assert _run(env, "resolve", str(folder), *argv) == 2
    assert read_proposal(folder).status == "open"


def test_resolve_refuses_paths_that_are_not_proposals(env, capsys, tmp_path: Path) -> None:
    folder = _add(env, capsys)
    outside = tmp_path / folder.name
    outside.mkdir()
    (outside / "proposal.md").write_bytes((folder / "proposal.md").read_bytes())
    for path in (outside, folder.parent, folder / "files", folder.with_name("20000101-000000")):
        assert _run(env, "resolve", str(path), "--as", "declined") == 2
    if os.name != "nt":
        link = folder.with_name("20000101-000000")
        link.symlink_to(outside, target_is_directory=True)
        assert _run(env, "resolve", str(link), "--as", "declined") == 2
        assert "link" in capsys.readouterr().err.splitlines()[-1]


def _install(env, *argv: str) -> int:
    return main(["skills", *argv, "--config", str(env[2])], cwd=env[1])


def test_a_proposal_registered_by_hand_can_be_adopted_where_it_was_made(env, capsys) -> None:
    source, _, _, skill = env
    folder = _add(env, capsys)
    # What the maintainer does by hand after reading the copy.
    registered = source / "plugins" / "one" / "skills" / "gamma"
    (folder / "files").rename(registered)
    canonical_id = "plugins/one/skills/gamma/SKILL.md"
    assert _run(env, "resolve", str(folder), "--as", "registered", "--id", canonical_id) == 0
    assert capsys.readouterr().err == ""

    assert _install(env, "adopt", "gamma") == 0
    assert canonical_id in capsys.readouterr().out
    # A name that is registered now is refused.
    assert _run(env, "add", str(skill), "--reason", "again") == 2


def test_a_proposal_changed_before_registration_is_installed_over_the_original(env, capsys) -> None:
    source, _, _, skill = env
    folder = _add(env, capsys)
    registered = source / "plugins" / "one" / "skills" / "gamma"
    (folder / "files").rename(registered)
    with (registered / "SKILL.md").open("a", encoding="utf-8") as stream:
        stream.write("general\n")
    assert _install(env, "adopt", "gamma") == 4
    assert _install(env, "install", "--overwrite", "gamma") == 0
    assert (skill / "SKILL.md").read_bytes() == (registered / "SKILL.md").read_bytes()
