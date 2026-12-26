"""Managed commands record their scope in projects.json and their changes in events.jsonl."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.config import events_path, projects_ledger_path, user_config_path
from skill_tools.projects import load_ledger, read_events

ALPHA = "plugins/one/skills/alpha/SKILL.md"
BETA = "plugins/two/beta/SKILL.md"


@pytest.fixture
def env(tmp_path: Path, make_repo, make_hook_repo, hook_catalog, write_config):
    source = make_hook_repo(make_repo(tmp_path / "source"), hook_catalog)
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    return source, project, config


def _skills(command: str, project: Path, config: Path | None, *argv: str) -> int:
    options = [] if config is None else ["--config", str(config)]
    return main(["skills", command, *options, *argv], cwd=project)


def _events(**match: str) -> list[tuple[str, str]]:
    """(operation, id) of recorded events whose fields equal ``match``."""

    return [
        (event.operation, event.id)
        for event in read_events()
        if all(getattr(event, key) == value for key, value in match.items())
    ]


def _roots() -> list[Path | None]:
    return [entry.root for entry in load_ledger()]


def _edit_alpha(source: Path, text: str) -> None:
    (source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md").write_text(
        f"---\nname: alpha\ndescription: {text}\n---\n", encoding="utf-8"
    )


def test_install_registers_the_project_and_records_one_event_per_skill(env) -> None:
    _, project, config = env
    assert _skills("install", project, config, "alpha", BETA) == 0

    assert _roots() == [project.resolve()]
    events = read_events()
    assert [(e.operation, e.id) for e in events] == [("install", ALPHA), ("install", BETA)]
    first = events[0]
    assert (first.kind, first.scope, first.root, first.mode, first.source) == (
        "skill",
        "project",
        project.resolve(),
        "copy",
        "local",
    )


def test_installing_a_managed_skill_again_is_a_reinstall(env) -> None:
    _, project, config = env
    assert _skills("install", project, config, "alpha") == 0
    assert _skills("install", project, config, "--overwrite", "alpha") == 0
    assert _skills("install", project, config, "--overwrite", "--mode", "link", "alpha") == 0

    assert _events(kind="skill") == [("install", ALPHA), ("reinstall", ALPHA), ("reinstall", ALPHA)]
    assert read_events()[-1].mode == "link"


def test_overwriting_an_unmanaged_directory_counts_as_an_install(env) -> None:
    _, project, config = env
    unmanaged = project / ".claude" / "skills" / "alpha"
    unmanaged.mkdir(parents=True)
    (unmanaged / "SKILL.md").write_text("hand-made\n", encoding="utf-8")

    assert _skills("install", project, config, "--overwrite", "alpha") == 0
    assert _events() == [("install", ALPHA)]


def test_dry_runs_record_nothing(env) -> None:
    _, project, config = env
    assert _skills("install", project, config, "--dry-run", "alpha") == 0
    assert not projects_ledger_path().exists()
    assert not events_path().exists()

    assert _skills("install", project, config, "alpha") == 0
    before = (projects_ledger_path().read_bytes(), events_path().read_bytes())
    assert _skills("remove", project, None, "--dry-run", "alpha") == 0
    assert _skills("update", project, config, "--dry-run") == 0
    assert (projects_ledger_path().read_bytes(), events_path().read_bytes()) == before


def test_update_records_only_changed_skills_and_remove_records_removals(env) -> None:
    source, project, config = env
    assert _skills("install", project, config, "alpha", BETA) == 0
    assert _skills("update", project, config) == 0
    assert _events(operation="update") == []

    _edit_alpha(source, "Updated")
    assert _skills("update", project, config) == 0
    assert _events(operation="update") == [("update", ALPHA)]

    assert _skills("remove", project, None, "alpha") == 0
    assert _events(operation="remove") == [("remove", ALPHA)]


def test_removing_one_of_several_targets_records_no_removal(env) -> None:
    _, project, config = env
    with config.open("a", encoding="utf-8") as stream:
        stream.write(
            "targets:\n  a:\n    destination: .a/skills\n  b:\n    destination: .b/skills\n"
        )
    assert _skills("install", project, config, "alpha", "--target", "a,b") == 0
    assert _events(kind="skill") == [("install", ALPHA)]

    assert _skills("remove", project, None, ".a/skills/alpha") == 0
    assert _events(operation="remove") == []

    assert _skills("remove", project, None, "alpha") == 0
    assert _events(operation="remove") == [("remove", ALPHA)]


def test_removing_every_target_at_once_records_one_removal(env) -> None:
    _, project, config = env
    with config.open("a", encoding="utf-8") as stream:
        stream.write(
            "targets:\n  a:\n    destination: .a/skills\n  b:\n    destination: .b/skills\n"
        )
    assert _skills("install", project, config, "alpha", "--target", "a,b") == 0
    assert _skills("remove", project, None, "alpha") == 0
    assert _events(operation="remove") == [("remove", ALPHA)]


def test_sync_records_its_installs_and_removals(env) -> None:
    _, project, config = env
    original = config.read_text(encoding="utf-8")
    config.write_text(original + "install_skills: [alpha]\n", encoding="utf-8")
    assert _skills("sync", project, config) == 0
    config.write_text(original + f"install_skills: [{BETA}]\n", encoding="utf-8")
    assert _skills("sync", project, config) == 0

    assert _events() == [("install", ALPHA), ("remove", ALPHA), ("install", BETA)]


def test_read_only_commands_refresh_the_ledger_without_events(env) -> None:
    _, project, config = env
    other = project.parent / "other"
    other.mkdir()
    assert _skills("installed", other, None) == 0
    assert not projects_ledger_path().exists()

    assert _skills("install", project, config, "alpha") == 0
    seen = load_ledger()[0].last_seen_at
    events = events_path().read_bytes()
    assert main(["hooks", "installed"], cwd=project) == 0
    assert _skills("installed", project, None) == 0
    assert load_ledger()[0].last_seen_at >= seen
    assert events_path().read_bytes() == events


def test_global_installs_record_the_global_scope(env, isolated_home) -> None:
    _, project, config = env
    assert _skills("install", project, config, "--global", "alpha") == 0

    assert _roots() == [None]
    event = read_events()[0]
    assert (event.operation, event.scope, event.root) == ("install", "global", None)


def test_hook_operations_record_one_event_per_hook_and_agent(env) -> None:
    source, project, config = env

    def hooks(*argv: str) -> int:
        command, *rest = argv
        options = [] if command == "remove" else ["--config", str(config)]
        return main(["hooks", command, *options, *rest], cwd=project)

    assert hooks("install", "--agent", "claude,kilo", "nested_rules") == 0
    assert _events(kind="hook") == [("install", "nested_rules"), ("install", "nested_rules")]
    assert {event.agent for event in read_events()} == {"claude", "kilo"}

    assert hooks("update") == 0
    (source / "hooks/generated/claude/nested_rules.py").write_text("# v2\n", encoding="utf-8")
    assert hooks("update") == 0
    updates = [e for e in read_events() if e.operation == "update"]
    assert [(e.id, e.agent, e.source) for e in updates] == [("nested_rules", "claude", "local")]

    assert hooks("remove", "--agent", "kilo") == 0
    removals = [e for e in read_events() if e.operation == "remove"]
    assert [(e.id, e.agent) for e in removals] == [("nested_rules", "kilo")]
    assert _roots() == [project.resolve()]


def test_store_updates_are_store_events_and_link_updates_are_project_events(env) -> None:
    source, project, config = env
    assert _skills("install", project, config, "--mode", "link", "alpha") == 0

    _edit_alpha(source, "v2")
    assert _skills("update", project, config) == 0
    assert _events(operation="update", scope="project") == [("update", ALPHA)]
    assert _events(scope="store") == []

    assert main(["store", "update", "--config", str(config)], cwd=project) == 0
    assert _events(scope="store") == []

    _edit_alpha(source, "v3")
    assert main(["store", "update", "--config", str(config)], cwd=project) == 0
    store_events = [e for e in read_events() if e.scope == "store"]
    assert [(e.operation, e.id, e.root) for e in store_events] == [("update", ALPHA, None)]
    assert _events(operation="update", scope="project") == [("update", ALPHA)]


def test_a_broken_ledger_or_event_record_only_warns(env, capsys) -> None:
    _, project, config = env
    projects_ledger_path().parent.mkdir(parents=True, exist_ok=True)
    projects_ledger_path().write_text("{broken", encoding="utf-8")
    events_path().mkdir()

    assert _skills("install", project, config, "alpha") == 0
    err = capsys.readouterr().err
    assert "warning: projects ledger was not updated" in err
    assert "warning: event was not recorded" in err
    assert (project / ".claude" / "skills" / "alpha" / "SKILL.md").is_file()


def test_the_environment_variable_disables_recording(env, monkeypatch) -> None:
    _, project, config = env
    monkeypatch.setenv("SKILL_TOOLS_PROJECTS_DISABLE", "1")
    assert _skills("install", project, config, "alpha") == 0
    assert not projects_ledger_path().exists()
    assert not events_path().exists()


def test_the_global_config_disables_recording(env, capsys) -> None:
    _, project, config = env
    global_config = user_config_path()
    global_config.parent.mkdir(parents=True)
    global_config.write_text("projects:\n  record: false\n", encoding="utf-8")

    assert _skills("install", project, config, "alpha") == 0
    assert not projects_ledger_path().exists()
    assert not events_path().exists()

    assert main(["config", "show", "--config", str(config)], cwd=project) == 0
    assert "projects.record: false (global config)" in capsys.readouterr().out


def test_a_project_config_cannot_set_projects_record(env, capsys) -> None:
    _, project, config = env
    project_config = project / "skill-tools.yaml"
    project_config.write_text(
        config.read_text(encoding="utf-8") + "projects:\n  record: false\n", encoding="utf-8"
    )

    assert _skills("install", project, None, "alpha") == 0
    err = capsys.readouterr().err
    assert f"warning: {project_config}: `projects` is read only from the global config" in err
    assert _events() == [("install", ALPHA)]


@pytest.mark.parametrize("value", ['"false"', "1", "[true]"])
def test_projects_record_must_be_a_boolean(env, capsys, value) -> None:
    _, project, _ = env
    global_config = user_config_path()
    global_config.parent.mkdir(parents=True)
    global_config.write_text(f"projects:\n  record: {value}\n", encoding="utf-8")
    assert main(["config", "show"], cwd=project) == 2
    assert "projects.record must be true or false" in capsys.readouterr().err


def test_config_init_writes_projects_record(tmp_path: Path) -> None:
    assert main(["config", "init"], cwd=tmp_path) == 0
    text = user_config_path().read_text(encoding="utf-8")
    assert "projects:\n  record: true\n" in text


def _home_manifest(project: Path, home: Path) -> None:
    """The per-home manifest an older skill-tools (before 0.6.0) left behind."""

    (home / ".skill-tools").mkdir(parents=True, exist_ok=True)
    (home / ".skill-tools" / "manifest.json").write_bytes(
        (project / ".skill-tools" / "manifest.json").read_bytes()
    )


def test_the_old_home_manifest_is_never_recorded(env, isolated_home) -> None:
    _, project, config = env
    home = isolated_home["home"]
    assert _skills("install", project, config, "alpha") == 0
    _home_manifest(project, home)
    before = read_events()

    assert _skills("installed", home, None) == 0
    assert _skills("remove", home, None, "--keep-files", "alpha") == 0

    assert _roots() == [project.resolve()]
    assert read_events() == before


def test_fleet_commands_skip_a_home_row_already_in_the_ledger(
    env, isolated_home, monkeypatch, capsys
) -> None:
    from skill_tools.projects import touch_scopes

    _, project, config = env
    home = isolated_home["home"]
    assert _skills("install", project, config, "alpha") == 0
    _home_manifest(project, home)
    touch_scopes([home])  # recorded by an older skill-tools
    capsys.readouterr()

    assert (
        main(["projects", "report", "--json", "--offline", "--config", str(config)], cwd=project)
        == 0
    )
    captured = capsys.readouterr()
    assert "(1 home)" in captured.err
    [item] = [i for i in json.loads(captured.out)["items"] if i["id"] == ALPHA]
    assert item["current"]["total"] == 1

    assert main(["status", "--all-projects", "--offline"], cwd=project) == 0
    assert f"{home}\tscope\t-\t-\thome" in capsys.readouterr().out

    assert (
        main(["skills", "installed", "--unmanaged", "--all-projects", "--offline"], cwd=project)
        == 0
    )
    assert f"{home}\t-\t-\thome" in capsys.readouterr().out

    monkeypatch.setenv("SKILL_TOOLS_CONFIG", str(config))  # else the default GitHub source
    main(["skills", "update", "--all-projects"], cwd=project)
    assert "(skipped: the home directory" in capsys.readouterr().out
    # Not dropped automatically.
    assert home in _roots()


# --- templates --------------------------------------------------------------


def _template_events() -> list[tuple[str, str, str | None]]:
    return [(e.operation, e.id, e.version) for e in read_events() if e.kind == "template"]


def test_template_operations_are_recorded_one_per_template(template_project) -> None:
    project = template_project
    assert project.templates("install", "threads", "--dry-run")[0] == 0
    assert _template_events() == []
    assert project.templates("install", "threads")[0] == 0
    assert _template_events() == [("install", "threads", "1.0.0"), ("install", "plans", "1.0.0")]
    first = read_events()[0]
    assert (first.scope, first.root, first.source, first.mode) == (
        "project",
        project.root,
        "local",
        None,
    )

    assert project.templates("update")[0] == 0
    assert len(_template_events()) == 2
    project.release("plans", "1.1.0")
    assert project.templates("update")[0] == 0
    assert _template_events()[2:] == [("update", "plans", "1.1.0")]

    assert project.templates("remove", "threads")[0] == 0
    assert _template_events()[3:] == [("remove", "threads", "1.0.0"), ("remove", "plans", "1.1.0")]


def test_a_conflicting_update_is_recorded_once_and_settling_it_is_not(template_project) -> None:
    project = template_project
    assert project.templates("install", "plans")[0] == 0
    project.write("plans/guides/a.md", "mine\n")
    project.write_source("core/plans/guides/a.md", "theirs\n")
    project.release("plans", "1.1.0")
    assert project.templates("update")[0] == 4
    assert project.templates("update", "plans", "--theirs-all")[0] == 0
    assert _template_events() == [("install", "plans", "1.0.0"), ("update", "plans", "1.1.0")]


def test_a_held_major_update_is_not_recorded(template_project) -> None:
    project = template_project
    assert project.templates("install", "plans")[0] == 0
    project.release("plans", "2.0.0")
    assert project.templates("update")[0] == 0
    assert len(_template_events()) == 1
    assert project.templates("update", "--major")[0] == 0
    assert _template_events()[1:] == [("update", "plans", "2.0.0")]


def test_a_template_at_two_places_counts_once(template_project) -> None:
    project = template_project
    assert project.templates("install", "plans")[0] == 0
    assert project.templates("install", "plans", "--to", "other")[0] == 0
    project.release("plans", "1.1.0")
    assert project.templates("update")[0] == 0
    assert project.templates("remove", "plans", "--to", "other")[0] == 0
    assert [event[0] for event in _template_events()] == ["install", "update"]
    assert project.templates("remove", "plans")[0] == 0
    assert _template_events()[-1] == ("remove", "plans", "1.1.0")
