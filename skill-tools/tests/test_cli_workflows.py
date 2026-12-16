"""`workflows list` / `workflows show`."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_tools.cli import main


def test_workflow_list_and_show_only_describe_configured_local_workflows(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, monkeypatch
) -> None:
    source = make_repo(tmp_path / "source")
    (source / "repo-workflows.yaml").write_text(
        "version: 1\n"
        "workflows:\n"
        "  - id: fixture-flow\n"
        "    title: Fixture flow\n"
        "    purpose: Find relevant fixture skills\n"
        "    requires_env: [EXTRA_KEY]\n"
        "    steps:\n"
        "      - id: search\n"
        "        skill: plugins/one/skills/alpha/SKILL.md\n"
        "        handoff: Read the matching result\n",
        encoding="utf-8",
    )
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "skill-tools.yaml", source, tmp_path / "index.json")
    monkeypatch.setattr("skill_tools.workflows.load_repo_tools", lambda source: ())

    assert main(["workflows", "list", "--config", str(config)], cwd=project) == 0
    listed = capsys.readouterr().out
    assert "fixture-flow" in listed
    assert "Find relevant fixture skills" in listed
    assert main(["workflows", "show", "fixture-flow", "--config", str(config)], cwd=project) == 0

    shown = capsys.readouterr().out
    assert "plugins/one/skills/alpha/SKILL.md" in shown
    assert "EXTRA_KEY" in shown
    assert "handoff: Read the matching result" in shown


def test_workflow_commands_reject_github_sources_before_network_access(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "skill-tools.yaml"
    config.write_text(
        "source:\n  type: github\n  owner: example\n  repository: skills\n  ref: main\n",
        encoding="utf-8",
    )

    assert main(["workflows", "list", "--config", str(config)], cwd=tmp_path) == 2

    assert "local source" in capsys.readouterr().err
