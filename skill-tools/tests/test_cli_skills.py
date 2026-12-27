"""`skills list|install|installed|update|remove` through the CLI."""

from __future__ import annotations

import contextlib
import shutil
import json
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.source import display_skill_path


def test_cli_lists_and_installs_a_local_skill(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(
        tmp_path / "skill-tools.yaml", source, tmp_path / "cache" / "skill-index.json"
    )
    assert main(["skills", "list", "--config", str(config)], cwd=tmp_path) == 0
    captured = capsys.readouterr()
    listed = display_skill_path(
        "plugins/one/skills/alpha/SKILL.md", {"type": "local", "path": str(source.resolve())}
    )
    assert f"{listed}\talpha\t2" in captured.out
    assert "source: local" in captured.err

    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    assert (project / ".claude" / "skills" / "alpha" / "references" / "guide.md").is_file()
    manifest = json.loads((project / ".skill-tools" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["entries"][0]["canonicalId"] == "plugins/one/skills/alpha/SKILL.md"


def test_installed_reads_only_the_project_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, monkeypatch
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "skill-tools.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    capsys.readouterr()
    for module in ("skills_common", "skills_adopt"):
        monkeypatch.setattr(
            f"skill_tools.cli.{module}.create_source", lambda config: pytest.fail("source used")
        )

    assert main(["skills", "installed", "--json"], cwd=project) == 0

    entries = json.loads(capsys.readouterr().out)
    assert entries[0]["canonicalId"] == "plugins/one/skills/alpha/SKILL.md"
    assert entries[0]["installPath"] == ".claude/skills/alpha"


def test_remove_ignores_unmanaged_files_and_refuses_managed_drift(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    unmanaged = project / ".claude" / "skills" / "unmanaged"
    unmanaged.mkdir(parents=True)
    (unmanaged / "SKILL.md").write_text("keep\n", encoding="utf-8")
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    capsys.readouterr()
    alpha = project / ".claude" / "skills" / "alpha"
    (alpha / "user.txt").write_text("keep?\n", encoding="utf-8")
    (alpha / ".venv" / "bin").mkdir(parents=True)

    assert main(["skills", "remove", "--dry-run", "alpha"], cwd=project) == 0
    out = capsys.readouterr().out
    assert "would remove" in out
    assert "unmanaged files will be deleted: .venv, user.txt" in out

    (alpha / "SKILL.md").write_text("edited\n", encoding="utf-8")
    assert main(["skills", "remove", "alpha"], cwd=project) == 4
    assert "(modified: SKILL.md)" in capsys.readouterr().err
    assert main(["skills", "remove", "alpha", "--force"], cwd=project) == 0

    capsys.readouterr()
    assert not (project / ".claude" / "skills" / "alpha").exists()
    assert (unmanaged / "SKILL.md").read_text(encoding="utf-8") == "keep\n"


def test_update_replaces_a_clean_managed_bundle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    capsys.readouterr()
    (source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: Updated\n---\n", encoding="utf-8"
    )

    assert main(["skills", "update", "--config", str(config), "alpha"], cwd=project) == 0

    assert "Updated" in (project / ".claude" / "skills" / "alpha" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "update" in capsys.readouterr().out


def test_update_refuses_explicit_source_switch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    other_source = make_repo(tmp_path / "other-source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    other_config = write_config(tmp_path / "other.yaml", other_source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    capsys.readouterr()
    before = (project / ".claude" / "skills" / "alpha" / "SKILL.md").read_bytes()

    assert main(["skills", "update", "--config", str(other_config), "alpha"], cwd=project) == 4

    assert (project / ".claude" / "skills" / "alpha" / "SKILL.md").read_bytes() == before
    assert "source" in capsys.readouterr().err


def test_update_without_force_replaces_directory_with_unmanaged_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    capsys.readouterr()
    extra = project / ".claude" / "skills" / "alpha" / "user.txt"
    extra.write_text("local content\n", encoding="utf-8")
    # Make the bundle differ from the manifest so update does not report "unchanged".
    (source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: updated\n---\n", encoding="utf-8"
    )
    venv_bin = extra.parent / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    with contextlib.suppress(OSError):
        (venv_bin / "python").symlink_to(tmp_path / "python-outside")

    assert main(["skills", "update", "--config", str(config), "alpha"], cwd=project) == 0

    assert not extra.exists()
    assert not (extra.parent / ".venv").exists()
    assert "unmanaged files will be deleted with the old directory" in capsys.readouterr().out


def test_update_refuses_missing_managed_file_unless_forced(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    capsys.readouterr()
    managed = project / ".claude" / "skills" / "alpha" / "SKILL.md"
    managed.unlink()

    assert main(["skills", "update", "--config", str(config), "alpha"], cwd=project) == 4
    assert "missing" in capsys.readouterr().err
    assert main(["skills", "update", "--config", str(config), "--force", "alpha"], cwd=project) == 0
    assert managed.is_file()
    assert "force" in capsys.readouterr().out


def test_install_accepts_displayed_local_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    displayed = display_skill_path(
        "plugins/one/skills/alpha/SKILL.md", {"type": "local", "path": str(source.resolve())}
    )
    assert (
        main(["skills", "install", "--config", str(config), "--dry-run", displayed], cwd=project)
        == 0
    )
    captured = capsys.readouterr()
    assert displayed in captured.out
    assert str((project / ".claude" / "skills" / "alpha").resolve()) in captured.out


def test_install_dry_run_does_not_copy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert (
        main(["skills", "install", "--config", str(config), "--dry-run", "alpha"], cwd=project) == 0
    )
    assert "would install" in capsys.readouterr().out
    assert not (project / ".claude" / "skills" / "alpha").exists()


def test_install_dry_run_shows_each_selected_target(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = tmp_path / "cfg.yaml"
    config.write_text(
        f"source:\n  type: local\n  path: {source.as_posix()}\n"
        "targets:\n  claude:\n    destination: .claude/skills\n"
        "  agents:\n    destination: .agents/skills\n",
        encoding="utf-8",
    )

    assert (
        main(
            [
                "skills",
                "install",
                "--config",
                str(config),
                "--target",
                "claude,agents",
                "--dry-run",
                "alpha",
            ],
            cwd=project,
        )
        == 0
    )

    output = capsys.readouterr().out
    assert "claude\t.claude/skills/alpha" in output
    assert "agents\t.agents/skills/alpha" in output
    assert not (project / ".claude").exists()


@pytest.mark.parametrize("target_arg", ["missing", "claude,claude", ",claude", "claude,"])
def test_install_rejects_invalid_target_selection(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, target_arg: str
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = tmp_path / "cfg.yaml"
    config.write_text(
        f"source:\n  type: local\n  path: {source.as_posix()}\n"
        "targets:\n  claude:\n    destination: .claude/skills\n",
        encoding="utf-8",
    )

    assert (
        main(
            ["skills", "install", "--config", str(config), "--target", target_arg, "alpha"],
            cwd=project,
        )
        == 2
    )
    assert "target" in capsys.readouterr().err.lower()


def test_install_skills_self_expands_to_the_configured_skill(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "skill-tools.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as handle:
        handle.write("self_skill: plugins/one/skills/alpha/SKILL.md\n")

    assert (
        main(["skills", "install", "--config", str(config), "--dry-run", "self"], cwd=project) == 0
    )
    assert "would install" in capsys.readouterr().out
    assert not (project / ".claude" / "skills" / "alpha").exists()

    assert main(["skills", "install", "--config", str(config), "self"], cwd=project) == 0
    assert (project / ".claude" / "skills" / "alpha" / "SKILL.md").is_file()
    manifest = json.loads((project / ".skill-tools" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["entries"][0]["canonicalId"] == "plugins/one/skills/alpha/SKILL.md"


def test_install_skills_self_is_reserved_over_a_skill_named_self(
    tmp_path: Path, make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    shadow = source / "plugins" / "one" / "skills" / "self"
    shadow.mkdir()
    (shadow / "SKILL.md").write_bytes(
        b"---\nname: self\ndescription: Shadow skill\n---\n\n# self\n"
    )
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "skill-tools.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as handle:
        handle.write("self_skill: plugins/one/skills/alpha/SKILL.md\n")

    assert main(["skills", "install", "--config", str(config), "self"], cwd=project) == 0
    assert (project / ".claude" / "skills" / "alpha").is_dir()
    assert not (project / ".claude" / "skills" / "self").exists()


def test_install_skills_self_with_another_selector_installs_both(
    tmp_path: Path, make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "skill-tools.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as handle:
        handle.write("self_skill: plugins/one/skills/alpha/SKILL.md\n")

    assert main(["skills", "install", "--config", str(config), "self", "beta"], cwd=project) == 0
    assert (project / ".claude" / "skills" / "alpha").is_dir()
    assert (project / ".claude" / "skills" / "beta").is_dir()


def test_install_skills_self_reports_a_missing_catalog_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "skill-tools.yaml", source, tmp_path / "index.json")

    assert main(["skills", "install", "--config", str(config), "self"], cwd=project) == 2
    assert "skill not found" in capsys.readouterr().err


def test_install_skills_requires_a_selector(tmp_path: Path) -> None:
    assert main(["skills", "install"], cwd=tmp_path) == 2


@pytest.mark.parametrize("value", ["", "../escape/SKILL.md", "/abs/SKILL.md", 3])
def test_self_skill_must_be_a_safe_repository_relative_path(
    tmp_path: Path, make_repo, write_config, value, capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "skill-tools.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as handle:
        handle.write(f"self_skill: {json.dumps(value)}\n")

    assert main(["config", "show", "--config", str(config)], cwd=tmp_path) == 2
    assert "self_skill" in capsys.readouterr().err


def test_update_reports_unchanged_copies_and_force_restores_drift(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha", "beta"], cwd=project) == 0
    capsys.readouterr()

    assert main(["skills", "update", "--config", str(config), "--dry-run"], cwd=project) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == [
        "unchanged\tplugins/one/skills/alpha/SKILL.md\t.claude/skills/alpha",
        "unchanged\tplugins/two/beta/SKILL.md\t.claude/skills/beta",
    ]

    (source / "plugins" / "two" / "beta" / "SKILL.md").write_text(
        "---\nname: beta\ndescription: changed\n---\n", encoding="utf-8"
    )
    assert main(["skills", "update", "--config", str(config)], cwd=project) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == [
        "unchanged\tplugins/one/skills/alpha/SKILL.md\t.claude/skills/alpha",
        "update\tplugins/two/beta/SKILL.md\t.claude/skills/beta",
        "  changed: SKILL.md",
    ]
    installed = project / ".claude" / "skills" / "beta" / "SKILL.md"
    assert "changed" in installed.read_text(encoding="utf-8")

    # A drifted copy with an unchanged source is still restored under --force.
    installed.write_text("edited\n", encoding="utf-8")
    assert main(["skills", "update", "--config", str(config), "beta"], cwd=project) == 4
    assert "(modified: SKILL.md)" in capsys.readouterr().err
    assert main(["skills", "update", "--config", str(config), "beta", "--force"], cwd=project) == 0
    assert capsys.readouterr().out.startswith("update\t")
    assert "changed" in installed.read_text(encoding="utf-8")


def test_install_explains_an_unregistered_skill_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    unregistered = "meta-plugins/skills/private/SKILL.md"
    absolute = str(source / "meta-plugins" / "skills" / "private" / "SKILL.md")

    for selector in (unregistered, absolute):
        assert main(["skills", "install", "--config", str(config), selector], cwd=project) == 2
        assert (
            f"({unregistered} exists in the source but is not registered in ai-tools.yaml"
            in capsys.readouterr().err
        )
    # A bare name is not looked up outside the registered roots.
    assert main(["skills", "install", "--config", str(config), "private"], cwd=project) == 2
    err = capsys.readouterr().err
    assert "skill not found: private" in err
    assert "not registered" not in err
    assert main(["skills", "install", "--config", str(config), "nope/SKILL.md"], cwd=project) == 2
    assert "not registered" not in capsys.readouterr().err


def test_installed_skills_shows_a_project_relative_source_as_absolute(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    source = make_repo(project / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    capsys.readouterr()

    assert main(["skills", "installed", "--json"], cwd=project) == 0
    assert json.loads(capsys.readouterr().out)[0]["source"]["path"] == "source"
    assert main(["skills", "installed"], cwd=project) == 0
    row = capsys.readouterr().out.splitlines()[1].split("\t")
    assert row[1] == "(default)"
    assert row[3] == f"local {source.resolve()}"


def test_remove_forgets_a_managed_skill_whose_directory_is_gone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha", "beta"], cwd=project) == 0
    capsys.readouterr()
    skills = project / ".claude" / "skills"
    (skills / "alpha").rename(skills / "renamed")  # e.g. `git mv` before modifying it

    assert main(["skills", "remove", "--dry-run", "alpha", "beta"], cwd=project) == 0
    captured = capsys.readouterr()
    assert "would forget\tplugins/one/skills/alpha/SKILL.md\t" in captured.out
    assert "(directory missing)" in captured.out
    assert "would remove\tplugins/two/beta/SKILL.md" in captured.out
    assert "missing" in captured.err

    # Without --force: there is nothing to delete, and beta is removed in the same run.
    assert main(["skills", "remove", "alpha", "beta"], cwd=project) == 0
    manifest = json.loads((project / ".skill-tools" / "manifest.json").read_text("utf-8"))
    assert manifest["entries"] == []
    assert not (skills / "beta").exists()
    assert (skills / "renamed" / "SKILL.md").is_file()


def test_remove_keep_files_stops_managing_without_deleting(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha", "beta"], cwd=project) == 0
    capsys.readouterr()
    alpha = project / ".claude" / "skills" / "alpha"
    (alpha / "SKILL.md").write_text("modified already\n", encoding="utf-8")

    assert main(["skills", "remove", "--keep-files"], cwd=project) == 2
    assert main(["skills", "remove", "--keep-files", "--force", "alpha"], cwd=project) == 2
    capsys.readouterr()

    assert main(["skills", "remove", "--keep-files", "--dry-run", "alpha"], cwd=project) == 0
    assert "would forget\tplugins/one/skills/alpha/SKILL.md" in capsys.readouterr().out
    assert main(["skills", "remove", "--keep-files", "alpha"], cwd=project) == 0
    assert "(files kept)" in capsys.readouterr().out
    assert (alpha / "SKILL.md").read_text(encoding="utf-8") == "modified already\n"
    manifest = json.loads((project / ".skill-tools" / "manifest.json").read_text("utf-8"))
    assert [entry["bundleName"] for entry in manifest["entries"]] == ["beta"]
    assert (project / ".claude" / "skills" / "beta" / "SKILL.md").is_file()


def test_update_refuses_a_missing_directory_and_reinstalls_it_with_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    capsys.readouterr()
    alpha = project / ".claude" / "skills" / "alpha"
    shutil.rmtree(alpha)

    assert main(["skills", "update", "--config", str(config), "alpha"], cwd=project) == 4
    err = capsys.readouterr().err
    assert "missing" in err
    assert "skills update --force" in err and "skills", "remove" in err

    assert main(["skills", "update", "--config", str(config), "--force", "alpha"], cwd=project) == 0
    assert "missing directory will be reinstalled" in capsys.readouterr().out
    assert (alpha / "references" / "guide.md").is_file()
    assert main(["skills", "update", "--config", str(config), "alpha"], cwd=project) == 0
    assert "unchanged" in capsys.readouterr().out
