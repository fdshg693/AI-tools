"""`hooks install` into a project: placement, registration files, and what blocks it."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.hooks.registrars import _python_command


@pytest.fixture
def env(tmp_path: Path, make_repo, make_hook_repo, multi_agent_hook_catalog, write_config):
    source = make_hook_repo(make_repo(tmp_path / "source"), multi_agent_hook_catalog)
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    return source, project, config


def _run(project: Path, config: Path, *argv: str) -> int:
    return main(["hooks", *argv[:1], "--config", str(config), *argv[1:]], cwd=project)


def _manifest(project: Path) -> dict:
    return json.loads((project / ".skill-tools" / "manifest.json").read_text(encoding="utf-8"))


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


ALL_AGENTS = "claude,codex,cursor,antigravity,kilo"


def test_install_places_registers_and_remove_restores_user_files(env, capsys) -> None:
    _, project, config = env
    settings = project / ".claude" / "settings.json"
    settings.parent.mkdir()
    user_settings = {
        "permissions": {"allow": ["Bash(ls)"]},
        "hooks": {
            "PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": "me"}]}]
        },
    }
    settings.write_text(json.dumps(user_settings), encoding="utf-8")

    assert _run(project, config, "install", "--agent", ALL_AGENTS, "nested_rules") == 0
    out = capsys.readouterr().out
    assert "install\tnested_rules\tkilo\t.kilo/plugin/nested_rules.ts" in out
    assert "register\tnested_rules\tcursor\t.cursor/hooks.json postToolUse [Read]" in out

    for path in (
        ".claude/hooks/nested_rules.py",
        ".codex/hooks/nested_rules.py",
        ".cursor/hooks/nested_rules.py",
        ".agents/hooks/nested_rules.py",
        ".kilo/plugin/nested_rules.py",
        ".kilo/plugin/nested_rules.ts",
    ):
        assert (project / path).is_file(), path
    claude = _json(settings)
    assert claude["permissions"] == user_settings["permissions"]
    assert claude["hooks"]["PreToolUse"][0]["hooks"][0] == {"type": "command", "command": "me"}
    assert claude["hooks"]["PreToolUse"][0]["hooks"][1]["args"] == [
        "${CLAUDE_PROJECT_DIR}/.claude/hooks/nested_rules.py"
    ]
    assert claude["hooks"]["CwdChanged"] == [
        {
            "hooks": [
                {
                    "type": "command",
                    "command": _python_command(),
                    "args": ["${CLAUDE_PROJECT_DIR}/.claude/hooks/nested_rules.py"],
                }
            ]
        }
    ]
    assert _json(project / ".codex" / "hooks.json")["hooks"]["PreToolUse"][0]["matcher"] == "^Bash$"
    assert _json(project / ".cursor" / "hooks.json")["version"] == 1
    assert "nested-rules" in _json(project / ".agents" / "hooks.json")

    manifest = _manifest(project)
    assert manifest["schemaVersion"] == 4
    assert {(e["hookId"], e["agent"]) for e in manifest["hooks"]} == {
        ("nested_rules", agent) for agent in ALL_AGENTS.split(",")
    }

    assert main(["hooks", "installed"], cwd=project) == 0
    assert "nested_rules\tkilo\t.kilo/plugin\t(placement only)" in capsys.readouterr().out

    assert main(["hooks", "remove"], cwd=project) == 0
    assert _json(settings) == user_settings
    for path in (".codex/hooks.json", ".cursor/hooks.json", ".agents/hooks.json"):
        assert not (project / path).exists(), path
    assert not (project / ".claude/hooks/nested_rules.py").exists()
    assert _manifest(project)["hooks"] == []


def test_dry_run_changes_nothing(env, capsys) -> None:
    _, project, config = env

    assert _run(project, config, "install", "--agent", "claude", "--dry-run", "nested_rules") == 0

    assert "would install\tnested_rules\tclaude" in capsys.readouterr().out
    assert list(project.iterdir()) == []


def test_agent_is_required_unless_configured(env, capsys) -> None:
    _, project, config = env

    assert _run(project, config, "install", "nested_rules") == 2
    assert "--agent is required" in capsys.readouterr().err

    config.write_text(
        config.read_text(encoding="utf-8") + "hooks:\n  default_agents: [kilo]\n",
        encoding="utf-8",
    )
    assert _run(project, config, "install", "nested_rules") == 0
    assert (project / ".kilo/plugin/nested_rules.ts").is_file()


def test_unsupported_agent_is_skipped_or_rejected(env, capsys) -> None:
    source, project, config = env

    assert _run(project, config, "install", "--agent", "codex", "nested_rules") == 0
    assert _run(project, config, "install", "--agent", "claude,codex", "repo_only") == 2
    capsys.readouterr()
    catalog = _json(source / "hooks/generated/catalog.json")
    del catalog["hooks"][0]["agents"]["cursor"]
    (source / "hooks/generated/catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    assert _run(project, config, "install", "--agent", "cursor", "nested_rules") == 2
    assert "does not support cursor" in capsys.readouterr().err


def test_existing_unmanaged_file_needs_overwrite_and_reinstall_needs_update(env, capsys) -> None:
    _, project, config = env
    existing = project / ".claude" / "hooks" / "nested_rules.py"
    existing.parent.mkdir(parents=True)
    existing.write_text("mine\n", encoding="utf-8")

    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 4
    assert "--overwrite" in capsys.readouterr().err
    assert existing.read_text(encoding="utf-8") == "mine\n"

    assert _run(project, config, "install", "--agent", "claude", "--overwrite", "nested_rules") == 0
    assert existing.read_text(encoding="utf-8") == "# fixture\n"
    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 4
    assert "hooks update" in capsys.readouterr().err


def test_duplicate_unmanaged_registration_warns(env, capsys) -> None:
    _, project, config = env
    settings = project / ".claude" / "settings.json"
    settings.parent.mkdir()
    old = {"type": "command", "command": "python .claude/hooks/nested_rules.py"}
    settings.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [old]}]}}), encoding="utf-8")

    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0

    assert "may run twice" in capsys.readouterr().err
    assert _json(settings)["hooks"]["Stop"] == [{"hooks": [old]}]


def test_jsonc_registration_file_is_left_untouched(env, capsys) -> None:
    _, project, config = env
    settings = project / ".codex" / "hooks.json"
    settings.parent.mkdir()
    settings.write_text('{\n  // mine\n  "hooks": {}\n}\n', encoding="utf-8")

    assert _run(project, config, "install", "--agent", "codex", "nested_rules") == 4

    assert "JSONC" in capsys.readouterr().err
    assert not (project / ".codex" / "hooks").exists()
    assert not (project / ".skill-tools" / "manifest.json").exists()


def test_private_hook_only_installs_into_its_own_repository(
    env, write_config, monkeypatch, capsys
) -> None:
    source, project, config = env
    monkeypatch.setattr("skill_tools.hooks.install.shutil.which", lambda _name: None)

    assert _run(project, config, "install", "--agent", "claude", "repo_only") == 2
    assert "not distributable" in capsys.readouterr().err

    self_config = write_config(source / "self.yaml", source, source / "index.json")
    assert (
        main(
            ["hooks", "install", "--config", str(self_config), "--agent", "claude", "repo_only"],
            cwd=source,
        )
        == 0
    )
    captured = capsys.readouterr()
    assert "skill-tools tools install aim" in captured.err
    entry = _json(source / ".claude" / "settings.json")["hooks"]["Stop"][0]["hooks"][0]
    assert entry == {
        "type": "command",
        "command": "uv",
        "args": ["run", "--script", "${CLAUDE_PROJECT_DIR}/.claude/hooks/repo_only.py"],
        "timeout": 10,
    }


def test_seed_files_are_placed_once_and_kept_on_remove(env, write_config, capsys) -> None:
    source, _, _ = env
    self_config = write_config(source / "self.yaml", source, source / "index.json")
    seed = source / ".claude" / "hooks" / "config" / "repo_only.yaml"
    argv = ["--config", str(self_config)]

    assert main(["hooks", "install", *argv, "--agent", "claude", "repo_only"], cwd=source) == 0
    assert seed.read_text(encoding="utf-8") == "# fixture\n"
    seed.write_text("custom: true\n", encoding="utf-8")

    assert main(["hooks", "update", *argv], cwd=source) == 0
    assert "unchanged\trepo_only\tclaude" in capsys.readouterr().out
    assert main(["hooks", "remove", "repo_only"], cwd=source) == 0
    assert seed.read_text(encoding="utf-8") == "custom: true\n"
    assert not (source / ".claude" / "hooks" / "repo_only.py").exists()


def test_remove_needs_force_for_a_missing_or_modified_hook_file(env, capsys) -> None:
    _, project, config = env
    hook_file = project / ".claude" / "hooks" / "nested_rules.py"
    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0

    hook_file.write_text("edited\n", encoding="utf-8")
    capsys.readouterr()
    assert main(["hooks", "remove"], cwd=project) == 4
    assert (
        "managed hook file was modified: .claude/hooks/nested_rules.py "
        "(use --force to replace or delete it)"
    ) in capsys.readouterr().err
    assert hook_file.read_text(encoding="utf-8") == "edited\n"

    hook_file.unlink()
    assert main(["hooks", "remove"], cwd=project) == 4
    assert (
        "managed hook file is missing: .claude/hooks/nested_rules.py (use --force to continue)"
    ) in capsys.readouterr().err
    assert len(_manifest(project)["hooks"]) == 1

    assert main(["hooks", "remove", "--force"], cwd=project) == 0
    captured = capsys.readouterr()
    assert "managed hook file already missing: .claude/hooks/nested_rules.py" in captured.err
    assert "remove\tnested_rules\tclaude\t.claude/hooks/nested_rules.py" not in captured.out
    assert "unregister\tnested_rules\tclaude\t.claude/settings.json CwdChanged" in captured.out
    assert _manifest(project)["hooks"] == []


def test_remove_needs_force_for_an_edited_registration(env, capsys) -> None:
    _, project, config = env
    settings = project / ".claude" / "settings.json"
    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0
    settings.write_text('{"hooks": {}}', encoding="utf-8")
    capsys.readouterr()

    assert main(["hooks", "remove"], cwd=project) == 4
    assert (
        "managed registration changed or is missing in .claude/settings.json PreToolUse [Read] "
        "(use --force to skip it)"
    ) in capsys.readouterr().err
    assert (project / ".claude/hooks/nested_rules.py").is_file()

    assert main(["hooks", "remove", "--force"], cwd=project) == 0
    captured = capsys.readouterr()
    skipped = "managed registration not found (edited or removed by hand), skipped: "
    assert f"{skipped}.claude/settings.json PreToolUse [Read]\n" in captured.err
    assert f"{skipped}.claude/settings.json CwdChanged\n" in captured.err
    assert "unregister" not in captured.out
    assert "remove\tnested_rules\tclaude\t.claude/hooks/nested_rules.py" in captured.out
    assert _manifest(project)["hooks"] == []


def test_path_managed_by_another_hook_is_refused_even_with_overwrite(env, capsys) -> None:
    source, project, config = env
    catalog_path = source / "hooks/generated/catalog.json"
    catalog = _json(catalog_path)
    catalog["hooks"].append({**catalog["hooks"][0], "id": "twin"})
    catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0
    capsys.readouterr()

    assert _run(project, config, "install", "--agent", "claude", "--overwrite", "twin") == 4

    assert (
        ".claude/hooks/nested_rules.py is already managed by another hook installation"
    ) in capsys.readouterr().err
    assert [entry["hookId"] for entry in _manifest(project)["hooks"]] == ["nested_rules"]


@pytest.mark.parametrize(("existing", "action"), [(None, "seed"), ("mine: 1\n", "keep-seed")])
def test_seed_files_are_reported_and_always_recorded(
    env, write_config, capsys, existing, action
) -> None:
    source, _, _ = env
    self_config = write_config(source / "self.yaml", source, source / "index.json")
    seed = source / ".claude" / "hooks" / "config" / "repo_only.yaml"
    if existing is not None:
        seed.parent.mkdir(parents=True)
        seed.write_text(existing, encoding="utf-8")
    argv = ["hooks", "install", "--config", str(self_config), "--agent", "claude", "repo_only"]

    assert main(argv, cwd=source) == 0

    out = capsys.readouterr().out
    assert f"{action}\trepo_only\tclaude\t.claude/hooks/config/repo_only.yaml\n" in out
    assert seed.read_text(encoding="utf-8") == (existing or "# fixture\n")
    [entry] = _manifest(source)["hooks"]
    assert entry["seedFiles"] == ["config/repo_only.yaml"]
    placed = (source / ".claude" / "hooks" / "repo_only.py").read_bytes()
    assert entry["files"] == {"repo_only.py": hashlib.sha256(placed).hexdigest()}


def test_copilot_install_shares_hooks_dir_and_prints_the_trust_notice(env, capsys) -> None:
    _, project, config = env
    hooks_dir = project / ".github" / "hooks"
    hooks_dir.mkdir(parents=True)
    other = hooks_dir / "team.json"
    other.write_text('{"version": 1, "hooks": {}}', encoding="utf-8")

    assert _run(project, config, "install", "--agent", "copilot", "nested_rules") == 0
    captured = capsys.readouterr()
    assert (
        "register	nested_rules	copilot	"
        ".github/hooks/agent-tooling.json notification [permission_prompt]"
    ) in captured.out
    assert "--trust-folder" in captured.err and ".gitignore" in captured.err
    assert (hooks_dir / "agent-tooling" / "nested_rules.py").is_file()
    assert _json(hooks_dir / "agent-tooling.json") == {
        "version": 1,
        "hooks": {
            "notification": [
                {
                    "type": "command",
                    "command": f"{_python_command()} .github/hooks/agent-tooling/nested_rules.py",
                    "cwd": ".",
                    "matcher": "permission_prompt",
                    "timeout": 5,
                }
            ]
        },
    }

    assert _run(project, config, "update") == 0
    assert "unchanged	nested_rules	copilot" in capsys.readouterr().out

    assert main(["hooks", "remove"], cwd=project) == 0
    assert not (hooks_dir / "agent-tooling.json").exists()
    assert not (hooks_dir / "agent-tooling").exists() or not any(
        (hooks_dir / "agent-tooling").iterdir()
    )
    assert other.read_text(encoding="utf-8") == '{"version": 1, "hooks": {}}'
