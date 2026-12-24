"""`templates update`, its resolution options, and `status` / `projects` for templates."""

from __future__ import annotations

import json
import shutil

import pytest

from skill_tools.projects import load_ledger
from skill_tools.templates.lock import TEMPLATE_LOCK_NAME

A = "plans/guides/a.md"


@pytest.fixture
def project(template_project):
    assert template_project.templates("install", "plans")[0] == 0
    return template_project


def _release_a(project, version: str, text: str) -> None:
    project.release("plans", version, f"- {version} notes")
    project.write_source("core/plans/guides/a.md", text)


def test_update_takes_everything_and_keeps_what_is_the_projects(project) -> None:
    own = project.read("plans/AGENTS.md").replace("write here", "our rule\n\n## More of ours")
    project.write("plans/AGENTS.md", own)
    for name in ("one", "two"):
        project.write(f"plans/{name}/00-overview.md", name)
    project.write("plans/guides/b.md", "customized\n")
    _release_a(project, "1.1.0", "new a\n")
    project.write_source("core/plans/guides/c.md", "c\n")
    project.write_source("core/plans/new-status.md", "new sample\n")
    project.write_source("core/plans/status.md", "sample 2\n")

    code, out, _ = project.templates("update", "--dry-run")
    assert code == 0
    assert "would update\tplans\tplans (1.0.0 -> 1.1.0)" in out
    assert project.lock()["plans", "plans"]["version"] == "1.0.0"

    code, out, _ = project.templates("update")
    assert code == 0
    assert "## 1.1.0 - 2026-01-01\n\n- 1.1.0 notes" in out
    assert "## 1.0.0" not in out
    assert project.read(A) == "new a\n"
    assert project.read("plans/guides/c.md") == "c\n"
    assert project.read("plans/AGENTS.md") == own.replace("rules 1.0.0", "rules 1.1.0")
    assert project.read("plans/one/00-overview.md") == "one"
    assert "keep\tplans\tplans/guides/b.md" in out
    assert project.read("plans/guides/b.md") == "customized\n"
    # Seeds are only reported, and only once.
    assert "seed-changed\tplans\tplans/status.md" in out
    assert "new-seed\tplans\tplans/new-status.md" in out
    assert project.read("plans/status.md") == "sample\n"
    assert not (project.root / "plans/new-status.md").exists()
    out = project.templates("update")[1]
    assert out.splitlines()[0] == "unchanged\tplans\tplans (1.1.0)"
    assert "seed" not in out

    code, _, _ = project.templates("update", "--theirs", "plans/new-status.md")
    assert code == 0
    assert project.read("plans/new-status.md") == "new sample\n"


def test_upstream_deletions(project) -> None:
    for path in ("guides/a.md", "guides/b.md", "status.md"):
        (project.source / "core/plans" / path).unlink()
    project.write_source("core/plans/other.md", "o\n")
    project.write("plans/guides/b.md", "mine\n")
    project.release("plans", "1.1.0")

    code, out, _ = project.templates("update")
    assert code == 4
    assert not (project.root / A).exists()
    assert "(upstream removed this file; you have changed it)" in out
    assert "release\tplans\tplans/status.md" in out
    assert project.lock()["plans", "plans"]["conflicts"] == ["guides/b.md"]
    assert project.templates("update")[0] == 4  # still open

    assert project.templates("update", "--ours", "plans/guides/b.md")[0] == 0
    assert project.read("plans/guides/b.md") == "mine\n"
    assert set(project.lock()["plans", "plans"]["managed"]) == {"other.md"}


def test_a_conflict_leaves_one_file_and_takes_the_rest(project) -> None:
    project.write(A, "one\nmine\nthree\n")
    _release_a(project, "1.1.0", "one\ntheirs\nthree\n")
    project.write_source("core/plans/guides/b.md", "b2\n")

    code, out, _ = project.templates("update")
    assert code == 4
    assert f"conflict: {A}\n--- {A} (yours)\n+++ {A} (upstream)\n@@ -1,4 +1,4 @@" in out
    assert "-mine\n+theirs" in out
    assert project.read(A) == "one\nmine\nthree\n"
    assert project.read("plans/guides/b.md") == "b2\n"
    entry = project.lock()["plans", "plans"]
    assert (entry["version"], entry["conflicts"]) == ("1.1.0", ["guides/a.md"])
    row = project.states()["plans"]
    assert (row["state"], row["conflicts"]) == ("conflict", ["guides/a.md"])
    assert project.run("status", "--exit-code")[0] == 5

    # --ours: settled for now, and a conflict again when upstream moves on.
    assert project.templates("update", "plans", "--ours", A)[0] == 0
    assert project.states()["plans"]["state"] == "customized"
    assert project.run("status", "--exit-code")[0] == 0
    _release_a(project, "1.2.0", "one\nthird\nthree\n")
    assert project.templates("update")[0] == 4

    code, out, _ = project.templates("update", "--theirs", A.replace("/", "\\"))
    assert code == 0
    assert f"discarded your changes: {A}" in out
    assert "-mine\n+third" in out
    assert project.read(A) == "one\nthird\nthree\n"
    assert project.states()["plans"]["state"] == "up-to-date"


def test_theirs_all_only_touches_conflicts(project) -> None:
    project.write(A, "mine\n")
    project.write("plans/guides/b.md", "customized\n")
    _release_a(project, "1.1.0", "theirs\n")
    assert project.templates("update", "--theirs-all")[0] == 0
    assert project.read(A) == "theirs\n"
    assert project.read("plans/guides/b.md") == "customized\n"
    assert project.templates("update", "--theirs", "plans/guides/b.md")[0] == 0
    assert project.read("plans/guides/b.md") == "b\n"


def test_local_files_are_never_a_conflict_again(project) -> None:
    (project.root / A).unlink()
    assert project.states()["plans"]["missing"] == ["guides/a.md"]
    assert project.templates("update", "--local", A)[0] == 0
    assert project.lock()["plans", "plans"]["local"] == ["guides/a.md"]
    assert project.states()["plans"]["state"] == "up-to-date"

    _release_a(project, "1.1.0", "new\n")
    code, out, _ = project.templates("update")
    assert code == 0
    assert f"seed-changed\tplans\t{A}" in out
    assert not (project.root / A).exists()
    assert project.lock()["plans", "plans"]["local"] == ["guides/a.md"]

    assert project.templates("update", "--theirs", A)[0] == 0
    assert project.read(A) == "new\n"
    assert project.lock()["plans", "plans"]["local"] == []


def test_a_sectioned_file_without_the_boundary_is_a_conflict(project) -> None:
    project.write("plans/AGENTS.md", "all mine\n")
    project.release("plans", "1.1.0")
    code, out, _ = project.templates("update")
    assert code == 4
    assert "exactly one `## 導入先固有の運用` heading" in out
    code, out, _ = project.templates("update", "--theirs", "plans/AGENTS.md")
    assert code == 0
    assert "your own section included" in out
    assert project.read("plans/AGENTS.md").endswith("write here\n")


def test_major_is_held_back(project) -> None:
    project.release("plans", "1.1.0", "- minor notes")
    project.release("plans", "2.0.0", "- big\n\n### 導入先の作業\n\n- rewrite")
    code, out, _ = project.templates("update")
    assert code == 0
    assert "held\tplans\tplans (1.0.0 -> 2.0.0)" in out
    assert "- rewrite" in out
    assert "minor notes" not in out
    assert "rules 1.0.0" in project.read("plans/AGENTS.md")
    code, _, err = project.templates("update", "--theirs", A)
    assert code == 4
    assert "--major" in err

    code, out, _ = project.templates("update", "--major")
    assert code == 0
    assert "minor notes" in out
    assert "rules 2.0.0" in project.read("plans/AGENTS.md")


def test_older_source_and_same_version_changes(project) -> None:
    project.write_source("core/plans/guides/a.md", "work in progress\n")
    row = project.states()["plans"]
    assert (row["state"], row["detail"]) == ("outdated", "content changed")
    assert "(1.0.0, content changed)" in project.templates("update")[1]
    assert project.read(A) == "work in progress\n"

    project.release("plans", "0.9.0")
    before = (project.root / TEMPLATE_LOCK_NAME).read_bytes()
    code, out, err = project.templates("update")
    assert (code, out) == (0, "(no changes)\n")
    assert "older than the installed 1.0.0" in err
    assert (project.root / TEMPLATE_LOCK_NAME).read_bytes() == before
    row = project.states()["plans"]
    assert (row["state"], row["detail"]) == ("up-to-date", "the source has the older 0.9.0")


def test_a_kind_change_uses_what_is_known(project) -> None:
    """managed -> sectioned: an untouched file is replaced, a changed one is a conflict."""

    path = project.source / "core/plans/template.toml"
    declared = path.read_text(encoding="utf-8")
    path.write_text(
        declared.replace('["AGENTS.md"]', '["AGENTS.md", "guides/*.md"]'), encoding="utf-8"
    )
    for name in ("a", "b"):
        project.write_source(f"core/plans/guides/{name}.md", f"{name}\n\n## 導入先固有の運用\n")
    project.write("plans/guides/b.md", "mine\n")
    assert project.templates("update")[0] == 4
    entry = project.lock()["plans", "plans"]
    assert entry["conflicts"] == ["guides/b.md"]
    assert set(entry["sectioned"]) == {"AGENTS.md", "guides/a.md", "guides/b.md"}
    assert project.read(A).startswith("a\n")


def test_option_mistakes(project) -> None:
    assert project.templates("update", "--theirs", A, "--ours", A)[0] == 2
    assert project.templates("update", "--to", "plans")[0] == 2
    code, _, err = project.templates("update", "--theirs", "guides/a.md")
    assert code == 4
    assert "not a file of the templates" in err
    assert project.templates("update", "threads")[0] == 4


def test_a_vanished_template_is_reported(project) -> None:
    shutil.rmtree(project.root / "plans")
    assert project.states()["plans"]["state"] == "missing"
    _, _, err = project.templates("update")
    assert "templates remove plans" in err
    assert not (project.root / "plans").exists()

    shutil.rmtree(project.source / "core/plans")
    project.write_source(
        "core/threads/template.toml",
        'schema = 1\nversion = "1.0.0"\ndescription = "t"\ninstall_to = "threads"\n',
    )
    project.write(A, "one\ntwo\nthree\n")
    assert project.states()["plans"]["state"] == "not-in-catalog"
    assert "no longer in the source" in project.templates("update")[2]


def test_a_clone_without_local_state_is_judged_the_same(project, tmp_path) -> None:
    project.write("plans/guides/b.md", "customized\n")
    expected = project.states()
    clone = tmp_path / "clone"
    shutil.copytree(project.root, clone, ignore=shutil.ignore_patterns(".skill-tools"))
    for path in clone.rglob("*"):
        if path.is_file():  # core.autocrlf
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    shutil.copyfile(project.config, clone / "skill-tools.yaml")

    assert project.states(cwd=clone) == expected
    assert expected["plans"]["modified"] == ["guides/b.md"]
    assert project.states("--offline", cwd=clone)["plans"]["state"] == "customized"
    assert not (clone / ".skill-tools").exists()

    # The ledger treats the lock alone as something managed.
    assert project.run("projects", "forget", str(project.root))[0] == 0
    assert f"register\t{clone.resolve()}" in project.run("projects", "scan", str(tmp_path))[1]
    assert project.run("projects", "prune")[1] == "(nothing to prune)\n"
    assert clone.resolve() in [entry.root for entry in load_ledger()]
    rows = json.loads(project.run("projects", "list", "--json")[1])
    row = next(item for item in rows if item["root"] == str(clone.resolve()))
    assert (row["status"], row["skills"], row["templates"]) == ("ok", 0, 1)

    from skill_tools.cli import main

    assert main(["projects", "forget", str(project.root)], cwd=tmp_path) == 0
    project._capsys.readouterr()
    assert main(["status", "--all-projects", "--json"], cwd=tmp_path) == 0
    (scope,) = json.loads(project._capsys.readouterr().out)["scopes"]
    assert scope["templates"][0]["state"] == "customized"
    assert main(["projects", "report", "--offline"], cwd=tmp_path) == 0
    assert "not counted" not in project._capsys.readouterr().err
