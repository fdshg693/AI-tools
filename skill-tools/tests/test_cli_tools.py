"""`tools list` / `tools install`."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from skill_tools.cli import main
from skill_tools.repo_tools import parse_repo_tools
from skill_tools.source import display_skill_path


def test_list_tools_includes_every_entry_regardless_of_release(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["tools", "list", "--config", str(config)], cwd=tmp_path) == 0

    captured = capsys.readouterr()
    lines = {line.split("\t")[0]: line.split("\t") for line in captured.out.splitlines()}
    assert set(lines) == {"alpha-tool", "beta-tool", "gamma-tool"}
    assert lines["gamma-tool"][1] == str((source / "tools" / "gamma-tool").resolve())
    assert lines["gamma-tool"][2] == "uv tool install --editable tools/gamma-tool"
    assert lines["alpha-tool"][3] == "Alpha tool summary"
    assert lines["gamma-tool"][3] == "Gamma tool summary"
    assert lines["beta-tool"][3] == ""
    assert "source: local" in captured.err


def test_list_tools_json_payload(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["tools", "list", "--config", str(config), "--json"], cwd=tmp_path) == 0

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    by_name = {entry["name"]: entry for entry in payload}
    assert set(by_name) == {"alpha-tool", "beta-tool", "gamma-tool"}
    assert by_name["alpha-tool"] == {
        "name": "alpha-tool",
        "path": display_skill_path(
            "tools/alpha-tool", {"type": "local", "path": str(source.resolve())}
        ),
        "install": "uv tool install --editable tools/alpha-tool",
        "description": "Alpha tool summary",
    }
    assert by_name["beta-tool"]["description"] == ""
    assert "source: local" in captured.err


def test_list_tools_fails_on_a_broken_description_locator(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    (source / "repo-tools.yaml").write_text(
        "tools:\n"
        "  alpha-tool:\n"
        "    path: tools/alpha-tool\n"
        "    install: run alpha\n"
        "    description: tools/alpha-tool/pyproject.toml#project.missing\n",
        encoding="utf-8",
    )
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["tools", "list", "--config", str(config)], cwd=tmp_path) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "alpha-tool" in captured.err
    assert "project.missing" in captured.err


def test_install_tools_dry_run_prints_all_without_running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    def fail_install(*args, **kwargs):
        raise AssertionError("dry-run must not execute install commands")

    monkeypatch.setattr("skill_tools.cli.tools_cmd.install_repo_tools", fail_install)

    assert main(["tools", "install", "--config", str(config), "--dry-run"], cwd=tmp_path) == 0
    out = capsys.readouterr().out
    assert out.count("would install\t") == 3
    assert "gamma-tool" in out


def test_install_tools_runs_selected_commands_in_source_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    calls: list[tuple[tuple[str, ...], Path]] = []

    def recorder(selected, root):
        calls.append((tuple(tool.key for tool in selected), root))
        return selected

    monkeypatch.setattr("skill_tools.cli.tools_cmd.install_repo_tools", recorder)

    assert main(["tools", "install", "--config", str(config), "beta-tool"], cwd=tmp_path) == 0
    assert calls == [(("beta-tool",), source.resolve())]
    assert "install\tbeta-tool" in capsys.readouterr().out


def test_install_tools_rejects_a_github_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    from skill_tools.cli import tools_cmd

    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    remote = SimpleNamespace(
        descriptor={
            "type": "github",
            "owner": "owner",
            "repository": "repo",
            "ref": "main",
            "commit": "sha",
        }
    )
    catalog = parse_repo_tools(
        yaml.safe_load("tools:\n  aim:\n    path: tools/aim\n    install: run aim\n")
    )
    monkeypatch.setattr(tools_cmd, "create_source", lambda loaded: remote)
    monkeypatch.setattr(tools_cmd, "load_repo_tools", lambda loaded: catalog)

    def fail_install(*args, **kwargs):
        raise AssertionError("a GitHub source must not execute install commands")

    monkeypatch.setattr(tools_cmd, "install_repo_tools", fail_install)

    assert main(["tools", "install", "--config", str(config), "aim"], cwd=tmp_path) == 4
    assert "local source" in capsys.readouterr().err
