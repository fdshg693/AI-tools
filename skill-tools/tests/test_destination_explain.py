"""Destination provenance: ``resolve_destination``, ``config explain``, dry-run notes, warnings."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.config import load_config, user_config_path

ALPHA = "plugins/one/skills/alpha/SKILL.md"


def _write_global(text: str) -> Path:
    path = user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_resolution_names_the_deciding_key_and_layer(tmp_path: Path) -> None:
    global_path = _write_global(
        "targets:\n  claude:\n    destination: .claude/skills\n"
        "  agents:\n    destination: .agents/skills\n"
    )
    project = tmp_path / "project"
    project.mkdir()
    (project / "skill-tools.yaml").write_text(
        f"skills:\n  {ALPHA}:\n    destination: legacy\n    destinations:\n      agents: custom\n",
        encoding="utf-8",
    )
    config = load_config(cwd=project)

    omitted = config.resolve_destination(ALPHA)
    assert (omitted.destination, omitted.key, omitted.layer) == (
        "legacy",
        f"skills.{ALPHA}.destination",
        "project",
    )
    claude = config.resolve_destination(ALPHA, "claude")
    assert (claude.destination, claude.key, claude.layer, claude.layer_path) == (
        ".claude/skills",
        "targets.claude.destination",
        "global",
        global_path,
    )
    agents = config.resolve_destination(ALPHA, "agents")
    assert agents.key == f"skills.{ALPHA}.destinations.agents"
    assert config.resolve_destination("other/SKILL.md").key == "default"
    # The thin wrappers return exactly the resolution's destination.
    assert config.destination_for(ALPHA, "agents") == agents.destination == "custom"


def test_global_resolution_lists_ignored_per_skill_keys(tmp_path: Path) -> None:
    path = tmp_path / "cfg.yaml"
    path.write_text(
        "global_destination: .agents/skills\n"
        "targets:\n  anti:\n    destination: .agents/skills\n"
        "    global_destination: .gemini/skills\n"
        f"skills:\n  {ALPHA}:\n    destination: legacy\n",
        encoding="utf-8",
    )
    config = load_config(config_path=path)

    omitted = config.resolve_destination(ALPHA, global_scope=True)
    assert (omitted.destination, omitted.key, omitted.layer) == (
        ".agents/skills",
        "global_destination",
        "config",
    )
    assert omitted.ignored == (f"skills.{ALPHA}.destination",)
    anti = config.resolve_destination(ALPHA, "anti", global_scope=True)
    assert anti.key == "targets.anti.global_destination"
    assert config.global_destination_for("anti") == ".gemini/skills"

    plain = tmp_path / "plain.yaml"
    plain.write_text("index:\n  path: i.json\n", encoding="utf-8")
    assert load_config(config_path=plain).resolve_destination(None, global_scope=True).key == (
        "default"
    )


def test_project_only_and_empty_keys_are_warned(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "skill-tools.yaml").write_text(
        "global_destination: .x\n"
        "targets:\n  a:\n    destination: .a\n    global_destination: .ga\n"
        f"skills:\n  {ALPHA}: {{}}\n",
        encoding="utf-8",
    )
    warnings = load_config(cwd=project).warnings
    assert any("`global_destination` is read only with --global" in w for w in warnings)
    assert any("`targets.a.global_destination`" in w for w in warnings)
    assert any(f"`skills.{ALPHA}` sets neither" in w for w in warnings)

    # The same keys in the global config (or a --config file) do take effect.
    _write_global("global_destination: .x\n")
    assert load_config(cwd=tmp_path / "nowhere").warnings == ()
    explicit = tmp_path / "explicit.yaml"
    explicit.write_text("global_destination: .x\n", encoding="utf-8")
    assert load_config(config_path=explicit).warnings == ()


def test_install_dry_run_notes_the_deciding_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo
) -> None:
    source = make_repo(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    config = tmp_path / "cfg.yaml"
    config.write_text(
        f"source:\n  type: local\n  path: {source.as_posix()}\n"
        "targets:\n  agents:\n    destination: .agents/skills\n",
        encoding="utf-8",
    )
    args = ["skills", "install", "--config", str(config), "--dry-run", "alpha"]

    assert main([*args, "--target", "agents"], cwd=project) == 0
    assert "\tagents\t.agents/skills/alpha\t(from targets.agents.destination)" in (
        capsys.readouterr().out
    )
    assert main(args, cwd=project) == 0
    assert capsys.readouterr().out.rstrip().endswith("\t(from built-in default)")
    # A real install keeps the historical columns.
    assert main(args[:4] + ["alpha"], cwd=project) == 0
    assert "(from " not in capsys.readouterr().out


def test_config_explain_shows_layers_destinations_and_recorded_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo
) -> None:
    source = make_repo(tmp_path / "source")
    global_path = _write_global(
        f"source:\n  type: local\n  path: {source.as_posix()}\n"
        "targets:\n  agents:\n    destination: .agents/skills\n"
    )
    project = tmp_path / "project"
    project.mkdir()
    assert main(["skills", "install", "alpha"], cwd=project) == 0
    project_yaml = project / "skill-tools.yaml"
    project_yaml.write_text(f"skills:\n  {ALPHA}:\n    destination: moved\n", encoding="utf-8")
    capsys.readouterr()

    assert main(["config", "explain", "alpha"], cwd=project) == 0
    out = capsys.readouterr().out
    assert f"global config: {global_path}" in out
    assert f"project config: {project_yaml}" in out
    assert f"skill: {ALPHA} (alpha)" in out
    assert (
        f"  (no --target)\tmoved/alpha\tfrom skills.{ALPHA}.destination in project config "
        f"{project_yaml}"
    ) in out
    assert "  agents\t.agents/skills/alpha\tfrom targets.agents.destination in global config" in (
        out
    )
    # The existing entry stays where it was recorded.
    assert "    managed at .claude/skills/alpha (recorded install path;" in out

    assert main(["config", "explain"], cwd=project) == 0
    out = capsys.readouterr().out
    assert "skill: (any skill without per-skill settings)" in out
    assert "  (no --target)\t.claude/skills\tfrom built-in default (.claude/skills)" in out
    assert f"skill: {ALPHA}\n" in out

    assert main(["config", "explain", "--global", "--target", "agents", "alpha"], cwd=project) == 0
    out = capsys.readouterr().out
    assert "project config: not read (--global)" in out
    assert "  agents\t~/.agents/skills/alpha\tfrom targets.agents.destination" in out
    assert "(no --target)" not in out


def test_config_explain_marks_a_single_config_file_and_ignored_keys(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo
) -> None:
    source = make_repo(tmp_path / "source")
    config = tmp_path / "cfg.yaml"
    config.write_text(
        f"source:\n  type: local\n  path: {source.as_posix()}\n"
        f"skills:\n  {ALPHA}:\n    destination: legacy\n",
        encoding="utf-8",
    )
    args = ["config", "explain", "--config", str(config)]

    assert main([*args, "alpha"], cwd=tmp_path) == 0
    out = capsys.readouterr().out
    assert f"config file: {config.resolve()} (single file;" in out
    assert "global config:" not in out

    assert main([*args, "--global", "alpha"], cwd=tmp_path) == 0
    out = capsys.readouterr().out
    assert f"ignored with --global: skills.{ALPHA}.destination" in out

    assert main([*args, "--target", "missing"], cwd=tmp_path) == 2
