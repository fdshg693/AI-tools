"""`skill-tools doctor` and the warnings printed after an install."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_tools.cli import main, tools_cmd
from skill_tools.config import user_config_path
from skill_tools.device_setup import device as device_module

SECRET = "s3cr3t-value"
REGISTRY = """\
version: 1
items:
  - id: owner-log
    title: Owner log
    why: nothing is sent
    level: required
    scope: device
    profile: owner
    checks: [{file: logs/.env}]
    fix: run it
    doc: docs/log.md#setup
  - id: alpha-key
    title: Alpha key
    why: alpha fails
    level: required
    scope: device
    when: {any: [{command: alpha-tool}, {skill: alpha}]}
    checks:
      - any_of:
          - env: ALPHA_API_KEY
          - config_key: {file: ~/alpha.toml, keys: [api_key]}
      - config_match: {file: ~/alpha.toml, expect: {mode: {equals: fast}}}
    fix: set it
    by_user: true
    doc: docs/alpha.md
    covers: {tools: [alpha-tool], env: [ALPHA_API_KEY]}
  - id: hook-python
    title: Hook runtime
    why: hooks do nothing
    level: required
    scope: device
    when: {any: [{hook: nested_rules}]}
    checks: [{file: ~/runtime}]
    fix: install it
    doc: docs/hook.md
  - id: sometimes
    title: Sometimes
    why: rarely used
    level: optional
    scope: checkout
    when: {note: you use it}
    checks: [{file: absent.toml}]
    fix: copy it
    doc: docs/x.md
"""


@pytest.fixture
def env(tmp_path, isolated_home, make_repo, make_hook_repo, monkeypatch):
    monkeypatch.delenv("ALPHA_API_KEY", raising=False)
    monkeypatch.setattr(device_module, "managed_settings_dir", lambda: tmp_path / "managed")
    source = make_hook_repo(make_repo(tmp_path / "source"))
    (source / "registry").mkdir()
    (source / "registry/device-setup.yaml").write_text(REGISTRY, encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    _configure(source)
    return source, project, isolated_home["home"]


def _configure(source: Path, doctor: str = "") -> None:
    path = user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = f"source:\n  type: local\n  path: {source.as_posix()}\n{doctor}"
    path.write_text(text, encoding="utf-8")


def _doctor(project: Path, capsys, *argv: str) -> tuple[int, dict]:
    capsys.readouterr()
    code = main(["doctor", "--json", *argv], cwd=project)
    out = capsys.readouterr().out
    payload = json.loads(out)
    return code, {**payload, "states": {i["id"]: i["state"] for i in payload["items"]}}


def test_defaults_list_only_open_items_and_count_the_rest(env, capsys) -> None:
    source, project, home = env
    assert main(["doctor"], cwd=project) == 0
    out, err = capsys.readouterr()
    assert out == "(nothing to set up)\n"
    assert "not checked: 1 for another profile" in err
    assert "not listed: 1 not ok" in err

    assert main(["doctor", "--all"], cwd=project) == 0
    out = capsys.readouterr().out
    assert "n/a\trequired\towner-log" in out
    assert "missing\toptional\tsometimes" in out and "only if: you use it" in out


def test_profile_and_exit_code(env, capsys) -> None:
    source, project, home = env
    assert _doctor(project, capsys, "--exit-code")[0] == 0
    _configure(source, "doctor:\n  profile: owner\n")
    code, payload = _doctor(project, capsys, "--exit-code")
    assert code == 5
    assert payload["states"]["owner-log"] == "missing"
    assert payload["items"][0]["doc"] == f"{(source / 'docs/log.md').resolve()}#setup"
    assert _doctor(project, capsys)[0] == 0

    (source / "logs").mkdir()
    (source / "logs/.env").write_text("x", encoding="utf-8")
    assert _doctor(project, capsys, "--exit-code")[0] == 0


def test_skip_needs_a_reason_and_a_known_id(env, capsys) -> None:
    source, project, home = env
    _configure(source, "doctor:\n  profile: owner\n  skip: {owner-log: not here, gone: old}\n")
    code, payload = _doctor(project, capsys, "--exit-code")
    assert (code, payload["states"]["owner-log"]) == (0, "skipped")
    assert payload["summary"]["notChecked"] == {"profile": 0, "skip": 1}
    main(["doctor", "--all"], cwd=project)
    out, err = capsys.readouterr()
    assert "reason: not here" in out
    assert "doctor.skip.gone: no such item" in err

    for broken in ("skip: {owner-log: }", "skip: [owner-log]", "profile: other", "extra: 1"):
        _configure(source, f"doctor:\n  {broken}\n")
        assert main(["doctor"], cwd=project) == 2


def test_settings_come_only_from_the_global_config(env, tmp_path, capsys, monkeypatch) -> None:
    source, project, home = env
    _configure(source, "doctor:\n  profile: owner\n")
    (project / "skill-tools.yaml").write_text("source: {type: nonsense}\n", encoding="utf-8")
    assert _doctor(project, capsys)[1]["profile"] == "owner"

    other = tmp_path / "other.yaml"
    other.write_text(
        f"source: {{type: local, path: {source.as_posix()}}}\ndoctor: {{skip: {{owner-log: x}}}}\n",
        encoding="utf-8",
    )
    assert _doctor(project, capsys, "--config", str(other))[1]["states"]["owner-log"] == "missing"
    monkeypatch.setenv("SKILL_TOOLS_CONFIG", str(other))
    assert _doctor(project, capsys)[1]["states"]["owner-log"] == "missing"


def test_source_without_the_registry_does_not_pass(env, capsys) -> None:
    source, project, home = env
    (source / "registry/device-setup.yaml").unlink()
    assert main(["doctor"], cwd=project) == 0
    assert "nothing was checked" in capsys.readouterr().err
    code, payload = _doctor(project, capsys, "--exit-code")
    assert (code, payload["registry"]) == (5, None)


def test_values_never_appear_and_nothing_is_written(env, tmp_path, capsys, monkeypatch) -> None:
    source, project, home = env
    assert main(["skills", "install", "alpha", "--global"], cwd=project) == 0
    monkeypatch.setenv("SKILL_TOOLS_LOG_DISABLE", "1")
    (home / ".claude/settings.json").write_text(
        json.dumps({"env": {"ALPHA_API_KEY": SECRET}}), encoding="utf-8"
    )

    def outputs(text: str) -> str:
        (home / "alpha.toml").write_text(text, encoding="utf-8")
        before = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
        capsys.readouterr()
        for argv in (["doctor"], ["doctor", "--all"], ["doctor", "--json"]):
            main(argv, cwd=project)
        assert {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")} == before
        return "".join(capsys.readouterr())

    for text, expected in (
        (f'api_key = "{SECRET}"\nmode = "{SECRET}"\n', "mode in ~/alpha.toml is not the expected"),
        (f'{SECRET} = "', "~/alpha.toml could not be parsed"),
        (f'api_key = "{SECRET}"\nmode = "fast"\n', "ALPHA_API_KEY is set in"),
    ):
        shown = outputs(text)
        assert SECRET not in shown
        assert expected in shown


def test_doctor_sends_no_telemetry(env, monkeypatch) -> None:
    source, project, home = env
    calls: list[int] = []
    monkeypatch.setattr("skill_tools.cli.finish_telemetry", lambda: calls.append(1))
    main(["doctor"], cwd=project)
    assert calls == []
    main(["skills", "list"], cwd=project)
    assert calls == [1]


# -- warnings after an install -------------------------------------------------------


def _require(source: Path, meta: str) -> None:
    (source / "plugins/one/skills/alpha/SKILL.md").write_text(
        f"---\nname: alpha\ndescription: d\nmeta:\n{meta}---\n\n# alpha\n", encoding="utf-8"
    )


def test_skill_install_warns_on_stderr_without_failing(env, capsys) -> None:
    source, project, home = env
    _require(source, "  requires_repo_tools: alpha-tool\n  requires_env: ALPHA_API_KEY\n")
    assert main(["skills", "install", "alpha", "--dry-run"], cwd=project) == 0
    assert "alpha-key" not in capsys.readouterr().err
    assert main(["skills", "install", "alpha"], cwd=project) == 0
    out, err = capsys.readouterr()
    assert "alpha-key" not in out
    assert "requires the tool 'alpha-tool', which is not on PATH" in err
    assert "warning: alpha-key (required) is not set up" in err
    assert "owner-log" not in err and "hook-python" not in err


def test_unrelated_skill_and_skipped_item_do_not_warn(env, capsys) -> None:
    source, project, home = env
    assert main(["skills", "install", "beta"], cwd=project) == 0
    assert "warning" not in capsys.readouterr().err
    _configure(source, "doctor:\n  skip: {alpha-key: unused}\n")
    assert main(["skills", "install", "alpha"], cwd=project) == 0
    assert "alpha-key" not in capsys.readouterr().err


def test_hooks_and_skills_sync_warn_only_for_what_they_add(env, capsys) -> None:
    source, project, home = env
    (project / "skill-tools.yaml").write_text(
        "install_skills: [alpha]\nhooks: {install: {claude: [nested_rules]}}\n", encoding="utf-8"
    )
    for group, item in (("skills", "alpha-key"), ("hooks", "hook-python")):
        assert main([group, "sync"], cwd=project) == 0
        assert f"warning: {item}" in capsys.readouterr().err
        assert main([group, "sync", "--update"], cwd=project) == 0
        assert f"warning: {item}" not in capsys.readouterr().err


def test_hook_and_tool_installs_warn(env, capsys, monkeypatch) -> None:
    source, project, home = env
    argv = ["hooks", "install", "--agent", "claude", "nested_rules"]
    assert main(argv, cwd=project) == 0
    assert "warning: hook-python" in capsys.readouterr().err

    monkeypatch.setattr(tools_cmd, "install_repo_tools", lambda *a, **k: ())
    assert main(["tools", "install", "alpha-tool"], cwd=project) == 0
    assert "warning: alpha-key" in capsys.readouterr().err
    assert main(["tools", "install", "beta-tool"], cwd=project) == 0
    assert "warning" not in capsys.readouterr().err


def test_broken_registry_does_not_fail_an_install(env, capsys) -> None:
    source, project, home = env
    (source / "registry/device-setup.yaml").write_text("a: [", encoding="utf-8")
    assert main(["skills", "install", "alpha"], cwd=project) == 0
    assert "could not check the settings" in capsys.readouterr().err
    assert main(["doctor"], cwd=project) == 2
