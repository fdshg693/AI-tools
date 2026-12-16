"""`adopt`: record identical unmanaged skill directories in the manifest without moving files."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.config import events_path
from skill_tools.install.state import load_project_manifest, manifest_path
from skill_tools.install.scope import InstallScope
from skill_tools.install.unmanaged import (
    AdoptPlan,
    FoundDirectory,
    execute_adopt,
    find_unmanaged,
)
from skill_tools.models import InstallError

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"
ALPHA_DIR = Path("plugins/one/skills/alpha")


@pytest.fixture
def env(tmp_path: Path, make_repo, write_config):
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {(tmp_path / 'store').resolve().as_posix()}\n")
    return source, project.resolve(), config


def _copy_alpha(source: Path, destination: Path, name: str = "alpha") -> Path:
    target = destination / name
    shutil.copytree(source / ALPHA_DIR, target)
    return target


def _adopt(config: Path, cwd: Path, *argv: str) -> int:
    return main(["skills", "adopt", "--config", str(config), *argv], cwd=cwd)


def _entries(project: Path) -> list[dict]:
    return load_project_manifest(project)["entries"]


def _events() -> list[dict]:
    path = events_path()
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_identical_copy_is_recorded_in_place(env, capsys) -> None:
    source, project, config = env
    target = _copy_alpha(source, project / ".claude" / "skills")
    (target / "__pycache__").mkdir()
    (target / "__pycache__" / "x.pyc").write_bytes(b"cache")
    mtime = (target / "SKILL.md").stat().st_mtime_ns

    assert _adopt(config, project, "alpha") == 0

    out = capsys.readouterr().out
    assert f"adopt\t{ALPHA_ID}\t" in out
    [entry] = _entries(project)
    assert entry["canonicalId"] == ALPHA_ID
    assert entry["installPath"] == ".claude/skills/alpha"
    assert entry["target"] is None
    assert entry["mode"] == "copy"
    assert set(entry["files"]) == {"SKILL.md", "references/guide.md"}
    assert (target / "SKILL.md").stat().st_mtime_ns == mtime
    assert (target / "__pycache__" / "x.pyc").exists()
    # The adopted entry is a normal managed copy: no drift, nothing to update.
    assert main(["skills", "update", "--config", str(config), "--dry-run"], cwd=project) == 0
    assert "drift" not in capsys.readouterr().err
    [event] = [e for e in _events() if e["operation"] == "adopt"]
    assert (event["id"], event["scope"], event["mode"]) == (ALPHA_ID, "project", "copy")
    assert not [e for e in _events() if e["operation"] == "install"]


def test_path_selector_and_dry_run(env, capsys) -> None:
    source, project, config = env
    _copy_alpha(source, project / ".claude" / "skills")

    assert _adopt(config, project, ".claude/skills/alpha", "--dry-run") == 0

    assert "would adopt" in capsys.readouterr().out
    assert not manifest_path(project).exists()
    assert _events() == []


def test_modified_copy_is_refused_with_exit_4(env, capsys) -> None:
    source, project, config = env
    target = _copy_alpha(source, project / ".claude" / "skills")
    (target / "notes.txt").write_text("mine\n", encoding="utf-8")

    assert _adopt(config, project, "alpha") == 4

    err = capsys.readouterr().err
    assert f"skills install --overwrite {ALPHA_ID}" in err
    assert not manifest_path(project).exists()


def test_unknown_skill_is_refused_with_exit_2(env, capsys) -> None:
    _, project, config = env
    mine = project / ".claude" / "skills" / "mine"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("---\nname: mine\ndescription: d\n---\n", encoding="utf-8")

    assert _adopt(config, project, "mine") == 2
    assert not manifest_path(project).exists()


def test_one_bad_selection_adopts_nothing(env, capsys) -> None:
    source, project, config = env
    _copy_alpha(source, project / ".claude" / "skills")
    beta = project / ".claude" / "skills" / "beta"
    shutil.copytree(source / "plugins" / "two" / "beta", beta)
    (beta / "SKILL.md").write_text("---\nname: beta\ndescription: edited\n---\n", "utf-8")

    assert _adopt(config, project, "alpha", "beta") == 4
    assert not manifest_path(project).exists()


def test_all_adopts_identical_and_skips_the_rest(env, capsys) -> None:
    source, project, config = env
    _copy_alpha(source, project / ".claude" / "skills")
    mine = project / ".claude" / "skills" / "mine"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("---\nname: mine\ndescription: d\n---\n", encoding="utf-8")

    assert _adopt(config, project, "--all") == 0

    assert "skip: .claude/skills/mine" in capsys.readouterr().err
    assert [e["installPath"] for e in _entries(project)] == [".claude/skills/alpha"]


def test_selector_or_all_is_required(env, capsys) -> None:
    _, project, config = env
    assert _adopt(config, project) == 2
    assert _adopt(config, project, "--all", "alpha") == 2


def test_unmatched_selector_exits_4(env, capsys) -> None:
    _, project, config = env
    assert _adopt(config, project, "nothing") == 4
    assert "no unmanaged skill matches" in capsys.readouterr().err


def test_directory_name_must_match_the_skill(env, capsys) -> None:
    source, project, config = env
    _copy_alpha(source, project / ".claude" / "skills", name="alpha-old")

    assert _adopt(config, project, "alpha-old") == 2
    assert "no target places this skill here" in capsys.readouterr().err


def test_target_is_inferred_from_the_destination(env, capsys) -> None:
    source, project, config = env
    with config.open("a", encoding="utf-8") as stream:
        stream.write("targets:\n  codex:\n    destination: .codex/skills\n")
    _copy_alpha(source, project / ".codex" / "skills")

    assert _adopt(config, project, ".codex/skills/alpha") == 0

    [entry] = _entries(project)
    assert (entry["target"], entry["destination"]) == ("codex", ".codex/skills")


def test_ambiguous_target_needs_target_option(env, capsys) -> None:
    source, project, config = env
    with config.open("a", encoding="utf-8") as stream:
        stream.write("targets:\n  claude:\n    destination: .claude/skills\n")
    _copy_alpha(source, project / ".claude" / "skills")

    assert _adopt(config, project, "alpha") == 2
    assert "--target" in capsys.readouterr().err
    assert _adopt(config, project, "alpha", "--target", "nope") == 2

    assert _adopt(config, project, "alpha", "--target", "default") == 0
    assert _entries(project)[0]["target"] is None


def test_same_skill_and_target_already_managed_is_refused(env, capsys) -> None:
    source, project, config = env
    with config.open("a", encoding="utf-8") as stream:
        stream.write(
            "targets:\n  a:\n    destination: .a/skills\n  b:\n    destination: .a/skills\n"
        )
    assert (
        main(["skills", "install", "alpha", "--target", "a", "--config", str(config)], cwd=project)
        == 0
    )
    # Another copy reachable through target "a" too would be a second entry for (alpha, a).
    scope = InstallScope.project(project)
    found = FoundDirectory(
        project / ".a" / "other" / "alpha", ".a/other/alpha", ".a/other", name="alpha"
    )
    _copy_alpha(source, project / ".a" / "other")
    from skill_tools.catalog import discover_catalog
    from skill_tools.config import create_source, load_config
    from skill_tools.install.manifest_entries import bundle_file_hashes
    from skill_tools.install.policy import load_bundle_policy

    loaded = load_config(config_path=config, cwd=project)
    source_obj = create_source(loaded)
    record = next(r for r in discover_catalog(source_obj) if r.canonical_id == ALPHA_ID)
    plan = AdoptPlan(found, record, "a", bundle_file_hashes(source_obj, record.bundle))
    with pytest.raises(InstallError, match="already managed for this target"):
        execute_adopt(
            project,
            [plan],
            source_obj.descriptor,
            load_bundle_policy(source_obj),
            state_dir=scope.state_dir,
        )


def test_change_after_the_check_stops_before_writing(env, monkeypatch, capsys) -> None:
    source, project, config = env
    target = _copy_alpha(source, project / ".claude" / "skills")
    import skill_tools.install.unmanaged as unmanaged

    original = unmanaged.execute_adopt

    def edit_then_adopt(*args, **kwargs):
        (target / "references" / "guide.md").write_text("edited\n", encoding="utf-8")
        return original(*args, **kwargs)

    monkeypatch.setattr("skill_tools.cli.skills_adopt.execute_adopt", edit_then_adopt)

    assert _adopt(config, project, "alpha") == 4
    assert "changed since it was checked" in capsys.readouterr().err
    assert not manifest_path(project).exists()


def test_home_as_project_is_refused_and_global_adopts(env, isolated_home, capsys) -> None:
    source, project, config = env
    home = isolated_home["home"]
    _copy_alpha(source, home / ".claude" / "skills")

    assert _adopt(config, home, "alpha") == 2
    assert "--global" in capsys.readouterr().err

    assert _adopt(config, project, "--global", "alpha") == 0
    entries = load_project_manifest(home, state_dir=isolated_home["state"])["entries"]
    assert [e["installPath"] for e in entries] == [".claude/skills/alpha"]
    assert not manifest_path(project).exists()
    assert not (home / ".skill-tools").exists()
    assert find_unmanaged(home, load_config_for(config, project), entries, global_scope=True) == []


def load_config_for(config: Path, cwd: Path):
    from skill_tools.config import load_config

    return load_config(config_path=config, cwd=cwd)


@pytest.mark.parametrize("broken", [False, True])
def test_a_linked_venv_does_not_make_the_copy_modified(env, tmp_path, capsys, broken) -> None:
    source, project, config = env
    target = _copy_alpha(source, project / ".claude" / "skills")
    environment = tmp_path / "real-venv"
    if not broken:
        environment.mkdir()
        (environment / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    try:
        (target / ".venv").symlink_to(environment, target_is_directory=True)
        (target / "node_modules").symlink_to(tmp_path / "gone", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not available")

    assert _adopt(config, project, "alpha") == 0
    assert f"adopt\t{ALPHA_ID}\t" in capsys.readouterr().out
    [entry] = _entries(project)
    assert set(entry["files"]) == {"SKILL.md", "references/guide.md"}
