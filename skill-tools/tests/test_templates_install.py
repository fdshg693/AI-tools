"""`templates install|installed|diff|remove`."""

from __future__ import annotations

import base64
import json
import os
import shutil

import pytest

import skill_tools.install.transaction as transaction
from skill_tools.source import GitHubSource
from skill_tools.templates.lock import TEMPLATE_LOCK_NAME


def _verbs(out: str) -> dict[str, str]:
    """``{path: verb}`` of the action lines."""

    rows = [line.split("\t") for line in out.splitlines() if line.count("\t") == 2]
    return {detail: verb for verb, _, detail in rows}


def test_install_places_files_and_records_them(template_project) -> None:
    project = template_project
    code, out, err = project.templates("install", "plans", "--dry-run")
    assert code == 0
    assert _verbs(out)["plans/guides/a.md"] == "would add"
    assert list(project.root.iterdir()) == []

    code, out, _ = project.templates("install", "plans")
    assert code == 0
    assert _verbs(out) == {
        "plans (1.0.0)": "install",
        "plans/AGENTS.md": "add",
        "plans/guides/a.md": "add",
        "plans/guides/b.md": "add",
        "plans/status.md": "seed",
    }
    assert "next: link plans" in out
    assert "Add .skill-tools/ to .gitignore" in out
    assert not (project.root / "plans/template.toml").exists()
    entry = project.lock()["plans", "plans"]
    assert set(entry["managed"]) == {"guides/a.md", "guides/b.md"}
    assert set(entry["sectioned"]) == {"AGENTS.md"}
    assert set(entry["seed"]) == {"status.md"}

    assert project.templates("installed")[1] == "plans\t1.0.0\tplans\t\n"
    code, _, err = project.templates("install", "plans")
    assert code == 4
    assert "templates update plans" in err
    assert project.templates("install", "nothing")[0] == 2


def test_install_takes_over_a_manual_copy(template_project) -> None:
    project = template_project
    project.write("plans/guides/a.md", "one\r\ntwo\r\nthree\r\n")
    project.write("plans/guides/b.md", "mine\n")
    project.write("plans/status.md", "my status\n")
    project.write("plans/my-plan/00-overview.md", "plan\n")

    code, out, _ = project.templates("install", "plans")
    assert code == 4
    verbs = _verbs(out)
    assert verbs["plans/guides/a.md"] == "match"
    assert verbs["plans/guides/b.md"] == "conflict"
    assert verbs["plans/AGENTS.md"] == "add"
    assert verbs["plans/status.md"] == "keep-seed"
    assert "-mine\n+b" in out
    assert "templates update plans --to plans --theirs-all" in out
    entry = project.lock()["plans", "plans"]
    assert entry["conflicts"] == ["guides/b.md"]
    assert entry["managed"]["guides/b.md"] is None
    assert project.templates("installed")[1] == "plans\t1.0.0\tplans\tconflict: guides/b.md\n"

    code, out, _ = project.templates("update", "plans", "--theirs-all")
    assert code == 0
    assert "discarded your changes: plans/guides/b.md" in out
    assert project.read("plans/guides/b.md") == "b\n"
    assert project.read("plans/status.md") == "my status\n"
    assert project.read("plans/my-plan/00-overview.md") == "plan\n"
    assert project.lock()["plans", "plans"]["conflicts"] == []


def test_destination_is_checked(template_project) -> None:
    project = template_project
    assert project.templates("install", "plans", "--to", "../x")[0] == 2
    assert project.templates("install", "plans", "--to", ".skill-tools/x")[0] == 4
    assert project.templates("install", "plans", "--to", ".\\docs\\plans\\")[0] == 0
    assert list(project.lock()) == [("docs/plans", "plans")]
    # A second place is fine, but then a name alone is ambiguous.
    assert project.templates("install", "plans")[0] == 0
    code, _, err = project.templates("update", "plans")
    assert code == 4
    assert "--to" in err
    assert project.templates("update", "plans", "--to", "plans")[0] == 0


def test_home_and_links_are_refused(template_project, isolated_home) -> None:
    project = template_project
    code, _, err = project.templates(
        "install", "plans", "--project-dir", str(isolated_home["home"])
    )
    assert code == 2
    assert "home directory" in err

    from skill_tools.fs_links import create_dir_link

    elsewhere = project.tmp_path / "elsewhere"
    elsewhere.mkdir()
    create_dir_link(project.root / "plans", elsewhere)
    code, _, err = project.templates("install", "plans")
    assert code == 4
    assert "symlink or junction" in err
    assert os.listdir(elsewhere) == []


def test_files_managed_by_something_else_are_refused(template_project) -> None:
    project = template_project
    project.write_source("core/plans/guides/x.md", "x\n")
    assert project.templates("install", "plans")[0] == 0
    declaration = project.source / "core/other/template.toml"
    declaration.parent.mkdir()
    declaration.write_text(
        'schema = 1\nversion = "1.0.0"\ndescription = "o"\ninstall_to = "plans"\n',
        encoding="utf-8",
    )
    project.write_source("core/other/guides/A.md", "x\n")
    code, _, err = project.templates("install", "other")
    assert code == 4
    assert "already managed by the template plans" in err

    manifest_file = project.root / ".skill-tools/manifest.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    manifest["entries"].append(
        {
            "canonicalId": "s/SKILL.md",
            "bundleName": "guides",
            "target": None,
            "destination": "docs",
            "installPath": "docs/guides",
            "mode": "copy",
            "source": {"type": "local", "path": "x"},
            "files": {"SKILL.md": "0" * 64},
        }
    )
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    code, _, err = project.templates("install", "plans", "--to", "docs")
    assert code == 4
    assert "inside the managed skill" in err


def test_includes_are_installed_updated_and_removed_with_the_parent(template_project) -> None:
    project = template_project
    assert project.templates("install", "threads")[0] == 0
    child = ("threads/planning", "plans")
    assert project.lock()[child]["parent"] == "threads"
    assert "with threads" in project.templates("installed")[1]

    code, _, err = project.templates("remove", "plans")
    assert code == 4
    assert "remove threads instead" in err

    project.release("plans", "1.1.0")
    assert project.templates("update", "threads")[0] == 0
    assert project.lock()[child]["version"] == "1.1.0"
    project.release("plans", "1.2.0")
    assert project.templates("update", "plans")[0] == 0
    assert project.lock()[child]["version"] == "1.2.0"

    assert project.templates("remove", "threads")[0] == 0
    assert not (project.root / TEMPLATE_LOCK_NAME).exists()
    assert not (project.root / "threads/planning/guides").exists()
    assert (project.root / "threads/planning/AGENTS.md").exists()


def test_an_installed_child_is_adopted_after_a_manual_move(template_project) -> None:
    project = template_project
    assert project.templates("install", "plans")[0] == 0
    project.write("plans/guides/a.md", "edited\n")
    before = project.lock()["plans", "plans"]
    (project.root / "threads").mkdir()
    shutil.move(project.root / "plans", project.root / "threads/planning")

    code, out, _ = project.templates("install", "plans", "--to", "threads/planning")
    assert code == 0, out  # the edit is a known customization, not a conflict
    assert "move\tplans\tplans -> threads/planning" in out
    assert project.lock() == {
        ("threads/planning", "plans"): {**before, "installTo": "threads/planning"}
    }

    code, out, _ = project.templates("install", "threads")
    assert code == 0
    assert "adopt\tplans\tthreads/planning (now belongs to threads)" in out
    assert project.lock()["threads/planning", "plans"]["parent"] == "threads"
    assert project.read("threads/planning/guides/a.md") == "edited\n"


def test_a_leftover_file_keeps_the_old_record(template_project) -> None:
    project = template_project
    assert project.templates("install", "plans")[0] == 0
    shutil.copytree(project.root / "plans", project.root / "copy")
    assert project.templates("install", "plans", "--to", "copy")[0] == 0
    assert set(project.lock()) == {("plans", "plans"), ("copy", "plans")}


def test_remove_keeps_what_is_not_the_templates(template_project) -> None:
    project = template_project
    assert project.templates("install", "plans")[0] == 0
    project.write("plans/guides/a.md", "edited\n")
    project.write("plans/my-plan.md", "plan\n")
    shutil.rmtree(project.source)  # the source is not needed

    code, out, _ = project.templates("remove", "plans", "--dry-run")
    assert _verbs(out)["plans/guides/b.md"] == "would delete"
    assert (project.root / "plans/guides/b.md").exists()
    code, out, _ = project.templates("remove", "plans")
    assert code == 0
    files = {p.relative_to(project.root).as_posix() for p in (project.root / "plans").rglob("*.md")}
    assert files == {"plans/AGENTS.md", "plans/guides/a.md", "plans/status.md", "plans/my-plan.md"}
    assert project.templates("installed")[1] == "(no managed templates)\n"


def test_diff(template_project) -> None:
    project = template_project
    assert project.templates("diff", "plans")[0] == 4
    assert project.templates("install", "plans")[0] == 0
    assert project.templates("diff", "plans")[1] == "(no differences)\n"
    project.write("plans/guides/a.md", "one\nTWO\nthree\n")
    project.write("plans/status.md", "mine\n")

    code, out, err = project.templates("diff", "plans")
    assert code == 0
    assert "-TWO\n+two" in out
    assert "status" not in out
    assert "plans/status.md" in err
    assert "-mine\n+sample" in project.templates("diff", "plans", "plans/status.md")[1]
    assert "TWO" in project.templates("diff", "plans", "plans/guides")[1]
    assert project.templates("diff", "plans", "plans/none.md")[0] == 4


def test_an_interrupted_install_is_rolled_back_by_the_next_command(
    template_project, monkeypatch
) -> None:
    project = template_project
    real = transaction._atomic_write_bytes
    written = []

    def interrupted(path, content):
        if len(written) == 2:
            raise KeyboardInterrupt
        written.append(path)
        real(path, content)

    monkeypatch.setattr(transaction, "_atomic_write_bytes", interrupted)
    with pytest.raises(KeyboardInterrupt):
        project.templates("install", "plans")
    assert all(path.exists() for path in written)
    monkeypatch.setattr(transaction, "_atomic_write_bytes", real)

    assert project.templates("remove", "plans")[0] == 4  # recovers, then: not installed
    assert not any(path.exists() for path in written)
    assert not (project.root / TEMPLATE_LOCK_NAME).exists()


def test_github_source_installs_the_same_files(template_project, monkeypatch) -> None:
    project = template_project
    project.write_source("core/plans/{topic}/{name}.md", "placeholder\n")
    files = {
        path.relative_to(project.source).as_posix(): path.read_bytes()
        for path in project.source.rglob("*")
        if path.is_file()
    }
    ids = {f"{index:040x}": path for index, path in enumerate(files, 1)}
    requested = []

    def fake_request(self, url: str):
        requested.append(url)
        if "/commits/" in url:
            return {"sha": "a" * 40, "commit": {"tree": {"sha": "b" * 40}}}
        if "/git/trees/" in url:
            tree = [
                {"path": path, "type": "blob", "mode": "100644", "sha": sha}
                for sha, path in ids.items()
            ]
            return {"truncated": False, "tree": tree}
        content = files[ids[url.rsplit("/", 1)[1]]]
        return {"encoding": "base64", "content": base64.b64encode(content).decode()}

    monkeypatch.setattr(GitHubSource, "_request_json", fake_request)
    github = ("--source", "github", "--github-owner", "o", "--github-repo", "r")
    assert project.templates("install", "plans", *github)[0] == 0
    assert project.read("plans/{topic}/{name}.md") == "placeholder\n"
    lock = (project.root / TEMPLATE_LOCK_NAME).read_bytes()

    requested.clear()
    assert project.states(*github)["plans"]["state"] == "up-to-date"
    assert sum("/git/blobs/" in url for url in requested) == 3  # registry and declarations only
    assert project.states()["plans"]["state"] == "up-to-date"  # the local source agrees
    assert project.templates("update")[0] == 0
    assert (project.root / TEMPLATE_LOCK_NAME).read_bytes() == lock
