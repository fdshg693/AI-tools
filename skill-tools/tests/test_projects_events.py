from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_tools.config import events_path
from skill_tools.projects import (
    Event,
    EventsError,
    append_event,
    read_events,
    record_event,
    source_label,
)


@pytest.fixture
def state_home(isolated_home) -> Path:
    return isolated_home["state"].parent


def skill_event(project: Path, **overrides) -> Event:
    values = dict(
        kind="skill",
        operation="install",
        id="plugins/one/alpha",
        scope="project",
        root=project,
        mode="copy",
        source="local",
    )
    values.update(overrides)
    return Event(**values)


def test_events_live_in_the_state_directory(state_home: Path) -> None:
    assert events_path() == state_home / "events.jsonl"


def test_missing_record_is_empty(state_home: Path) -> None:
    assert read_events() == ()


def test_append_and_read_round_trip(state_home: Path, tmp_path: Path) -> None:
    first = append_event(skill_event(tmp_path))
    second = append_event(
        Event(
            kind="hook",
            operation="remove",
            id="nested_rules",
            agent="claude",
            scope="global",
            at=5.0,
        )
    )

    assert first.at > 0
    assert first.root == tmp_path.resolve()
    assert read_events() == (first, second)
    lines = (state_home / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[1]) == {
        "schemaVersion": 1,
        "at": 5.0,
        "kind": "hook",
        "operation": "remove",
        "id": "nested_rules",
        "scope": "global",
        "agent": "claude",
    }


def test_appends_never_rewrite_earlier_lines(state_home: Path, tmp_path: Path) -> None:
    append_event(skill_event(tmp_path, at=1.0))
    before = (state_home / "events.jsonl").read_bytes()
    append_event(skill_event(tmp_path, at=2.0, operation="update"))

    assert (state_home / "events.jsonl").read_bytes().startswith(before)


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "plugin"},
        {"operation": "delete"},
        {"scope": "home"},
        {"id": ""},
        {"root": None},  # project scope needs a root
        {"scope": "store"},  # ...and only the project scope has one
        {"mode": "move"},
        {"agent": "claude"},  # agents belong to hooks
    ],
)
def test_invalid_events_are_refused(state_home: Path, tmp_path: Path, overrides) -> None:
    with pytest.raises(EventsError):
        append_event(skill_event(tmp_path, **overrides))
    assert not (state_home / "events.jsonl").exists()


def test_templates_have_a_version_but_no_mode_or_agent(state_home: Path) -> None:
    event = append_event(Event("template", "update", "plans", "global", at=1.0, version="1.1.0"))
    assert read_events() == (event,)
    for overrides in ({"mode": "copy"}, {"agent": "claude"}, {"version": ""}):
        with pytest.raises(EventsError):
            append_event(Event("template", "update", "plans", "global", at=1.0, **overrides))
    with pytest.raises(EventsError):
        append_event(Event("hook", "update", "h", "global", agent="claude", version="1.0.0"))


def test_unfinished_last_line_is_skipped(state_home: Path, tmp_path: Path) -> None:
    kept = append_event(skill_event(tmp_path))
    with (state_home / "events.jsonl").open("a", encoding="utf-8") as stream:
        stream.write('{"schemaVersion": 1, "at"')

    assert read_events() == (kept,)


@pytest.mark.parametrize(
    "line",
    [
        "not json",
        json.dumps({"schemaVersion": 2, "at": 1.0}),
        json.dumps(
            {
                "schemaVersion": 1,
                "at": 1.0,
                "kind": "skill",
                "operation": "install",
                "id": "x",
                "scope": "global",
                "unknown": 1,
            }
        ),
    ],
)
def test_unusable_complete_line_raises(state_home: Path, line: str) -> None:
    state_home.mkdir(parents=True, exist_ok=True)
    (state_home / "events.jsonl").write_text(line + "\n", encoding="utf-8")

    with pytest.raises(EventsError, match="line 1"):
        read_events()


def test_record_event_warns_instead_of_raising(state_home: Path, tmp_path: Path) -> None:
    state_home.mkdir(parents=True, exist_ok=True)
    (state_home / "events.jsonl").mkdir()  # cannot be opened as a file

    warning = record_event(skill_event(tmp_path))

    assert warning is not None and warning.startswith("warning:")


_APPEND_MANY = """
import sys
from pathlib import Path
from skill_tools.projects import Event, append_event

path, project, count = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
for index in range(count):
    append_event(
        Event(kind="skill", operation="install", id=f"plugins/one/s{index}", scope="project",
              root=project, mode="copy", source="local"),
        path=path,
    )
"""


def test_concurrent_appends_keep_every_line(state_home: Path, tmp_path: Path) -> None:
    import subprocess
    import sys

    path = events_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-c", _APPEND_MANY, str(path), str(tmp_path), "50"]
    processes = [subprocess.Popen(command) for _ in range(4)]
    assert [process.wait(timeout=60) for process in processes] == [0, 0, 0, 0]

    assert len(read_events(path=path)) == 200


def test_a_held_lock_only_warns_and_records_nothing(
    state_home: Path, tmp_path: Path, monkeypatch
) -> None:
    from skill_tools.projects import events as events_module

    monkeypatch.setattr(events_module, "LOCK_TIMEOUT_SECONDS", 0.1)
    path = events_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(events_module, "_try_lock", lambda lock_file: False)

    warning = record_event(skill_event(tmp_path))

    assert warning is not None and "locked by another process" in warning
    assert not path.exists()


def test_source_label_never_records_a_local_path() -> None:
    assert source_label({"type": "local", "path": "C:/src/ai"}) == "local"
    assert source_label({"type": "github", "owner": "o", "repository": "r", "ref": "main"}) == "o/r"
    assert source_label(None) is None
