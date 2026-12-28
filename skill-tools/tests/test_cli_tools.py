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
        "editable": True,
    }
    assert by_name["beta-tool"]["description"] == ""
    assert "source: local" in captured.err


def test_list_tools_fails_on_a_broken_description_locator(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    (source / "registry" / "repo-tools.yaml").write_text(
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


MIXED_TOOLS = """\
tools:
  alpha-tool:
    path: tools/alpha-tool
    install: 'uv tool install --editable "tools/alpha-tool[extra]"'
  beta-tool:
    path: tools/beta-tool
    install: "cd tools/beta-tool && pnpm add -g ."
"""


@pytest.mark.parametrize(
    ("install", "editable"),
    [
        ("uv tool install --editable tools/aim", True),
        ('uv tool install --editable "workflow/agentflow[claude]"', True),
        ("cd tools/aim2 && pnpm add -g .", False),
        ("cd tools/openrouter && pnpm install && pnpm build && pnpm add -g .", False),
        ("uv tool install tools/aim", False),
    ],
)
def test_editable_is_read_from_the_install_command(install: str, editable: bool) -> None:
    (tool,) = parse_repo_tools({"tools": {"t": {"path": "tools/t", "install": install}}})
    assert tool.editable is editable


def test_list_tools_json_marks_non_editable_tools(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    (source / "registry" / "repo-tools.yaml").write_text(MIXED_TOOLS, encoding="utf-8")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["tools", "list", "--config", str(config), "--json"], cwd=tmp_path) == 0

    by_name = {entry["name"]: entry for entry in json.loads(capsys.readouterr().out)}
    assert by_name["alpha-tool"]["editable"] is True
    assert by_name["beta-tool"]["editable"] is False


def test_reinstall_requires_a_tool_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    assert main(["tools", "reinstall", "--config", str(config)], cwd=tmp_path) == 2
    assert "tools" in capsys.readouterr().err


def test_reinstall_skips_editable_tools_and_runs_the_rest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    source = make_repo(tmp_path / "source")
    (source / "registry" / "repo-tools.yaml").write_text(MIXED_TOOLS, encoding="utf-8")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    calls: list[tuple[tuple[str, ...], Path]] = []

    def recorder(selected, root):
        calls.append((tuple(tool.key for tool in selected), root))
        return selected

    monkeypatch.setattr("skill_tools.cli.tools_cmd.install_repo_tools", recorder)

    argv = ["tools", "reinstall", "--config", str(config), "alpha-tool", "beta-tool"]
    assert main(argv, cwd=tmp_path) == 0

    out = capsys.readouterr().out
    assert calls == [(("beta-tool",), source.resolve())]
    assert "skip\talpha-tool\teditable" in out
    assert "reinstall\tbeta-tool\tcd tools/beta-tool && pnpm add -g ." in out


def test_reinstall_of_only_editable_tools_runs_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    def fail_install(*args, **kwargs):
        raise AssertionError("an editable tool must not be reinstalled without --force")

    monkeypatch.setattr("skill_tools.cli.tools_cmd.install_repo_tools", fail_install)

    assert main(["tools", "reinstall", "--config", str(config), "gamma-tool"], cwd=tmp_path) == 0
    assert "skip\tgamma-tool" in capsys.readouterr().out


def test_reinstall_force_runs_editable_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    calls: list[tuple[str, ...]] = []

    def recorder(selected, root):
        calls.append(tuple(tool.key for tool in selected))
        return selected

    monkeypatch.setattr("skill_tools.cli.tools_cmd.install_repo_tools", recorder)

    argv = ["tools", "reinstall", "--config", str(config), "gamma-tool", "--force"]
    assert main(argv, cwd=tmp_path) == 0
    assert calls == [("gamma-tool",)]
    assert "reinstall\tgamma-tool" in capsys.readouterr().out


def test_reinstall_dry_run_runs_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    source = make_repo(tmp_path / "source")
    (source / "registry" / "repo-tools.yaml").write_text(MIXED_TOOLS, encoding="utf-8")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")

    def fail_install(*args, **kwargs):
        raise AssertionError("dry-run must not execute install commands")

    monkeypatch.setattr("skill_tools.cli.tools_cmd.install_repo_tools", fail_install)

    argv = ["tools", "reinstall", "--config", str(config), "beta-tool", "--dry-run"]
    assert main(argv, cwd=tmp_path) == 0
    assert "would reinstall\tbeta-tool" in capsys.readouterr().out


def test_reinstall_prints_the_git_status_of_the_tool_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
) -> None:
    import subprocess

    source = make_repo(tmp_path / "source")
    (source / "registry" / "repo-tools.yaml").write_text(MIXED_TOOLS, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    (source / "tools" / "beta-tool" / "edited.txt").write_text("x", encoding="utf-8")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    monkeypatch.setattr(
        "skill_tools.cli.tools_cmd.install_repo_tools", lambda selected, root: selected
    )

    assert main(["tools", "reinstall", "--config", str(config), "beta-tool"], cwd=tmp_path) == 0

    err = capsys.readouterr().err
    assert f"beta-tool: git repository {source.resolve()}" in err
    assert "?? tools/beta-tool/" in err
