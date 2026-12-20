"""What each managed transaction does when it fails while applying or while cleaning up.

Four operations share the commit/rollback procedure: copy install, remove, link
install, and the hooks' file transaction. Every test here runs against all of
them. Cleanup failures are injected below skill-tools (``shutil.rmtree``,
``Path.unlink``), so the tests do not depend on which module does the cleanup.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from skill_tools.catalog import discover_bundles
from skill_tools.config import IndexConfig, SkillToolsConfig, SourceConfig
from skill_tools.fs_links import is_link_like, link_target
from skill_tools.install import link_install
from skill_tools.install.installer import execute_install, execute_remove
from skill_tools.install.link_install import execute_link_install
from skill_tools.install.manifest import write_manifest
from skill_tools.install.plan import build_plan
from skill_tools.install.state import load_project_manifest, manifest_path
from skill_tools.install.store import Store
from skill_tools.install.transaction import execute_file_transaction, recover_transaction
from skill_tools.models import InstallError
from skill_tools.source import LocalSource

SKILLS = ".claude/skills"
BACKUP_MARK = ".skill-tools-backup-"


@dataclass(frozen=True)
class Route:
    """One operation over two targets, ready to run in a prepared project."""

    project: Path
    run: Callable[[], None]
    # Make the step that places (or moves) the second target raise the given error.
    break_second: Callable[[pytest.MonkeyPatch, BaseException], None]
    message: str
    journal_version: int

    @property
    def journal(self) -> Path:
        return self.project / ".skill-tools" / "transaction.json"


def _snapshot(project: Path) -> dict[str, object]:
    """Every file's bytes and every link's target, leftovers of a transaction included."""

    found: dict[str, object] = {}
    for current, dirs, files in os.walk(project):
        for name in [*dirs, *files]:
            path = Path(current) / name
            key = path.relative_to(project).as_posix()
            if is_link_like(path):
                found[key] = link_target(path)
            elif path.is_file():
                found[key] = path.read_bytes()
        dirs[:] = [name for name in dirs if not is_link_like(Path(current) / name)]
    return found


def _without_temporaries(found: dict[str, object]) -> dict[str, object]:
    """Atomic writes clean up after an OSError only; nothing refers to what others leave."""

    return {key: value for key, value in found.items() if not key.endswith(".tmp")}


def _break_rename(match: Callable[[Path, Path], bool]):
    def install(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
        original = Path.rename

        def rename(path: Path, target: Path):
            if match(path, Path(target)):
                raise error
            return original(path, target)

        monkeypatch.setattr(Path, "rename", rename)

    return install


def _break_link(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    original = link_install.create_dir_link

    def create(link, target):
        if Path(link).name == "beta":
            raise error
        return original(link, target)

    monkeypatch.setattr(link_install, "create_dir_link", create)


def _break_file_write(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    original = os.replace

    def replace_file(source, target):
        # Only the write of the new content; the rollback replaces from backups/.
        if Path(target).name == "second.json" and Path(source).suffix == ".tmp":
            raise error
        return original(source, target)

    monkeypatch.setattr(os, "replace", replace_file)


def _skill_route(kind: str, tmp_path: Path, project: Path, make_repo) -> Route:
    """alpha and beta are installed as copies with local edits; the operation replaces both."""

    source = LocalSource(make_repo(tmp_path / "source"))
    bundles = tuple(sorted(discover_bundles(source), key=lambda bundle: bundle.name))
    assert [bundle.name for bundle in bundles] == ["alpha", "beta"]
    config = SkillToolsConfig(
        source=SourceConfig(type="github"), index=IndexConfig(Path("unused.json")), destinations={}
    )
    execute_install(source, build_plan(project, bundles, config, overwrite=False), project)
    for name in ("alpha", "beta"):
        (project / SKILLS / name / "SKILL.md").write_text(f"old {name}\n", encoding="utf-8")
    plan = build_plan(project, bundles, config, overwrite=True)

    if kind == "copy":
        return Route(
            project,
            lambda: execute_install(source, plan, project),
            _break_rename(lambda path, _: path.name.startswith(".beta.skill-tools-incoming-")),
            "could not replace skill directory",
            1,
        )
    if kind == "remove":
        entries = tuple(load_project_manifest(project)["entries"])
        return Route(
            project,
            lambda: execute_remove(project, entries, force=True),
            _break_rename(lambda _, target: target.name.startswith(f".beta{BACKUP_MARK}")),
            "could not remove managed skill directory",
            1,
        )
    stored = {
        entry.canonical_id: entry
        for entry in Store((tmp_path / "store").resolve()).ensure(source, bundles)
    }
    link_plan = tuple(
        replace(
            item,
            mode="link",
            store_path=stored[item.bundle.canonical_id].store_path,
            link_target=stored[item.bundle.canonical_id].path,
        )
        for item in plan
    )
    return Route(
        project,
        lambda: execute_link_install(source.descriptor, link_plan, project),
        _break_link,
        "could not create skill link",
        4,
    )


def _file_route(project: Path) -> Route:
    for name in ("first.json", "second.json"):
        (project / name).write_text(f"old {name}\n", encoding="utf-8")
    manifest = load_project_manifest(project)
    write_manifest(manifest_path(project), manifest)
    changes = [("first.json", b"new first\n"), ("second.json", b"new second\n")]
    return Route(
        project,
        lambda: execute_file_transaction(project, changes, manifest),
        _break_file_write,
        "could not update managed hook files",
        3,
    )


@pytest.fixture(params=["copy", "remove", "link", "file"])
def route(request: pytest.FixtureRequest, tmp_path: Path, make_repo) -> Route:
    project = (tmp_path / "project").resolve()
    project.mkdir()
    if request.param == "file":
        return _file_route(project)
    return _skill_route(request.param, tmp_path, project, make_repo)


def _break_backup_cleanup(monkeypatch: pytest.MonkeyPatch, *, times: int | None) -> None:
    """Make removing a backup fail ``times`` times (None: every time)."""

    failures = 0

    def fails(path: Path) -> bool:
        nonlocal failures
        if BACKUP_MARK not in path.name and path.parent.name != "backups":
            return False
        failures += 1
        return times is None or failures <= times

    original_rmtree, original_unlink = shutil.rmtree, Path.unlink

    def rmtree(path, *args, **kwargs):
        if fails(Path(path)):
            raise OSError("injected cleanup failure")
        return original_rmtree(path, *args, **kwargs)

    def unlink(path: Path, *args, **kwargs):
        if fails(path):
            raise OSError("injected cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    monkeypatch.setattr(Path, "unlink", unlink)


def _assert_committed(route: Route, before: dict[str, object]) -> None:
    """Both targets hold the new state, and the transaction left nothing behind."""

    after = _snapshot(route.project)
    old = {key for key, value in before.items() if str(value).startswith("b'old ")}
    assert len(old) == 2
    assert all(after.get(key) != before[key] for key in old)
    assert not any(BACKUP_MARK in key or "/backups/" in key for key in after)
    assert not route.journal.exists()


def test_failure_while_applying_restores_every_target(route: Route, monkeypatch) -> None:
    before = _snapshot(route.project)
    with monkeypatch.context() as patch:
        route.break_second(patch, OSError("injected failure"))
        with pytest.raises(InstallError) as caught:
            route.run()

    assert str(caught.value) == f"{route.message}: injected failure"
    assert isinstance(caught.value.__cause__, OSError)
    assert _snapshot(route.project) == before


@pytest.mark.parametrize("error", [InstallError("as is"), ValueError("as is")], ids=type)
def test_other_errors_are_raised_unchanged_after_rollback(
    route: Route, monkeypatch, error: Exception
) -> None:
    before = _snapshot(route.project)
    with monkeypatch.context() as patch:
        route.break_second(patch, error)
        with pytest.raises(type(error)) as caught:
            route.run()

    assert caught.value is error
    assert _without_temporaries(_snapshot(route.project)) == before


def test_interrupt_leaves_the_journal_for_the_next_recovery(route: Route, monkeypatch) -> None:
    before = _snapshot(route.project)
    with monkeypatch.context() as patch:
        route.break_second(patch, KeyboardInterrupt())
        with pytest.raises(KeyboardInterrupt):
            route.run()

    journal = json.loads(route.journal.read_text(encoding="utf-8"))
    assert journal["phase"] == "applying"
    assert journal["schemaVersion"] == route.journal_version
    assert _snapshot(route.project) != before

    recover_transaction(route.project)
    assert _without_temporaries(_snapshot(route.project)) == before


def test_cleanup_failure_after_commit_keeps_the_new_state(route: Route, monkeypatch) -> None:
    before = _snapshot(route.project)
    with monkeypatch.context() as patch:
        _break_backup_cleanup(patch, times=1)
        with pytest.raises(InstallError) as caught:
            route.run()

    assert str(caught.value) == f"{route.message}: injected cleanup failure"
    _assert_committed(route, before)


def test_repeated_cleanup_failure_stops_and_can_be_finished_later(
    route: Route, monkeypatch
) -> None:
    before = _snapshot(route.project)
    with monkeypatch.context() as patch:
        _break_backup_cleanup(patch, times=None)
        with pytest.raises(InstallError) as caught:
            route.run()

    assert str(caught.value) == (
        "injected cleanup failure; transaction recovery stopped: injected cleanup failure"
    )
    assert json.loads(route.journal.read_text(encoding="utf-8"))["phase"] == "committed"

    recover_transaction(route.project)
    _assert_committed(route, before)
