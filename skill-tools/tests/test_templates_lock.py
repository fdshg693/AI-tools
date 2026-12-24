"""skill-tools.templates.lock: its form, validation, and what must not change it."""

from __future__ import annotations

import copy
import json

import pytest
import yaml

from skill_tools.models import InstallError
from skill_tools.templates.lock import (
    TEMPLATE_LOCK_NAME,
    load_template_lock,
    parent_key,
    render_template_lock,
    validate_template_lock,
)

HASH = "sha256:" + "0" * 64
ENTRY = {
    "name": "plans",
    "version": "1.0.0",
    "installTo": "plans",
    "source": {"type": "local"},
    "parent": None,
    "managed": {"guides/a.md": HASH},
    "sectioned": {"AGENTS.md": None},
    "seed": {},
    "local": ["guides/a.md"],
    "conflicts": ["AGENTS.md"],
}


def _entry(**changes) -> dict:
    return {**copy.deepcopy(ENTRY), **changes}


def test_render_round_trips_in_destination_order(tmp_path) -> None:
    entries = [_entry(installTo="z"), _entry(installTo="a", name="x"), _entry(installTo="a")]
    raw = render_template_lock(entries)
    assert b"\r" not in raw
    (tmp_path / TEMPLATE_LOCK_NAME).write_bytes(raw.replace(b"\n", b"\r\n"))
    loaded = load_template_lock(tmp_path)
    assert list(loaded) == [("a", "plans"), ("a", "x"), ("z", "plans")]
    assert loaded["z", "plans"] == entries[0]
    assert load_template_lock(tmp_path / "none") == {}


@pytest.mark.parametrize(
    "changes",
    [
        {"extra": 1},
        {"version": "1.0"},
        {"installTo": "../x"},
        {"source": {"type": "local", "path": "C:/x"}},
        {"managed": {"/abs": HASH}},
        {"managed": {"guides/a.md": "abc"}},
        {"seed": {"AGENTS.md": HASH}},
        {"local": ["unknown.md"]},
    ],
)
def test_invalid_entries_are_refused(changes) -> None:
    with pytest.raises(InstallError):
        validate_template_lock({"schemaVersion": 1, "templates": [_entry(**changes)]})


def test_duplicates_and_newer_schemas_are_refused() -> None:
    with pytest.raises(InstallError, match="twice"):
        validate_template_lock({"schemaVersion": 1, "templates": [ENTRY, ENTRY]})
    with pytest.raises(InstallError, match="newer skill-tools"):
        validate_template_lock({"schemaVersion": 2, "templates": []})


def test_parent_is_the_nearest_enclosing_one() -> None:
    entries = {
        ("a", "threads"): _entry(name="threads", installTo="a"),
        ("a/b", "threads"): _entry(name="threads", installTo="a/b"),
        ("a/b/planning", "plans"): _entry(installTo="a/b/planning", parent="threads"),
        ("c", "plans"): _entry(installTo="c", parent="threads"),
    }
    assert parent_key(entries, ("a/b/planning", "plans")) == ("a/b", "threads")
    assert parent_key(entries, ("c", "plans")) is None


def test_the_source_alone_does_not_rewrite_the_lock(template_project) -> None:
    project = template_project
    assert project.templates("install", "plans")[0] == 0
    path = project.root / TEMPLATE_LOCK_NAME
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["templates"][0]["source"] == {"type": "local"}
    data["templates"][0]["source"] = {
        "type": "github",
        "owner": "o",
        "repository": "r",
        "ref": "main",
        "commit": "c" * 40,
    }
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    before = path.read_bytes()

    assert project.states()["plans"]["state"] == "up-to-date"
    code, out, _ = project.templates("update")
    assert (code, out) == (0, "unchanged\tplans\tplans (1.0.0)\n")
    assert path.read_bytes() == before


def test_a_broken_lock_stops_only_template_commands(template_project) -> None:
    project = template_project
    assert project.templates("install", "plans")[0] == 0
    project.write(TEMPLATE_LOCK_NAME, "<<<<<<< HEAD\n")

    assert project.templates("update")[0] == 4
    assert project.templates("installed")[0] == 4
    assert project.run("hooks", "installed")[0] == 0
    assert project.states()[TEMPLATE_LOCK_NAME]["state"] == "unreadable"
    assert project.run("status", "--exit-code")[0] == 5
    code, out, err = project.run("projects", "list", "--json")
    (row,) = json.loads(out)
    assert (code, row["status"], row["templates"]) == (0, "ok", None)
    assert TEMPLATE_LOCK_NAME in row["detail"]
