"""`skill-tools status`: per-entry states for one scope or every ledger scope, read-only."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.config import user_config_path
from skill_tools.install.state import manifest_path

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"
BETA_ID = "plugins/two/beta/SKILL.md"
ALPHA_SKILL = Path("plugins/one/skills/alpha/SKILL.md")


@pytest.fixture
def env(tmp_path: Path, make_repo, make_hook_repo, hook_catalog, write_config):
    source = make_hook_repo(make_repo(tmp_path / "source"), hook_catalog)
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {(tmp_path / 'store').resolve().as_posix()}\n")
    return source, project.resolve(), config


def _cli(config: Path, cwd: Path, *argv: str) -> int:
    return main([*argv, "--config", str(config)], cwd=cwd)


def _status(config: Path, cwd: Path, *argv: str, capsys) -> tuple[int, dict]:
    capsys.readouterr()
    selected = [] if "--all-projects" in argv else ["--config", str(config)]
    code = main(["status", *selected, "--json", *argv], cwd=cwd)
    return code, json.loads(capsys.readouterr().out)


def _project_config(config: Path, *roots: Path) -> None:
    """--all-projects reads each project's own skill-tools.yaml."""

    for root in roots:
        shutil.copyfile(config, root / "skill-tools.yaml")


def _states(payload: dict, scope: int = 0) -> dict[str, str]:
    scope_payload = payload["scopes"][scope]
    states = {item["id"]: item["state"] for item in scope_payload["skills"]}
    states.update(
        {f"{item['id']}:{item['agent']}": item["state"] for item in scope_payload["hooks"]}
    )
    return states


def _bump_alpha(source: Path, version: str | None = None, body: str = "changed") -> None:
    meta = f"meta:\n  version: {version}\n" if version else ""
    (source / ALPHA_SKILL).write_text(
        f"---\nname: alpha\ndescription: Description for alpha\n{meta}---\n\n# {body}\n",
        encoding="utf-8",
    )


def test_fresh_installs_are_up_to_date_and_nothing_is_written(env, capsys) -> None:
    source, project, config = env
    assert _cli(config, project, "skills", "install", "alpha") == 0
    assert _cli(config, project, "hooks", "install", "--agent", "claude", "nested_rules") == 0
    before = manifest_path(project).read_bytes()
    state_files = sorted(p.name for p in (project / ".skill-tools").iterdir())

    code, payload = _status(config, project, capsys=capsys)

    assert code == 0
    assert _states(payload) == {ALPHA_ID: "up-to-date", "nested_rules:claude": "up-to-date"}
    assert manifest_path(project).read_bytes() == before
    assert sorted(p.name for p in (project / ".skill-tools").iterdir()) == state_files


def test_text_output_lists_entries(env, capsys) -> None:
    source, project, config = env
    assert _cli(config, project, "skills", "install", "alpha") == 0
    capsys.readouterr()

    assert main(["status", "--config", str(config)], cwd=project) == 0
    out, err = capsys.readouterr()
    assert out.splitlines()[0] == "kind\tid\tpath\tstate\tdetail"
    assert f"skill\t{ALPHA_ID}\t.claude/skills/alpha\tup-to-date\t" in out
    assert "summary: 1 up-to-date" in err


def test_outdated_shows_versions_or_content_changed(env, capsys) -> None:
    source, project, config = env
    _bump_alpha(source, "1.0.0", body="alpha")
    assert _cli(config, project, "skills", "install", "alpha") == 0

    _bump_alpha(source, "1.1.0")
    code, payload = _status(config, project, capsys=capsys)
    alpha = payload["scopes"][0]["skills"][0]
    assert code == 0
    assert (alpha["state"], alpha["detail"]) == ("outdated", "1.0.0 -> 1.1.0")
    assert (alpha["installedVersion"], alpha["availableVersion"]) == ("1.0.0", "1.1.0")

    _bump_alpha(source, "1.0.0", body="other")
    _, payload = _status(config, project, capsys=capsys)
    assert payload["scopes"][0]["skills"][0]["detail"] == "content changed"


def test_drift_and_missing_are_structured(env, capsys) -> None:
    source, project, config = env
    assert _cli(config, project, "skills", "install", "alpha", "beta") == 0
    skills = project / ".claude" / "skills"
    (skills / "alpha" / "SKILL.md").write_text("edited\n", encoding="utf-8")
    (skills / "alpha" / "references" / "guide.md").unlink()
    shutil.rmtree(skills / "beta")

    code, payload = _status(config, project, capsys=capsys)
    by_id = {item["id"]: item for item in payload["scopes"][0]["skills"]}
    assert code == 0
    assert by_id[ALPHA_ID]["state"] == "drifted"
    assert by_id[ALPHA_ID]["modified"] == ["SKILL.md"]
    assert by_id[ALPHA_ID]["missing"] == ["references/guide.md"]
    assert by_id[BETA_ID]["state"] == "missing"


def test_not_in_catalog_and_source_mismatch(env, tmp_path, make_repo, write_config, capsys) -> None:
    source, project, config = env
    assert _cli(config, project, "skills", "install", "alpha", "beta") == 0
    shutil.rmtree(source / "plugins" / "two" / "beta")
    _, payload = _status(config, project, capsys=capsys)
    assert _states(payload)[BETA_ID] == "not-in-catalog"

    other = make_repo(tmp_path / "other-source")
    other_config = write_config(tmp_path / "other.yaml", other, tmp_path / "index.json")
    _, payload = _status(other_config, project, capsys=capsys)
    assert set(_states(payload).values()) == {"source-mismatch"}


def test_hook_drift_and_outdated(env, capsys) -> None:
    source, project, config = env
    assert _cli(config, project, "hooks", "install", "--agent", "claude", "nested_rules") == 0

    (source / "hooks" / "generated" / "claude" / "nested_rules.py").write_text("# v2\n", "utf-8")
    _, payload = _status(config, project, capsys=capsys)
    assert _states(payload)["nested_rules:claude"] == "outdated"

    settings = project / ".claude" / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8"))
    data["hooks"].pop("CwdChanged")
    settings.write_text(json.dumps(data), encoding="utf-8")
    _, payload = _status(config, project, capsys=capsys)
    hook = payload["scopes"][0]["hooks"][0]
    assert hook["state"] == "drifted"
    assert "CwdChanged" in hook["detail"]

    (project / ".claude" / "hooks" / "nested_rules.py").unlink()
    _, payload = _status(config, project, capsys=capsys)
    assert payload["scopes"][0]["hooks"][0]["state"] == "missing"


@pytest.mark.parametrize(
    "content",
    ['{"hooks": []}', '{"hooks": {"CwdChanged": {}}}', "{not json"],
    ids=["hooks-not-object", "event-not-array", "not-json"],
)
def test_unusable_registration_file_is_drift(env, capsys, content: str) -> None:
    _, project, config = env
    assert _cli(config, project, "skills", "install", "alpha") == 0
    assert _cli(config, project, "hooks", "install", "--agent", "claude", "nested_rules") == 0
    settings = project / ".claude" / "settings.json"
    settings.write_text(content, encoding="utf-8")

    code, payload = _status(config, project, capsys=capsys)

    assert code == 0
    assert _states(payload) == {ALPHA_ID: "up-to-date", "nested_rules:claude": "drifted"}
    detail = payload["scopes"][0]["hooks"][0]["detail"]
    assert detail.startswith("registration changed or missing: ")
    assert "CwdChanged" in detail
    assert settings.read_text(encoding="utf-8") == content


def test_hook_with_some_files_gone_is_drift(env, capsys) -> None:
    _, project, config = env
    assert _cli(config, project, "hooks", "install", "--agent", "kilo", "nested_rules") == 0
    (project / ".kilo" / "plugin" / "nested_rules.py").unlink()

    code, payload = _status(config, project, capsys=capsys)

    hook = payload["scopes"][0]["hooks"][0]
    assert code == 0
    assert (hook["state"], hook["detail"]) == ("drifted", "missing: nested_rules.py")
    assert (hook["modified"], hook["missing"]) == ([], ["nested_rules.py"])


def test_offline_hooks_are_judged_from_the_disk(env, capsys) -> None:
    source, project, config = env
    assert _cli(config, project, "hooks", "install", "--agent", "claude,kilo", "nested_rules") == 0
    (source / "hooks" / "generated" / "claude" / "nested_rules.py").write_text("# v2\n", "utf-8")
    (project / ".kilo" / "plugin" / "nested_rules.py").write_text("edited\n", encoding="utf-8")

    code, payload = _status(config, project, "--offline", capsys=capsys)

    assert code == 0
    assert _states(payload) == {"nested_rules:claude": "intact", "nested_rules:kilo": "drifted"}


def test_offline_checks_only_the_disk(env, capsys) -> None:
    source, project, config = env
    assert _cli(config, project, "skills", "install", "alpha", "beta") == 0
    _bump_alpha(source, "9.9.9")
    (project / ".claude" / "skills" / "beta" / "SKILL.md").write_text("x\n", encoding="utf-8")
    # A source that cannot be read does not matter offline.
    config.write_text(config.read_text(encoding="utf-8").replace("source:", "sourcex:"), "utf-8")

    code, payload = _status(config, project, "--offline", capsys=capsys)
    assert code == 0
    assert _states(payload) == {ALPHA_ID: "intact", BETA_ID: "drifted"}


def test_exit_code_option(env, capsys) -> None:
    source, project, config = env
    assert _cli(config, project, "skills", "install", "alpha") == 0
    assert main(["status", "--config", str(config), "--exit-code"], cwd=project) == 0
    _bump_alpha(source, "2.0.0")
    assert main(["status", "--config", str(config)], cwd=project) == 0
    assert main(["status", "--config", str(config), "--exit-code"], cwd=project) == 5


def test_interrupted_scope_is_reported_without_recovery(env, capsys) -> None:
    source, project, config = env
    assert _cli(config, project, "skills", "install", "alpha") == 0
    journal = project / ".skill-tools" / "transaction.json"
    journal.write_text("{not json", encoding="utf-8")

    code, payload = _status(config, project, capsys=capsys)
    assert code == 0
    assert payload["scopes"][0]["status"] == "interrupted"
    assert journal.read_text(encoding="utf-8") == "{not json"
    assert main(["status", "--config", str(config), "--exit-code"], cwd=project) == 5


def test_link_entries_share_one_store_check(env, tmp_path, capsys) -> None:
    source, project, config = env
    second = tmp_path / "second"
    second.mkdir()
    for root in (project, second):
        assert _cli(config, root, "skills", "install", "--mode", "link", "alpha") == 0
    _project_config(config, project, second)

    _, payload = _status(config, project, capsys=capsys)
    alpha = payload["scopes"][0]["skills"][0]
    assert (alpha["mode"], alpha["state"]) == ("link", "up-to-date")

    _bump_alpha(source, "3.0.0")
    _, payload = _status(config, tmp_path, "--all-projects", capsys=capsys)
    assert [_states(payload, i)[ALPHA_ID] for i in range(2)] == ["outdated", "outdated"]

    store_skill = next((tmp_path / "store").rglob("SKILL.md"))
    store_skill.write_text("edited\n", encoding="utf-8")
    _, payload = _status(config, tmp_path, "--all-projects", capsys=capsys)
    states = [payload["scopes"][i]["skills"][0] for i in range(2)]
    assert {item["state"] for item in states} == {"drifted"}
    assert states[0]["modified"] == ["SKILL.md"]


def _linked(env, *names: str) -> tuple[Path, dict[str, str]]:
    """Link-install ``names``; return the store root and each skill's store path."""

    _, project, config = env
    assert _cli(config, project, "skills", "install", "--mode", "link", *names) == 0
    entries = json.loads(manifest_path(project).read_text(encoding="utf-8"))["entries"]
    store = (project.parent / "store").resolve()
    return store, {entry["bundleName"]: entry["store"] for entry in entries}


def _link_results(env, capsys) -> dict[str, dict]:
    _, project, config = env
    code, payload = _status(config, project, "--offline", capsys=capsys)
    assert code == 0
    return {item["id"]: item for item in payload["scopes"][0]["skills"]}


def test_store_journal_then_missing_directory_take_precedence(env, capsys) -> None:
    store, paths = _linked(env, "alpha")
    (store / ".skill-tools" / "manifest.json").write_text("{not json", encoding="utf-8")
    shutil.rmtree(store / paths["alpha"])

    alpha = _link_results(env, capsys)[ALPHA_ID]
    assert (alpha["state"], alpha["detail"]) == (
        "missing",
        f"the store entry {paths['alpha']} is gone",
    )

    journal = store / ".skill-tools" / "transaction.json"
    journal.write_text("{not json", encoding="utf-8")
    alpha = _link_results(env, capsys)[ALPHA_ID]
    assert (alpha["state"], alpha["detail"]) == (
        "interrupted",
        f"the skill store {store} has an interrupted transaction",
    )
    assert journal.read_text(encoding="utf-8") == "{not json"


def test_unreadable_store_manifest_drifts_every_link_into_it(env, capsys) -> None:
    store, _ = _linked(env, "alpha", "beta")
    path = store / ".skill-tools" / "manifest.json"
    path.write_text("{not json", encoding="utf-8")

    results = _link_results(env, capsys)

    assert [results[key]["state"] for key in (ALPHA_ID, BETA_ID)] == ["drifted", "drifted"]
    prefix = (
        f"the store manifest is unreadable: managed manifest is unreadable or invalid: {path}: "
    )
    assert results[ALPHA_ID]["detail"].startswith(prefix)
    assert results[BETA_ID]["detail"] == results[ALPHA_ID]["detail"]


def test_store_manifest_without_the_entry_is_drift(env, capsys) -> None:
    store, paths = _linked(env, "alpha")
    path = store / ".skill-tools" / "manifest.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["entries"] = []
    path.write_text(json.dumps(raw), encoding="utf-8")

    alpha = _link_results(env, capsys)[ALPHA_ID]

    assert (alpha["state"], alpha["detail"]) == (
        "drifted",
        f"the store manifest has no entry {paths['alpha']}",
    )


def test_store_record_is_matched_ignoring_case_and_supplies_the_version(env, capsys) -> None:
    store, _ = _linked(env, "alpha")
    path = store / ".skill-tools" / "manifest.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    (record,) = raw["entries"]
    record["destination"] = record["destination"].upper()
    record["installPath"] = f"{record['destination']}/alpha"
    record["version"] = "9.9.9"
    path.write_text(json.dumps(raw), encoding="utf-8")

    alpha = _link_results(env, capsys)[ALPHA_ID]

    assert (alpha["state"], alpha["detail"]) == ("intact", None)
    assert alpha["installedVersion"] == "9.9.9"


def test_store_entry_drift_lists_modified_and_missing_files(env, capsys) -> None:
    store, paths = _linked(env, "alpha")
    directory = store / paths["alpha"]
    (directory / "SKILL.md").write_text("edited\n", encoding="utf-8")
    (directory / "references" / "guide.md").unlink()

    alpha = _link_results(env, capsys)[ALPHA_ID]

    assert alpha["state"] == "drifted"
    assert alpha["modified"] == ["SKILL.md"]
    assert alpha["missing"] == ["references/guide.md"]
    assert alpha["detail"] == (
        f"store entry {paths['alpha']}: modified: SKILL.md; missing: references/guide.md"
    )


def test_symlink_inside_a_store_entry_is_drift(env, tmp_path, capsys) -> None:
    store, paths = _linked(env, "alpha")
    references = store / paths["alpha"] / "references"
    moved = tmp_path / "moved-references"
    references.rename(moved)
    references.symlink_to(moved, target_is_directory=True)

    alpha = _link_results(env, capsys)[ALPHA_ID]

    assert (alpha["state"], alpha["detail"]) == (
        "drifted",
        f"managed installation contains a symlink: {references}",
    )
    assert (alpha["modified"], alpha["missing"]) == ([], [])


def test_all_projects_walks_the_ledger_and_keeps_going(env, tmp_path, capsys) -> None:
    source, project, config = env
    gone = tmp_path / "gone"
    gone.mkdir()
    broken = tmp_path / "broken"
    broken.mkdir()
    for root in (project, gone, broken):
        assert _cli(config, root, "skills", "install", "alpha") == 0
    _project_config(config, project, broken)
    shutil.rmtree(gone)
    manifest_path(broken).write_text("{", encoding="utf-8")

    code, payload = _status(config, tmp_path, "--all-projects", capsys=capsys)
    by_root = {Path(item["root"]).name: item for item in payload["scopes"]}
    assert by_root["gone"]["status"] == "missing"
    assert by_root["broken"]["status"] == "error"
    assert by_root["project"]["status"] == "ok"
    assert by_root["project"]["skills"][0]["state"] == "up-to-date"
    assert code == 4  # the unreadable manifest's error code, after every scope is shown

    capsys.readouterr()
    main(["status", "--all-projects"], cwd=tmp_path)
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "scope\tkind\tid\tpath\tstate\tdetail"
    assert f"{gone.resolve()}\tscope\t-\t-\tmissing\t" in out


def test_all_projects_excludes_other_scopes_and_global_overrides(env, capsys) -> None:
    _, project, config = env
    assert main(["status", "--all-projects", "--global"], cwd=project) == 2
    capsys.readouterr()
    assert main(["status", "--all-projects", "--config", str(config)], cwd=project) == 2
    assert "--config cannot be used with --all-projects" in capsys.readouterr().err


def test_all_projects_lists_projects_before_the_global_scope(
    env, tmp_path, isolated_home, capsys
) -> None:
    _, project, config = env
    assert _cli(config, project, "skills", "install", "alpha") == 0
    assert _cli(config, project, "skills", "install", "--global", "beta") == 0
    _project_config(config, project)
    global_config = user_config_path()
    global_config.parent.mkdir(parents=True)
    shutil.copyfile(config, global_config)

    code, payload = _status(config, tmp_path, "--all-projects", capsys=capsys)
    assert code == 0
    assert [item["scope"] for item in payload["scopes"]] == ["project", "global"]
    assert payload["scopes"][1]["skills"][0]["state"] == "up-to-date"


def test_empty_scope(env, capsys) -> None:
    _, project, config = env
    assert main(["status", "--config", str(config)], cwd=project) == 0
    assert "(no managed skills, hooks, or templates)" in capsys.readouterr().out
