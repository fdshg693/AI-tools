"""`hooks list` and a broken hook catalog."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_tools.cli import main


def test_hooks_list_hides_repository_only_hooks_unless_all(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, make_hook_repo, write_config
) -> None:
    source = make_hook_repo(make_repo(tmp_path / "source"))
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["hooks", "list", "--config", str(config)], cwd=tmp_path) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == ["nested_rules\tclaude,kilo\tInject nested rules"]
    assert "source: local" in captured.err

    assert main(["hooks", "list", "--config", str(config), "--all"], cwd=tmp_path) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1] == "repo_only\tclaude\tNeeds this repository (not distributable)"


def test_hooks_list_json_filters_by_agent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, make_hook_repo, write_config
) -> None:
    source = make_hook_repo(make_repo(tmp_path / "source"))
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    argv = ["hooks", "list", "--config", str(config), "--agent", "kilo", "--json"]
    assert main(argv, cwd=tmp_path) == 0

    payload = json.loads(capsys.readouterr().out)
    assert [hook["id"] for hook in payload] == ["nested_rules"]
    assert list(payload[0]["agents"]) == ["kilo"]
    assert payload[0]["agents"]["kilo"]["main"] == "nested_rules.ts"
    assert payload[0]["agents"]["kilo"]["files"][1] == {
        "path": "hooks/generated/kilo/nested_rules.ts",
        "installPath": "nested_rules.ts",
    }

    assert main(["hooks", "list", "--config", str(config), "--agent", "codex"], cwd=tmp_path) == 0
    assert capsys.readouterr().out == "(no hooks)\n"


def test_hooks_list_rejects_an_unknown_agent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, make_hook_repo, write_config
) -> None:
    source = make_hook_repo(make_repo(tmp_path / "source"))
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["hooks", "list", "--config", str(config), "--agent", "cline"], cwd=tmp_path) == 2
    assert "invalid choice" in capsys.readouterr().err


def test_hooks_list_without_repo_hooks_yaml_is_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["hooks", "list", "--config", str(config)], cwd=tmp_path) == 0
    assert capsys.readouterr().out == "(no hooks)\n"


def test_broken_hook_catalog_fails_hooks_list_but_not_skill_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, make_hook_repo, write_config
) -> None:
    source = make_hook_repo(make_repo(tmp_path / "source"))
    (source / "hooks" / "generated" / "catalog.json").write_text("{", encoding="utf-8")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["hooks", "list", "--config", str(config)], cwd=tmp_path) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "catalog.json" in captured.err

    assert main(["skills", "list", "--config", str(config)], cwd=tmp_path) == 0
    assert "\talpha\t" in capsys.readouterr().out
