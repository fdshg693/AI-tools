from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from skill_tools.cli import main
from skill_tools.cli.arguments import (
    _configured_source_description,
    _manifest_source_label,
    _source_description,
)
from skill_tools.install.store import Store
from skill_tools.source import GitHubSource


def test_source_description_of_github_source_shows_the_commit() -> None:
    source = object.__new__(GitHubSource)  # the constructor would call the GitHub API
    source.owner = "Owner"
    source.repository = "Repo"
    source.ref = "main"
    source.commit_sha = "0123abc"

    assert _source_description(source) == "github Owner/Repo@0123abc"


def test_source_description_of_other_source_shows_the_root_as_is() -> None:
    assert _source_description(SimpleNamespace(root="some/./root/")) == "local some/./root/"


def test_manifest_label_resolves_a_relative_local_path(tmp_path: Path) -> None:
    label = _manifest_source_label({"type": "local", "path": "a/../b"}, tmp_path)

    assert label == f"local {(tmp_path / 'b').resolve()}"


def test_manifest_label_keeps_an_absolute_local_path_unresolved(tmp_path: Path) -> None:
    recorded = f"{tmp_path / 'x' / '..' / 'y'}/"

    label = _manifest_source_label({"type": "local", "path": recorded}, tmp_path / "root")

    assert label == f"local {tmp_path / 'x' / '..' / 'y'}"


def test_manifest_label_of_local_source_without_path(tmp_path: Path) -> None:
    label = _manifest_source_label({"type": "local"}, tmp_path)

    assert label == f"local {(tmp_path / 'None').resolve()}"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            {"type": "github", "owner": "o", "repository": "r", "ref": "dev", "commit": "c"},
            "github o/r@dev",
        ),
        ({"type": "ftp", "owner": "o", "path": "p"}, "github o/None@None"),
        ({}, "github None/None@None"),
    ],
)
def test_manifest_label_of_non_local_source(tmp_path: Path, source: dict, expected: str) -> None:
    assert _manifest_source_label(source, tmp_path) == expected


def test_configured_description_of_local_source() -> None:
    config = SimpleNamespace(source=SimpleNamespace(type="local", path="rel/../clone"))

    assert _configured_source_description(config) == "local rel/../clone"


def test_configured_description_of_github_source() -> None:
    config = SimpleNamespace(
        source=SimpleNamespace(type="github", owner="o", repository="r", ref="v1")
    )

    assert _configured_source_description(config) == "github o/r@v1"


def test_configured_description_of_local_source_without_path_asserts() -> None:
    config = SimpleNamespace(source=SimpleNamespace(type="local", path=None))

    with pytest.raises(AssertionError):
        _configured_source_description(config)


def _run_store_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entries: list, *options: str
) -> int:
    config_file = tmp_path / "skill-tools.yaml"
    config_file.write_text("store:\n  path: my-store\n", encoding="utf-8")
    monkeypatch.setattr(Store, "list_entries", lambda self: entries)
    return main(["store", "list", "--config", str(config_file), *options], cwd=tmp_path)


def _item(name: str, source: dict, links: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        store_path=f"key/digest/{name}",
        path=Path("store") / name,
        canonical_id=f"one:{name}",
        entry={"bundleName": name, "source": source},
        referrers=[
            SimpleNamespace(project_root=Path("project"), install_path=f"skills/{name}{index}")
            for index in range(links)
        ],
    )


def test_store_list_table_shows_recorded_sources_as_they_are(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entries = [
        _item("zeta", {"type": "local", "path": "a/./b/../c/"}, links=2),
        _item("alpha", {"type": "local"}, links=1),
        _item("gh", {"type": "github", "owner": "o", "repository": "r", "ref": "main"}),
        _item("odd", {"type": "ftp", "path": "p"}),
        _item("empty", {}),
    ]

    assert _run_store_list(tmp_path, monkeypatch, entries) == 0

    captured = capsys.readouterr()
    assert captured.out == (
        "store_path\tcanonical_id\tlinks\tsource\n"
        "key/digest/zeta\tone:zeta\t2\tlocal a/./b/../c/\n"
        "key/digest/alpha\tone:alpha\t1\tlocal None\n"
        "key/digest/gh\tone:gh\t0\tgithub o/r@main\n"
        "key/digest/odd\tone:odd\t0\tgithub None/None@None\n"
        "key/digest/empty\tone:empty\t0\tgithub None/None@None\n"
    )
    assert captured.err == f"store: {(tmp_path / 'my-store').resolve()}\n"


def test_store_list_without_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run_store_list(tmp_path, monkeypatch, []) == 0

    assert capsys.readouterr().out == "(no store entries)\n"


def test_store_list_json_keeps_the_recorded_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = {"type": "local", "path": "a/./b/", "extra": "kept"}

    assert _run_store_list(tmp_path, monkeypatch, [_item("alpha", source, 1)], "--json") == 0

    assert json.loads(capsys.readouterr().out) == [
        {
            "storePath": "key/digest/alpha",
            "path": str(Path("store") / "alpha"),
            "canonicalId": "one:alpha",
            "bundleName": "alpha",
            "source": source,
            "referrers": [{"projectRoot": "project", "installPath": "skills/alpha0"}],
        }
    ]
