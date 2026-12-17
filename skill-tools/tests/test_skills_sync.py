from __future__ import annotations

import shutil
import json
from pathlib import Path

import pytest

from skill_tools.cli import main

ALPHA = "plugins/one/skills/alpha/SKILL.md"
BETA = "plugins/two/beta/SKILL.md"


@pytest.fixture
def env(tmp_path: Path, make_repo, write_config):
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    return project, config, config.read_text(encoding="utf-8")


def _set_list(config: Path, original: str, body: str) -> None:
    config.write_text(original + body, encoding="utf-8")


def _sync(project: Path, config: Path, *argv: str) -> int:
    return main(["skills", "sync", "--config", str(config), *argv], cwd=project)


def _managed(project: Path) -> set[str]:
    path = project / ".skill-tools" / "manifest.json"
    if not path.exists():
        return set()
    return {entry["canonicalId"] for entry in json.loads(path.read_text("utf-8"))["entries"]}


def test_sync_installs_listed_skills_and_is_idempotent(env, capsys) -> None:
    project, config, original = env
    _set_list(config, original, "install_skills: [alpha, plugins/two/beta/SKILL.md]\n")

    assert _sync(project, config, "--dry-run") == 0
    assert capsys.readouterr().out.count("would install") == 2
    assert _managed(project) == set()

    assert _sync(project, config) == 0
    assert _managed(project) == {ALPHA, BETA}
    assert (project / ".claude" / "skills" / "alpha" / "SKILL.md").is_file()
    capsys.readouterr()

    assert _sync(project, config) == 0
    assert "(no changes)" in capsys.readouterr().out


def test_sync_expands_self(env) -> None:
    project, config, original = env
    _set_list(config, original, f"self_skill: {ALPHA}\ninstall_skills: [self]\n")
    assert _sync(project, config) == 0
    assert _managed(project) == {ALPHA}


def test_sync_removes_managed_skills_no_longer_listed(env, capsys) -> None:
    project, config, original = env
    _set_list(config, original, "install_skills: [alpha, beta]\n")
    assert _sync(project, config) == 0
    capsys.readouterr()

    _set_list(config, original, "install_skills: [alpha]\n")
    assert _sync(project, config, "--dry-run") == 0
    assert f"would remove\t{BETA}" in capsys.readouterr().out
    assert _managed(project) == {ALPHA, BETA}

    assert _sync(project, config) == 0
    assert _managed(project) == {ALPHA}
    assert not (project / ".claude" / "skills" / "beta").exists()


def test_sync_keeps_unmanaged_skills(env) -> None:
    project, config, original = env
    manual = project / ".claude" / "skills" / "manual"
    manual.mkdir(parents=True)
    (manual / "SKILL.md").write_text("hand placed\n", encoding="utf-8")
    _set_list(config, original, "install_skills: [alpha]\n")
    assert _sync(project, config) == 0
    assert (manual / "SKILL.md").is_file()


def test_sync_stops_on_drift_before_changing_anything(env, capsys) -> None:
    project, config, original = env
    _set_list(config, original, "install_skills: [beta]\n")
    assert _sync(project, config) == 0
    (project / ".claude" / "skills" / "beta" / "SKILL.md").write_text("edited\n", "utf-8")

    _set_list(config, original, "install_skills: [alpha]\n")
    assert _sync(project, config) == 4
    assert "drifted" in capsys.readouterr().err
    assert _managed(project) == {BETA}
    assert not (project / ".claude" / "skills" / "alpha").exists()

    assert _sync(project, config, "--force") == 0
    assert _managed(project) == {ALPHA}


def test_sync_refuses_an_existing_unmanaged_destination_without_overwrite(env) -> None:
    project, config, original = env
    existing = project / ".claude" / "skills" / "alpha"
    existing.mkdir(parents=True)
    _set_list(config, original, "install_skills: [alpha]\n")
    assert _sync(project, config) == 4
    assert _managed(project) == set()
    assert _sync(project, config, "--overwrite") == 0
    assert _managed(project) == {ALPHA}


def test_sync_without_install_list_is_a_config_error(env, capsys) -> None:
    project, config, original = env
    assert _sync(project, config) == 2
    assert "install_skills is empty" in capsys.readouterr().err
    _set_list(config, original, "install_skills: []\n")
    assert _sync(project, config) == 2


def test_sync_rejects_an_unknown_skill(env, capsys) -> None:
    project, config, original = env
    _set_list(config, original, "install_skills: [alpha, nope]\n")
    assert _sync(project, config) == 2
    assert _managed(project) == set()


@pytest.mark.parametrize("value", ["alpha", "[1]", "['']"])
def test_install_skills_must_be_a_list_of_selectors(env, value) -> None:
    project, config, original = env
    _set_list(config, original, f"install_skills: {value}\n")
    assert _sync(project, config) == 2


def test_sync_reads_the_project_config(
    tmp_path: Path, make_repo, write_config, monkeypatch
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    write_config(project / "skill-tools.yaml", source, tmp_path / "index.json")
    with (project / "skill-tools.yaml").open("a", encoding="utf-8") as handle:
        handle.write("install_skills: [beta]\n")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("SKILL_TOOLS_CONFIG", raising=False)
    assert main(["skills", "sync"], cwd=project) == 0
    assert _managed(project) == {BETA}


def _edit_source_alpha(project: Path) -> None:
    source = project.parent / "source"
    (source / ALPHA).write_text(
        "---\nname: alpha\ndescription: Description for alpha\n---\n\n# alpha v2\n", "utf-8"
    )


def _installed_alpha(project: Path) -> str:
    return (project / ".claude" / "skills" / "alpha" / "SKILL.md").read_text("utf-8")


def test_sync_update_refreshes_kept_skills_with_removals_and_installs(env, capsys) -> None:
    project, config, original = env
    _set_list(config, original, "install_skills: [alpha, beta]\n")
    assert _sync(project, config) == 0
    _edit_source_alpha(project)
    capsys.readouterr()

    # Default sync keeps managed contents as they are.
    assert _sync(project, config) == 0
    assert "(no changes)" in capsys.readouterr().out
    assert "alpha v2" not in _installed_alpha(project)

    _set_list(config, original, "install_skills: [alpha]\n")
    assert _sync(project, config, "--update", "--dry-run") == 0
    out = capsys.readouterr().out
    assert f"would remove\t{BETA}" in out
    assert f"would update\t{ALPHA}" in out
    assert "alpha v2" not in _installed_alpha(project)

    assert _sync(project, config, "--update") == 0
    assert _managed(project) == {ALPHA}
    assert "alpha v2" in _installed_alpha(project)
    capsys.readouterr()

    assert _sync(project, config, "--update") == 0
    out = capsys.readouterr().out
    assert f"unchanged\t{ALPHA}" in out
    assert "(no changes)" in out


def test_sync_update_from_config_and_no_update_override(env, capsys) -> None:
    project, config, original = env
    _set_list(config, original, "install_skills: [alpha]\n")
    assert _sync(project, config) == 0
    _edit_source_alpha(project)

    _set_list(config, original, "install_skills: [alpha]\nsync:\n  update: true\n")
    assert _sync(project, config, "--no-update") == 0
    assert "alpha v2" not in _installed_alpha(project)
    assert _sync(project, config) == 0
    assert "alpha v2" in _installed_alpha(project)


def test_sync_update_checks_drift_before_removing_anything(env, capsys) -> None:
    project, config, original = env
    _set_list(config, original, "install_skills: [alpha, beta]\n")
    assert _sync(project, config) == 0
    _edit_source_alpha(project)
    (project / ".claude" / "skills" / "alpha" / "SKILL.md").write_text("edited\n", "utf-8")

    _set_list(config, original, "install_skills: [alpha]\n")
    assert _sync(project, config, "--update") == 4
    assert "drifted" in capsys.readouterr().err
    assert _managed(project) == {ALPHA, BETA}
    assert (project / ".claude" / "skills" / "beta").is_dir()

    assert _sync(project, config, "--update", "--force") == 0
    assert _managed(project) == {ALPHA}
    assert "alpha v2" in _installed_alpha(project)


def test_sync_update_cannot_be_combined_with_locked(env, capsys) -> None:
    project, config, original = env
    _set_list(config, original, "install_skills: [alpha]\n")
    assert _sync(project, config, "--locked", "--update") == 2
    assert "--update cannot be used with --locked" in capsys.readouterr().err
    assert _managed(project) == set()


@pytest.mark.parametrize("value", ["true", "{update: yes please}", "{update: true, other: 1}"])
def test_sync_config_must_be_a_mapping_with_a_boolean_update(env, value) -> None:
    project, config, original = env
    _set_list(config, original, f"install_skills: [alpha]\nsync: {value}\n")
    assert _sync(project, config) == 2


def test_sync_forgets_an_unlisted_skill_whose_directory_is_gone(env, capsys) -> None:
    project, config, original = env
    _set_list(config, original, "install_skills: [alpha, beta]\n")
    assert _sync(project, config) == 0
    shutil.rmtree(project / ".claude" / "skills" / "beta")
    capsys.readouterr()

    _set_list(config, original, "install_skills: [alpha]\n")
    assert _sync(project, config, "--dry-run") == 0
    captured = capsys.readouterr()
    assert f"would forget\t{BETA}" in captured.out and "(directory missing)" in captured.out
    assert _sync(project, config) == 0
    assert _managed(project) == {ALPHA}


def test_sync_warns_about_a_listed_skill_whose_directory_is_gone(env, capsys) -> None:
    project, config, original = env
    _set_list(config, original, "install_skills: [alpha]\n")
    assert _sync(project, config) == 0
    shutil.rmtree(project / ".claude" / "skills" / "alpha")
    capsys.readouterr()

    assert _sync(project, config) == 0
    captured = capsys.readouterr()
    assert "(no changes)" in captured.out
    assert "missing" in captured.err and "skills update --force" in captured.err
    assert _managed(project) == {ALPHA}

    assert _sync(project, config, "--update") == 4
    assert _sync(project, config, "--update", "--force") == 0
    assert (project / ".claude" / "skills" / "alpha" / "SKILL.md").is_file()
