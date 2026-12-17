"""Link installs: rollback of failed transactions and recovery of interrupted journals."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_tools.catalog import discover_bundles
from skill_tools.config import load_config
from skill_tools.fs_links import (
    create_dir_link,
    is_link_like,
    link_target,
    same_path,
)
from skill_tools.install import installer, link_install
from skill_tools.install.installer import execute_install
from skill_tools.install.plan import build_plan
from skill_tools.install.state import load_project_manifest
from skill_tools.install.transaction import recover_transaction
from skill_tools.install.store import Store
from skill_tools.install.store_links import install_links
from skill_tools.models import InstallError
from skill_tools.source import LocalSource


@pytest.fixture
def env(tmp_path: Path, make_repo, write_config):
    source_root = make_repo(tmp_path / "source")
    store_root = (tmp_path / "store").resolve()
    config_file = write_config(
        tmp_path / "skill-tools.yaml", source_root, tmp_path / "cache" / "skill-index.json"
    )
    with config_file.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {store_root.as_posix()}\n")
    config = load_config(config_file)
    source = LocalSource(source_root)
    project = tmp_path / "project"
    project.mkdir()
    return {
        "source": source,
        "bundles": {bundle.name: bundle for bundle in discover_bundles(source)},
        "config": config,
        "config_file": config_file,
        "store": Store(store_root),
        "project": project.resolve(),
        "tmp": tmp_path,
    }


def _link(env, project: Path, *names: str, overwrite: bool = False):
    bundles = tuple(env["bundles"][name] for name in names)
    plan = build_plan(project, bundles, env["config"], overwrite)
    return install_links(env["store"], env["source"], plan, project, overwrite=overwrite)


def _entries(project: Path) -> list[dict]:
    return load_project_manifest(project)["entries"]


def _skill(project: Path, name: str = "alpha") -> Path:
    return project / ".claude" / "skills" / name


def _write_journal(project: Path, operations: list[dict]) -> None:
    manifest = project / ".skill-tools" / "manifest.json"
    journal = {
        "schemaVersion": 4,
        "phase": "applying",
        "manifestBefore": manifest.read_text(encoding="utf-8") if manifest.exists() else None,
        "operations": operations,
    }
    path = project / ".skill-tools" / "transaction.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(journal), encoding="utf-8")


def test_failed_link_install_rolls_back_the_link_and_the_referrer(env, monkeypatch) -> None:
    project, store, config = env["project"], env["store"], env["config"]
    bundles = (env["bundles"]["alpha"],)
    execute_install(env["source"], build_plan(project, bundles, config, False), project)
    before = _entries(project)

    def broken_write(*_args, **_kwargs):
        raise InstallError("disk full")

    # Fail inside the project transaction only (the store also writes manifests).
    monkeypatch.setattr(link_install, "make_link_entry", broken_write)
    with pytest.raises(InstallError, match="disk full"):
        _link(env, project, "alpha", overwrite=True)
    monkeypatch.undo()

    target = _skill(project)
    assert not is_link_like(target) and (target / "SKILL.md").is_file()
    assert _entries(project) == before
    assert not (project / ".skill-tools" / "transaction.json").exists()
    assert store.list_entries()[0].referrers == ()


def test_failed_overwrite_of_a_link_restores_its_referrer(env, monkeypatch) -> None:
    project, store = env["project"], env["store"]
    (plan,) = _link(env, project, "alpha")

    def broken_write(*_args, **_kwargs):
        raise InstallError("disk full")

    # Fail inside the project transaction only (the store also writes manifests).
    monkeypatch.setattr(link_install, "make_link_entry", broken_write)
    with pytest.raises(InstallError, match="disk full"):
        _link(env, project, "alpha", overwrite=True)
    monkeypatch.undo()

    assert same_path(link_target(_skill(project)), plan.link_target)
    assert [item.install_path for item in store.list_entries()[0].referrers] == [
        ".claude/skills/alpha"
    ]


def test_failed_remove_restores_the_link(env, monkeypatch) -> None:
    project = env["project"]
    (plan,) = _link(env, project, "alpha")

    def broken_write(*_args, **_kwargs):
        raise InstallError("disk full")

    monkeypatch.setattr(installer, "write_manifest", broken_write)
    with pytest.raises(InstallError, match="disk full"):
        installer.execute_remove(project, tuple(_entries(project)))
    monkeypatch.undo()

    assert same_path(link_target(_skill(project)), plan.link_target)
    assert len(_entries(project)) == 1


def test_recovery_removes_a_link_created_before_the_manifest_was_written(env) -> None:
    project, store = env["project"], env["store"]
    (store_entry,) = store.ensure(env["source"], (env["bundles"]["alpha"],))
    link = _skill(project)
    create_dir_link(link, store_entry.path)
    _write_journal(
        project,
        [
            {
                "kind": "link",
                "target": ".claude/skills/alpha",
                "backup": None,
                "linkTarget": str(store_entry.path),
                "hadTarget": False,
                "replaced": False,
            }
        ],
    )

    recover_transaction(project)
    assert not is_link_like(link) and not link.exists()
    assert (store_entry.path / "SKILL.md").is_file()
    assert not (project / ".skill-tools" / "transaction.json").exists()


def test_recovery_restores_a_moved_directory_behind_a_link(env) -> None:
    project, store = env["project"], env["store"]
    (store_entry,) = store.ensure(env["source"], (env["bundles"]["alpha"],))
    skills = project / ".claude" / "skills"
    backup = skills / ".alpha.skill-tools-backup-x"
    backup.mkdir(parents=True)
    (backup / "SKILL.md").write_text("old\n", encoding="utf-8")
    create_dir_link(skills / "alpha", store_entry.path)
    _write_journal(
        project,
        [
            {
                "kind": "link",
                "target": ".claude/skills/alpha",
                "backup": ".claude/skills/.alpha.skill-tools-backup-x",
                "linkTarget": str(store_entry.path),
                "hadTarget": True,
                "replaced": True,
            }
        ],
    )

    recover_transaction(project)
    restored = skills / "alpha"
    assert not is_link_like(restored)
    assert (restored / "SKILL.md").read_text(encoding="utf-8") == "old\n"
    assert not backup.exists()


def test_recovery_refuses_a_link_to_somewhere_else(env) -> None:
    project, store = env["project"], env["store"]
    (store_entry,) = store.ensure(env["source"], (env["bundles"]["alpha"],))
    elsewhere = env["tmp"] / "elsewhere"
    elsewhere.mkdir()
    create_dir_link(_skill(project), elsewhere)
    _write_journal(
        project,
        [
            {
                "kind": "link",
                "target": ".claude/skills/alpha",
                "backup": None,
                "linkTarget": str(store_entry.path),
                "hadTarget": False,
                "replaced": False,
            }
        ],
    )

    with pytest.raises(InstallError, match="ambiguous"):
        recover_transaction(project)
    assert is_link_like(_skill(project))


def test_link_operations_need_journal_v4(env) -> None:
    project = env["project"]
    _write_journal(project, [{"kind": "link", "target": ".claude/skills/alpha"}])
    path = project / ".skill-tools" / "transaction.json"
    journal = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**journal, "schemaVersion": 3}), encoding="utf-8")
    with pytest.raises(InstallError, match="invalid operation"):
        recover_transaction(project)
