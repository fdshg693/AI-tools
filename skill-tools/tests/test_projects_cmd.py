"""`projects list|scan|prune|forget` read and maintain the ledger without touching projects."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

import pytest

from skill_tools.cli import main
from skill_tools.config import events_path, projects_ledger_path
from skill_tools.install.manifest import empty_manifest
from skill_tools.projects import load_ledger, touch_scope


def _make_project(root: Path) -> Path:
    state = root / ".skill-tools"
    state.mkdir(parents=True)
    manifest = empty_manifest()
    (state / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def _roots() -> list[Path | None]:
    return [entry.root for entry in load_ledger()]


@pytest.fixture
def store_config(tmp_path: Path) -> Path:
    config = tmp_path / "store-cfg.yaml"
    config.write_text(f"store:\n  path: {(tmp_path / 'store').as_posix()}\n", encoding="utf-8")
    return config


def test_list_reports_counts_and_status(tmp_path: Path, env, capsys) -> None:
    _, project, config = env
    assert main(["skills", "install", "--config", str(config), "alpha"], cwd=project) == 0
    gone = tmp_path / "gone"
    gone.mkdir()
    touch_scope(gone)
    gone.rmdir()
    empty = tmp_path / "empty"
    empty.mkdir()
    touch_scope(empty)
    broken = tmp_path / "broken"
    (broken / ".skill-tools").mkdir(parents=True)
    (broken / ".skill-tools" / "manifest.json").write_text("{", encoding="utf-8")
    touch_scope(broken)
    capsys.readouterr()

    assert main(["projects", "list", "--json"], cwd=tmp_path) == 0
    payload = {item["root"]: item for item in json.loads(capsys.readouterr().out)}
    assert payload[str(project.resolve())]["status"] == "ok"
    assert payload[str(project.resolve())]["skills"] == 1
    assert payload[str(project.resolve())]["hooks"] == 0
    assert payload[str(gone.resolve())]["status"] == "missing"
    assert payload[str(empty.resolve())]["status"] == "no-manifest"
    assert payload[str(broken.resolve())]["status"] == "unreadable"
    assert payload[str(broken.resolve())]["skills"] is None

    assert main(["projects", "list"], cwd=tmp_path) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "scope\troot\tlast_seen\tskills\thooks\ttemplates\tstatus"
    assert any(line.startswith(f"project\t{project.resolve()}\t") for line in lines)


def test_list_does_not_recover_a_pending_journal(tmp_path: Path, capsys) -> None:
    project = _make_project(tmp_path / "p")
    journal = project / ".skill-tools" / "transaction.json"
    journal.write_text("{}", encoding="utf-8")
    touch_scope(project)

    assert main(["projects", "list"], cwd=tmp_path) == 0
    assert journal.read_text(encoding="utf-8") == "{}"


def test_list_of_an_empty_ledger(tmp_path: Path, capsys) -> None:
    assert main(["projects", "list"], cwd=tmp_path) == 0
    assert "no recorded projects" in capsys.readouterr().out
    assert not projects_ledger_path().exists()


def test_scan_registers_projects_without_following_links_or_excluded_dirs(
    tmp_path: Path, store_config: Path, capsys
) -> None:
    base = tmp_path / "work"
    first = _make_project(base / "a")
    nested = _make_project(base / "a" / "sub" / "b")
    _make_project(base / "node_modules" / "pkg")
    _make_project(base / "x" / "y" / "z" / "too-deep")
    outside = _make_project(tmp_path / "outside")
    with contextlib.suppress(OSError):
        (base / "link").symlink_to(outside, target_is_directory=True)

    assert (
        main(
            ["projects", "scan", "--config", str(store_config), "--dry-run", str(base)],
            cwd=tmp_path,
        )
        == 0
    )
    assert f"would register\t{first.resolve()}" in capsys.readouterr().out
    assert _roots() == []

    assert main(["projects", "scan", "--config", str(store_config), str(base)], cwd=tmp_path) == 0
    assert sorted(map(str, _roots())) == sorted([str(first.resolve()), str(nested.resolve())])

    assert main(["projects", "scan", "--config", str(store_config), str(base)], cwd=tmp_path) == 0
    assert f"refresh\t{first.resolve()}" in capsys.readouterr().out
    assert len(_roots()) == 2
    assert not events_path().exists()


def test_scan_depth_limits_the_search(tmp_path: Path, store_config: Path) -> None:
    base = tmp_path / "work"
    _make_project(base / "a" / "b")
    assert (
        main(
            ["projects", "scan", "--config", str(store_config), "--depth", "1", str(base)],
            cwd=tmp_path,
        )
        == 0
    )
    assert _roots() == []
    assert (
        main(
            ["projects", "scan", "--config", str(store_config), "--depth", "2", str(base)],
            cwd=tmp_path,
        )
        == 0
    )
    assert _roots() == [(base / "a" / "b").resolve()]


def test_scan_skips_the_store_and_home(
    tmp_path: Path, store_config: Path, isolated_home, capsys
) -> None:
    _make_project(tmp_path / "store" / "entry")
    home = isolated_home["home"]
    _make_project(home)
    assert (
        main(["projects", "scan", "--config", str(store_config), str(tmp_path)], cwd=tmp_path) == 0
    )
    out = capsys.readouterr().out
    assert f"skip\t{home}\t(home or its ancestor; use --global)" in out
    assert _roots() == []


def test_scan_from_store_reads_referrers(tmp_path: Path, env, write_config, capsys) -> None:
    source, project, _ = env
    config = tmp_path / "link-cfg.yaml"
    write_config(config, source, tmp_path / "index.json")
    with config.open("a", encoding="utf-8") as stream:
        stream.write(f"store:\n  path: {(tmp_path / 'store').as_posix()}\n")
    assert (
        main(["skills", "install", "--config", str(config), "--mode", "link", "alpha"], cwd=project)
        == 0
    )
    assert main(["projects", "forget", str(project)], cwd=tmp_path) == 0
    assert _roots() == []

    assert main(["projects", "scan", "--config", str(config), "--from-store"], cwd=tmp_path) == 0
    assert _roots() == [project.resolve()]


def test_scan_needs_a_target(tmp_path: Path, capsys) -> None:
    assert main(["projects", "scan"], cwd=tmp_path) == 2
    assert "--from-store" in capsys.readouterr().err


def test_prune_drops_missing_and_manifestless_scopes_only(tmp_path: Path, capsys) -> None:
    keep = _make_project(tmp_path / "keep")
    gone = tmp_path / "gone"
    gone.mkdir()
    empty = tmp_path / "empty"
    empty.mkdir()
    for root in (keep, gone, empty):
        touch_scope(root)
    gone.rmdir()

    assert main(["projects", "prune", "--dry-run"], cwd=tmp_path) == 0
    assert "would forget\tproject" in capsys.readouterr().out
    assert len(_roots()) == 3

    assert main(["projects", "prune"], cwd=tmp_path) == 0
    assert _roots() == [keep.resolve()]
    assert empty.is_dir()


def test_forget_one_scope(tmp_path: Path, capsys) -> None:
    project = _make_project(tmp_path / "p")
    touch_scope(project)
    touch_scope(None)

    assert main(["projects", "forget", "p"], cwd=tmp_path) == 0
    assert _roots() == [None]
    assert (project / ".skill-tools" / "manifest.json").is_file()
    assert main(["projects", "forget", "--global"], cwd=tmp_path) == 0
    assert _roots() == []

    assert main(["projects", "forget", "p"], cwd=tmp_path) == 2
    assert "not in the projects ledger" in capsys.readouterr().err


@pytest.fixture
def env(tmp_path: Path, make_repo, make_hook_repo, hook_catalog, write_config):
    source = make_hook_repo(make_repo(tmp_path / "source"), hook_catalog)
    project = tmp_path / "project"
    project.mkdir()
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    return source, project, config
