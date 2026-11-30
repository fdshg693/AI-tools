from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from skill_tools.config import projects_ledger_path
from skill_tools.models import ConfigError
from skill_tools.projects import (
    GLOBAL_SCOPE,
    PROJECT_SCOPE,
    LedgerError,
    forget_scopes,
    load_ledger,
    record_scope,
    touch_scope,
)


@pytest.fixture
def state_home(isolated_home) -> Path:
    return isolated_home["state"].parent


def test_ledger_lives_in_the_state_directory(state_home: Path) -> None:
    assert projects_ledger_path() == state_home / "projects.json"


def test_missing_ledger_is_empty(state_home: Path) -> None:
    assert load_ledger() == ()


def test_touch_registers_project_and_global(state_home: Path, tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()

    touch_scope(project, now=10.0)
    touch_scope(None, now=11.0)

    entries = load_ledger()
    assert [(e.scope, e.root) for e in entries] == [
        (PROJECT_SCOPE, project.resolve()),
        (GLOBAL_SCOPE, None),
    ]
    raw = json.loads((state_home / "projects.json").read_text(encoding="utf-8"))
    assert raw["schemaVersion"] == 1
    assert raw["scopes"][1] == {"scope": "global", "firstSeenAt": 11.0, "lastSeenAt": 11.0}


def test_touch_refreshes_last_seen_and_keeps_first_seen(state_home: Path, tmp_path: Path) -> None:
    touch_scope(tmp_path, now=10.0)
    touch_scope(tmp_path, now=20.0)
    touch_scope(tmp_path, now=15.0)  # an older clock never moves lastSeenAt back

    (entry,) = load_ledger()
    assert (entry.first_seen_at, entry.last_seen_at) == (10.0, 20.0)


@pytest.mark.skipif(os.name != "nt", reason="case-insensitive paths are a Windows rule")
def test_windows_paths_differing_in_case_are_one_project(state_home: Path, tmp_path: Path) -> None:
    project = tmp_path / "Proj"
    project.mkdir()
    touch_scope(project, now=1.0)
    touch_scope(Path(str(project).swapcase()), now=2.0)

    assert len(load_ledger()) == 1


def test_forget_removes_only_named_scopes(state_home: Path, tmp_path: Path) -> None:
    keep, drop = tmp_path / "keep", tmp_path / "drop"
    touch_scope(keep, now=1.0)
    touch_scope(drop, now=1.0)
    touch_scope(None, now=1.0)

    removed = forget_scopes([drop, None])

    assert {e.root for e in removed} == {drop.resolve(), None}
    assert [e.root for e in load_ledger()] == [keep.resolve()]
    assert forget_scopes([drop]) == ()


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        json.dumps({"schemaVersion": 2, "scopes": []}),
        json.dumps({"schemaVersion": 1, "scopes": [{"scope": "project", "root": "rel"}]}),
        json.dumps({"schemaVersion": 1, "scopes": [{"scope": "other"}]}),
    ],
)
def test_unusable_ledger_raises_a_config_error(state_home: Path, content: str) -> None:
    state_home.mkdir(parents=True, exist_ok=True)
    (state_home / "projects.json").write_text(content, encoding="utf-8")

    with pytest.raises(LedgerError) as excinfo:
        load_ledger()
    assert isinstance(excinfo.value, ConfigError)  # projects commands exit with 2


def test_record_scope_warns_and_leaves_an_unusable_ledger_alone(
    state_home: Path, tmp_path: Path
) -> None:
    state_home.mkdir(parents=True, exist_ok=True)
    ledger = state_home / "projects.json"
    newer = json.dumps({"schemaVersion": 2, "scopes": [], "extra": True})
    ledger.write_text(newer, encoding="utf-8")

    warning = record_scope(tmp_path)

    assert warning is not None and warning.startswith("warning:")
    assert ledger.read_text(encoding="utf-8") == newer


def test_record_scope_returns_none_on_success(state_home: Path, tmp_path: Path) -> None:
    assert record_scope(tmp_path) is None
    assert len(load_ledger()) == 1


def test_lock_file_sits_beside_the_ledger(state_home: Path, tmp_path: Path) -> None:
    touch_scope(tmp_path)

    assert (state_home / "projects.lock").is_file()
    assert not (state_home / ".skill-tools").exists()
