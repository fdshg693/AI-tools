"""`hooks update` / `hooks remove`, drift checks, and file-transaction recovery."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_tools.install import transaction
from skill_tools.cli import main
from skill_tools.hooks.registrars import _python_command
from skill_tools.models import InstallError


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


def test_update_applies_catalog_changes_and_refuses_drift(env, capsys) -> None:
    source, project, config = env
    assert _run(project, config, "install", "--agent", "claude,codex", "nested_rules") == 0
    capsys.readouterr()

    catalog = _json(source / "hooks/generated/catalog.json")
    catalog["hooks"][0]["agents"]["claude"]["registrations"] = [
        {"event": "PreToolUse", "matcher": "Read|Edit", "timeout": 3}
    ]
    (source / "hooks/generated/catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    (source / "hooks/generated/claude/nested_rules.py").write_text("# v2\n", encoding="utf-8")

    assert _run(project, config, "update", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "would update\tnested_rules\tclaude\t.claude/hooks" in out
    assert "unchanged\tnested_rules\tcodex\t.codex/hooks" in out

    installed = project / ".claude" / "hooks" / "nested_rules.py"
    installed.write_text("# edited\n", encoding="utf-8")
    assert _run(project, config, "update", "nested_rules") == 4
    assert "modified" in capsys.readouterr().err
    assert _run(project, config, "update", "--force", "nested_rules") == 0

    assert installed.read_text(encoding="utf-8") == "# v2\n"
    hooks = _json(project / ".claude" / "settings.json")["hooks"]
    assert list(hooks) == ["PreToolUse"]
    assert hooks["PreToolUse"] == [
        {
            "matcher": "Read|Edit",
            "hooks": [
                {
                    "type": "command",
                    "command": _python_command(),
                    "args": ["${CLAUDE_PROJECT_DIR}/.claude/hooks/nested_rules.py"],
                    "timeout": 3,
                }
            ],
        }
    ]


def test_update_refuses_explicit_source_switch(env, make_repo, make_hook_repo, tmp_path, capsys):
    _, project, config = env
    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0
    other = make_hook_repo(make_repo(tmp_path / "other"))

    argv = ["hooks", "update", "--source", "local", "--repo", str(other), "nested_rules"]
    assert main(argv, cwd=project) == 4
    assert "refusing an implicit source switch" in capsys.readouterr().err


def test_hand_edited_registration_blocks_remove_unless_forced(env, capsys) -> None:
    _, project, config = env
    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0
    settings = project / ".claude" / "settings.json"
    data = _json(settings)
    data["hooks"]["CwdChanged"][0]["hooks"][0]["timeout"] = 1
    settings.write_text(json.dumps(data), encoding="utf-8")

    assert main(["hooks", "remove", "nested_rules"], cwd=project) == 4
    assert "use --force" in capsys.readouterr().err
    assert (project / ".claude/hooks/nested_rules.py").is_file()

    assert main(["hooks", "remove", "--force", "nested_rules"], cwd=project) == 0
    assert "skipped" in capsys.readouterr().err
    remaining = _json(settings)["hooks"]
    assert list(remaining) == ["CwdChanged"]
    assert remaining["CwdChanged"][0]["hooks"][0]["timeout"] == 1


def test_forced_remove_warns_about_an_already_missing_file(env, capsys) -> None:
    _, project, config = env
    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0
    (project / ".claude" / "hooks" / "nested_rules.py").unlink()
    capsys.readouterr()

    assert main(["hooks", "remove", "nested_rules"], cwd=project) == 4
    assert (
        "managed hook file is missing: .claude/hooks/nested_rules.py (use --force to continue)"
        in capsys.readouterr().err
    )

    assert main(["hooks", "remove", "--force", "nested_rules"], cwd=project) == 0
    assert (
        "managed hook file already missing: .claude/hooks/nested_rules.py"
        in capsys.readouterr().err
    )
    assert _manifest(project)["hooks"] == []


def _hook_status(project: Path, config: Path, capsys) -> dict:
    capsys.readouterr()
    assert main(["status", "--config", str(config), "--json"], cwd=project) == 0
    (item,) = json.loads(capsys.readouterr().out)["scopes"][0]["hooks"]
    return item


def test_status_lists_a_modified_hook_file(env, capsys) -> None:
    _, project, config = env
    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0
    (project / ".claude" / "hooks" / "nested_rules.py").write_text("# edited\n", encoding="utf-8")

    item = _hook_status(project, config, capsys)

    assert item["state"] == "drifted"
    assert item["modified"] == ["nested_rules.py"]
    assert item["missing"] == []
    assert item["detail"] == "modified: nested_rules.py"


def test_status_names_changed_registrations_with_their_matcher(env, capsys) -> None:
    _, project, config = env
    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0
    settings = project / ".claude" / "settings.json"
    data = _json(settings)
    for event in ("PreToolUse", "CwdChanged"):
        data["hooks"][event][0]["hooks"][0]["timeout"] = 1
    settings.write_text(json.dumps(data), encoding="utf-8")

    item = _hook_status(project, config, capsys)

    assert item["state"] == "drifted"
    assert item["detail"] == (
        "registration changed or missing: "
        ".claude/settings.json PreToolUse [Read], .claude/settings.json CwdChanged"
    )


@pytest.mark.parametrize("dropped", ["hook", "agent"])
def test_status_reports_a_hook_the_catalog_no_longer_publishes(env, capsys, dropped) -> None:
    source, project, config = env
    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0
    catalog_file = source / "hooks/generated/catalog.json"
    catalog = _json(catalog_file)
    if dropped == "hook":
        del catalog["hooks"][0]
    else:
        del catalog["hooks"][0]["agents"]["claude"]
    catalog_file.write_text(json.dumps(catalog), encoding="utf-8")

    item = _hook_status(project, config, capsys)

    assert (item["id"], item["agent"]) == ("nested_rules", "claude")
    assert item["state"] == "not-in-catalog"
    assert item["detail"] == "the source no longer publishes this hook for this agent"


def test_skill_operations_keep_hook_records(env, capsys) -> None:
    _, project, config = env
    manifest_file = project / ".skill-tools" / "manifest.json"
    manifest_file.parent.mkdir()
    manifest_file.write_text('{"schemaVersion": 1, "entries": []}', encoding="utf-8")

    assert _run(project, config, "install", "--agent", "claude", "nested_rules") == 0
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    assert main(["skills", "remove", "alpha"], cwd=project) == 0

    manifest = _manifest(project)
    assert manifest["schemaVersion"] == 4
    assert manifest["entries"] == []
    assert [entry["hookId"] for entry in manifest["hooks"]] == ["nested_rules"]


def test_failed_commit_restores_every_file(env, monkeypatch, capsys) -> None:
    _, project, config = env
    settings = project / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text('{"env": {}}', encoding="utf-8")

    def fail(*_args, **_kwargs):
        raise InstallError("simulated manifest failure")

    monkeypatch.setattr(transaction, "write_manifest", fail)
    assert _run(project, config, "install", "--agent", "claude,kilo", "nested_rules") == 4

    assert "simulated manifest failure" in capsys.readouterr().err
    assert settings.read_text(encoding="utf-8") == '{"env": {}}'
    assert not (project / ".claude" / "hooks" / "nested_rules.py").exists()
    assert not (project / ".kilo" / "plugin" / "nested_rules.ts").exists()
    assert not (project / ".skill-tools" / "transaction.json").exists()
    assert not any((project / ".skill-tools" / "backups").glob("*"))


def test_interrupted_file_transaction_is_rolled_back(tmp_path: Path) -> None:
    project = tmp_path / "project"
    (project / ".skill-tools" / "backups").mkdir(parents=True)
    (project / "keep.json").write_text("new", encoding="utf-8")
    (project / ".skill-tools" / "backups" / "b1").write_text("old", encoding="utf-8")
    (project / "created.py").write_text("created", encoding="utf-8")
    import hashlib

    journal = {
        "schemaVersion": 2,
        "phase": "applying",
        "manifestBefore": None,
        "operations": [
            {
                "kind": "file",
                "target": "keep.json",
                "backup": ".skill-tools/backups/b1",
                "hadTarget": True,
                "newHash": None,
                "applied": True,
            },
            {
                "kind": "file",
                "target": "created.py",
                "backup": None,
                "hadTarget": False,
                "newHash": hashlib.sha256(b"created").hexdigest(),
                "applied": True,
            },
        ],
    }
    (project / ".skill-tools" / "transaction.json").write_text(
        json.dumps(journal), encoding="utf-8"
    )

    transaction.recover_transaction(project)

    assert (project / "keep.json").read_text(encoding="utf-8") == "old"
    assert not (project / "created.py").exists()
    assert not (project / ".skill-tools" / "transaction.json").exists()


@pytest.mark.parametrize("scope", [(), ("--global",)])
def test_update_to_catalog_version_2_replaces_the_commands(
    env, isolated_home, capsys, scope: tuple[str, ...]
) -> None:
    source, project, config = env
    root = isolated_home["home"] if scope else project
    agents = "claude,codex,cursor,antigravity,copilot"
    assert _run(project, config, "install", *scope, "--agent", agents, "nested_rules") == 0
    path = source / "hooks/generated/catalog.json"
    catalog = _json(path)
    catalog["schemaVersion"] = 2
    for hook in catalog["hooks"]:
        for agent in hook["agents"].values():
            agent["onError"] = "pass"
    path.write_text(json.dumps(catalog), encoding="utf-8")
    capsys.readouterr()

    assert _run(project, config, "update", *scope) == 0
    assert "unmanaged hook" not in capsys.readouterr().err

    hooks = _json(root / ".claude/settings.json")["hooks"]
    for event in ("PreToolUse", "CwdChanged"):
        ((entry,),) = [group["hooks"] for group in hooks[event]]
        assert (entry["args"][0], entry["bash"]) == ("-c", "exit 0")
    ((entry,),) = [
        group["hooks"] for group in _json(root / ".codex/hooks.json")["hooks"]["PreToolUse"]
    ]
    assert entry["command"].endswith(" || exit 1")
    ((entry,),) = _json(root / ".cursor/hooks.json")["hooks"].values()
    assert "exit" in entry["command"]

    assert main(["hooks", "remove", *scope], cwd=project) == 0
    for file in (".claude/settings.json", ".codex/hooks.json", ".cursor/hooks.json"):
        assert not (root / file).exists()
