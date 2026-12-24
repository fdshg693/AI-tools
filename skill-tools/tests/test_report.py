"""`skill-tools report` and `skills list --with-counts`: install counts per skill."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.config import events_path
from skill_tools.projects.events import Event, append_event, read_events_lenient
from skill_tools.projects.report import (
    CurrentCounts,
    build_report,
    parse_since,
    sort_rows,
)

ALPHA_ID = "plugins/one/skills/alpha/SKILL.md"
BETA_ID = "plugins/two/beta/SKILL.md"
ALPHA_DIR = Path("plugins/one/skills/alpha")


@pytest.fixture
def env(tmp_path: Path, make_repo, make_hook_repo, hook_catalog, write_config):
    source = make_hook_repo(make_repo(tmp_path / "source"), hook_catalog)
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(
            "targets:\n  claude:\n    destination: .claude/skills\n"
            "  codex:\n    destination: .codex/skills\n"
        )
    roots = []
    for name in ("a-project", "b-project", "c-project"):
        root = tmp_path / name
        root.mkdir()
        roots.append(root.resolve())
    return source, config, roots


def _cli(config: Path, cwd: Path, *argv: str) -> int:
    return main([*argv, "--config", str(config)], cwd=cwd)


def _report(config: Path | None, cwd: Path, *argv: str, capsys) -> tuple[int, dict, str]:
    capsys.readouterr()
    selected = [] if config is None else ["--config", str(config)]
    code = main(["projects", "report", "--json", *selected, *argv], cwd=cwd)
    captured = capsys.readouterr()
    return code, json.loads(captured.out), captured.err


def _items(payload: dict) -> dict[str, dict]:
    return {item["id"]: item for item in payload["items"]}


def test_current_counts_events_and_never_installed(env, tmp_path, capsys) -> None:
    _, config, roots = env
    assert _cli(config, roots[0], "skills", "install", "alpha", "--target", "claude,codex") == 0
    assert _cli(config, roots[1], "skills", "install", "alpha") == 0
    assert main(["skills", "remove", "alpha"], cwd=roots[1]) == 0
    assert _cli(config, roots[1], "skills", "install", "alpha") == 0
    assert _cli(config, roots[2], "skills", "install", "alpha") == 0
    assert main(["skills", "remove", "alpha"], cwd=roots[2]) == 0

    code, payload, _ = _report(config, tmp_path, capsys=capsys)

    assert code == 0
    items = _items(payload)
    alpha = items[ALPHA_ID]
    assert alpha["current"] == {"project": 2, "global": 0, "total": 2}
    assert (alpha["installs"], alpha["removes"], alpha["updates"]) == (4, 2, 0)
    assert alpha["inCatalog"] is True
    assert alpha["unmanaged"] == 0
    beta = items[BETA_ID]
    assert beta["current"]["total"] == 0 and beta["installs"] == 0
    assert payload["items"][0]["id"] == ALPHA_ID
    assert str(tmp_path) not in json.dumps(payload)
    assert "\\\\" not in json.dumps(payload)


def test_unmanaged_copies_count_once_per_scope(env, tmp_path, capsys) -> None:
    source, config, roots = env
    for root in roots[:2]:
        shutil.copyfile(config, root / "skill-tools.yaml")
        shutil.copytree(source / ALPHA_DIR, root / ".claude" / "skills" / "alpha")
    (roots[1] / ".claude" / "skills" / "alpha" / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: edited\n---\n", encoding="utf-8"
    )
    assert _cli(config, roots[0], "skills", "install", BETA_ID) == 0
    assert _cli(config, roots[1], "skills", "install", BETA_ID) == 0

    code, payload, err = _report(config, tmp_path, capsys=capsys)
    assert code == 0
    assert _items(payload)[ALPHA_ID]["unmanaged"] == 2, err
    assert _items(payload)[ALPHA_ID]["current"]["total"] == 0

    code, payload, _ = _report(config, tmp_path, "--offline", capsys=capsys)
    assert code == 0
    assert ALPHA_ID not in _items(payload)
    assert _items(payload)[BETA_ID]["unmanaged"] is None
    assert _items(payload)[BETA_ID]["inCatalog"] is None


def test_offline_does_not_read_the_source(env, tmp_path, capsys) -> None:
    source, config, roots = env
    assert _cli(config, roots[0], "skills", "install", "alpha") == 0
    shutil.rmtree(source)

    code, payload, _ = _report(None, tmp_path, "--offline", capsys=capsys)
    assert code == 0
    assert list(_items(payload)) == [ALPHA_ID]
    assert payload["offline"] is True


def test_missing_scopes_and_broken_events_are_reported(env, tmp_path, capsys) -> None:
    _, config, roots = env
    assert _cli(config, roots[0], "skills", "install", "alpha") == 0
    assert _cli(config, roots[1], "skills", "install", "alpha") == 0
    shutil.rmtree(roots[1])
    with events_path().open("a", encoding="utf-8") as stream:
        stream.write("{not json\n")

    code, payload, err = _report(None, tmp_path, "--offline", capsys=capsys)

    assert code == 0
    assert _items(payload)[ALPHA_ID]["current"]["total"] == 1
    assert _items(payload)[ALPHA_ID]["installs"] == 2
    assert payload["skippedScopes"] == 1 and payload["skippedEvents"] == 1
    assert "1 ledger scope(s) not counted (1 missing)" in err
    assert "1 unreadable line(s) in events.jsonl" in err


def test_hooks_count_one_per_scope_across_agents(env, tmp_path, capsys) -> None:
    _, config, roots = env
    assert _cli(config, roots[0], "hooks", "install", "--agent", "claude,kilo", "nested_rules") == 0

    code, payload, _ = _report(config, tmp_path, "--kind", "hook", capsys=capsys)

    assert code == 0
    hooks = _items(payload)
    assert hooks["nested_rules"]["current"]["total"] == 1
    assert hooks["nested_rules"]["installs"] == 2
    assert hooks["nested_rules"]["unmanaged"] is None
    assert "repo_only" not in hooks  # not distributable
    assert ALPHA_ID not in hooks


def test_since_reinstall_adopt_and_store_are_not_counted(tmp_path, capsys) -> None:
    root = tmp_path.resolve()
    old = parse_since("2026-01-01") - 10
    for event in (
        Event("skill", "install", "x", "project", at=old, root=root),
        Event("skill", "install", "x", "project", at=parse_since("2026-02-01"), root=root),
        Event("skill", "update", "x", "global", at=parse_since("2026-02-01")),
        Event("skill", "reinstall", "x", "project", root=root),
        Event("skill", "adopt", "x", "project", root=root),
        Event("skill", "update", "x", "store"),
    ):
        append_event(event)
    events, skipped = read_events_lenient()
    assert skipped == 0

    rows = build_report("skill", CurrentCounts(), events, since=parse_since("2026-01-01"))
    assert [(r.id, r.installs, r.updates) for r in rows] == [("x", 1, 1)]

    code, payload, _ = _report(None, tmp_path, "--offline", "--since", "2026-01-01", capsys=capsys)
    assert code == 0 and payload["since"] == "2026-01-01"
    assert _items(payload)["x"]["installs"] == 1

    assert main(["projects", "report", "--offline", "--since", "Jan 1"], cwd=tmp_path) == 2


def test_sort_orders() -> None:
    current = CurrentCounts(project={"b": 2, "c": 1})
    events = [Event("skill", "install", "c", "global", at=1.0) for _ in range(3)]
    rows = build_report("skill", current, events, catalog=["a", "b", "c"])
    assert [r.id for r in sort_rows(rows)] == ["b", "c", "a"]
    assert [r.id for r in sort_rows(rows, "total")] == ["c", "b", "a"]
    assert [r.id for r in sort_rows(rows, "name")] == ["a", "b", "c"]


def test_text_output_and_empty(env, tmp_path, capsys) -> None:
    capsys.readouterr()
    assert main(["projects", "report", "--offline"], cwd=tmp_path) == 0
    assert "(no skills recorded)" in capsys.readouterr().out

    _, config, roots = env
    assert _cli(config, roots[0], "skills", "install", "alpha") == 0
    capsys.readouterr()
    assert main(["projects", "report", "--offline"], cwd=tmp_path) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split("\t")[:3] == ["id", "current", "project"]
    assert lines[1] == f"{ALPHA_ID}\t1\t1\t0\t-\t1\t0\t0\t-"


def test_list_skills_with_counts(env, tmp_path, capsys) -> None:
    _, config, roots = env
    assert _cli(config, roots[0], "skills", "install", "alpha") == 0
    assert _cli(config, roots[1], "skills", "install", "alpha") == 0
    capsys.readouterr()

    assert _cli(config, tmp_path, "skills", "list", "--with-counts") == 0
    rows = {line.split("\t")[1]: line.split("\t") for line in capsys.readouterr().out.splitlines()}
    assert rows["alpha"][-1] == "2"
    assert rows["beta"][-1] == "0"

    assert _cli(config, tmp_path, "skills", "list") == 0
    plain = capsys.readouterr().out.splitlines()
    assert all(len(line.split("\t")) == 3 for line in plain)


def test_templates_are_counted_from_the_lock(template_project, capsys) -> None:
    project = template_project
    assert project.templates("install", "plans")[0] == 0
    assert project.templates("install", "plans", "--to", "other")[0] == 0
    other = project.tmp_path / "clone"
    other.mkdir()
    shutil.copyfile(
        project.root / "skill-tools.templates.lock", other / "skill-tools.templates.lock"
    )
    assert project.run("templates", "installed", cwd=other)[0] == 0
    shutil.rmtree(project.root / ".skill-tools")

    code, payload, err = _report(
        project.config, project.tmp_path, "--kind", "template", capsys=capsys
    )
    assert code == 0 and "not counted" not in err
    plans, threads = _items(payload)["plans"], _items(payload)["threads"]
    assert plans["current"] == {"project": 2, "global": 0, "total": 2}
    assert (plans["installs"], plans["unmanaged"], plans["inCatalog"]) == (1, None, True)
    assert threads["current"]["total"] == 0

    (other / "skill-tools.templates.lock").write_text("broken: [", encoding="utf-8")
    _, payload, err = _report(
        None, project.tmp_path, "--kind", "template", "--offline", capsys=capsys
    )
    assert _items(payload)["plans"]["current"]["total"] == 1
    assert "1 unreadable" in err
