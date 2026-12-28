"""Top-level CLI: help groups, --version, removed command names, CWD independence."""

from __future__ import annotations

import json
from importlib.metadata import PackageNotFoundError
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.source import display_skill_path


def test_commands_are_cwd_independent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, embedder
) -> None:
    source = make_repo(tmp_path / "source")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    index_path = tmp_path / "cache" / "skill-index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index_path)
    assert main(["skills", "list", "--config", str(config)], cwd=elsewhere) == 0
    assert "alpha" in capsys.readouterr().out
    assert main(["index", "build", "--config", str(config)], cwd=elsewhere, embedder=embedder) == 0
    captured = capsys.readouterr()
    assert str(index_path.resolve()) in captured.out
    assert (
        main(
            ["index", "search", "--config", str(config), "--query", "alpha", "--json"],
            cwd=elsewhere,
            embedder=embedder,
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["path"] == display_skill_path(
        "plugins/one/skills/alpha/SKILL.md", {"type": "local", "path": str(source.resolve())}
    )
    assert payload[0]["status"] == {"key": "unset"}
    assert main(["config", "show", "--config", str(config)], cwd=elsewhere) == 0
    shown = capsys.readouterr().out
    assert "OPENROUTER" not in shown
    assert "source.type: local" in shown
    assert str(source.resolve()) in shown


def test_version_alone(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.startswith("skill-tools ")


def test_version_without_a_shipped_pyproject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # An install from GitHub has no pyproject.toml next to the package.
    monkeypatch.setattr("skill_tools.feedback.versions.project_root", lambda: tmp_path)
    monkeypatch.setattr("skill_tools.feedback.versions.metadata.version", lambda _name: "9.8.7")
    assert main(["--version"]) == 0
    assert capsys.readouterr().out == "skill-tools 9.8.7\n"

    def not_installed(name: str) -> str:
        raise PackageNotFoundError(name)

    monkeypatch.setattr("skill_tools.feedback.versions.metadata.version", not_installed)
    assert main(["--version"]) == 0
    assert capsys.readouterr().out == "skill-tools (unknown version)\n"


def test_help_lists_subcommands_under_groups(capsys: pytest.CaptureFixture[str]) -> None:
    from skill_tools.cli import COMMAND_GROUPS, build_parser

    assert main(["--help"]) == 0
    lines = capsys.readouterr().out.splitlines()
    stripped = [line.strip() for line in lines]
    titles = [f"{title}:" for title, _ in COMMAND_GROUPS]
    positions = [stripped.index(title) for title in titles]
    assert positions == sorted(positions)
    for (title, names), start, end in zip(
        COMMAND_GROUPS, positions, positions[1:] + [len(lines)], strict=True
    ):
        section = [line.split()[0] for line in stripped[start + 1 : end] if line]
        for name in names:
            assert name in section, (title, name)

    commands = next(action for action in build_parser()._actions if action.dest == "command")
    grouped = {name for _, names in COMMAND_GROUPS for name in names}
    assert set(commands.choices) == grouped


@pytest.mark.parametrize(
    "old",
    [
        "list-skills",
        "install-skills",
        "installed-skills",
        "update-skills",
        "sync-skills",
        "remove-skills",
        "adopt",
        "list-tools",
        "install-tools",
        "build-index",
        "search",
        "report",
        "workflow",
        "workflows",
        "fb",
    ],
)
def test_old_command_names_are_rejected(
    old: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([old], cwd=tmp_path) == 2
    assert "invalid choice" in capsys.readouterr().err
