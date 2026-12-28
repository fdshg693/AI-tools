"""`index build` / `index search` through the CLI."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from skill_tools.cli import main
from skill_tools.models import EmbeddingError
from skill_tools.source import GitHubSource


def test_github_search_uses_index_without_resolving_ref(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
    embedder,
) -> None:
    source = make_repo(tmp_path / "source")
    index_path = tmp_path / "index.json"
    config = tmp_path / "cfg.yaml"
    config.write_text(
        "source:\n  type: github\n  owner: owner\n  repository: repo\n  ref: main\n"
        f"index:\n  path: {index_path.as_posix()}\n",
        encoding="utf-8",
    )

    def fail_init(self, owner, repository, ref="main"):
        raise AssertionError("search must not resolve GitHub")

    local_config = write_config(tmp_path / "local.yaml", source, index_path)
    assert (
        main(["index", "build", "--config", str(local_config)], cwd=tmp_path, embedder=embedder)
        == 0
    )
    capsys.readouterr()
    raw = json.loads(index_path.read_text(encoding="utf-8"))
    raw["source"] = {
        "descriptor": {
            "type": "github",
            "owner": "owner",
            "repository": "repo",
            "ref": "main",
            "commit": "abc123",
        },
        "fingerprint": {
            "type": "github",
            "owner": "owner",
            "repository": "repo",
            "commit": "abc123",
        },
        "fingerprintKey": "key",
    }
    index_path.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(GitHubSource, "__init__", fail_init)
    (tmp_path / "unrelated").mkdir()
    assert (
        main(
            ["index", "search", "--config", str(config), "--query", "alpha", "--top", "1"],
            cwd=tmp_path / "unrelated",
            embedder=embedder,
        )
        == 0
    )
    table = capsys.readouterr().out
    assert table.splitlines()[0] == "score\tkind\tcanonical_id\tpath\tname\tsnippet"
    assert "https://github.com/owner/repo/blob/abc123/plugins/one/skills/alpha/SKILL.md" in table


def test_search_reports_a_missing_index_with_or_without_an_api_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
    embedder,
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "missing.json")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    assert main(["index", "search", "--config", str(config), "--query", "alpha"]) == 2
    assert "not found" in capsys.readouterr().err
    assert (
        main(["index", "search", "--config", str(config), "--query", "alpha"], embedder=embedder)
        == 2
    )
    assert "not found" in capsys.readouterr().err


def test_fingerprint_mismatch_is_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, embedder
) -> None:
    source = make_repo(tmp_path / "source")
    other = make_repo(tmp_path / "other")
    index_path = tmp_path / "index.json"
    built = write_config(tmp_path / "built.yaml", source, index_path)
    used = write_config(tmp_path / "used.yaml", other, index_path)
    assert main(["index", "build", "--config", str(built)], embedder=embedder) == 0
    capsys.readouterr()
    assert (
        main(["index", "search", "--config", str(used), "--query", "alpha"], embedder=embedder) == 2
    )
    assert "another source" in capsys.readouterr().err


def counting_embedder(unit_vector, calls: list[list[str]]):
    def _embedder(texts):
        batch = list(texts)
        calls.append(batch)
        return [unit_vector(1.0) for _ in batch]

    return _embedder


def test_build_index_skips_a_fresh_index_unless_forced(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
    unit_vector,
) -> None:
    source = make_repo(tmp_path / "source")
    index_path = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index_path)
    calls: list[list[str]] = []
    embedder = counting_embedder(unit_vector, calls)

    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    first = capsys.readouterr().out
    assert "embedded: 5, reused: 0" in first
    assert len(calls) == 1

    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    skipped = capsys.readouterr().out
    assert "Index is up to date" in skipped
    assert "--force" in skipped
    assert len(calls) == 1

    assert (
        main(
            ["index", "build", "--config", str(config), "--force"], cwd=tmp_path, embedder=embedder
        )
        == 0
    )
    forced = capsys.readouterr().out
    assert "embedded: 0, reused: 5" in forced
    assert len(calls) == 1


def test_build_index_max_age_days_zero_always_rebuilds(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
    embedder,
) -> None:
    source = make_repo(tmp_path / "source")
    index_path = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index_path)
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    first_built_at = json.loads(index_path.read_text(encoding="utf-8"))["builtAt"]
    capsys.readouterr()

    assert (
        main(
            ["index", "build", "--config", str(config), "--max-age-days", "0"],
            cwd=tmp_path,
            embedder=embedder,
        )
        == 0
    )
    assert "Wrote" in capsys.readouterr().out
    assert json.loads(index_path.read_text(encoding="utf-8"))["builtAt"] >= first_built_at


def test_build_index_rebuilds_a_stale_index(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    make_repo,
    write_config,
    embedder,
) -> None:
    source = make_repo(tmp_path / "source")
    index_path = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index_path)
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()

    raw = json.loads(index_path.read_text(encoding="utf-8"))
    raw["builtAt"] = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    index_path.write_text(json.dumps(raw), encoding="utf-8")

    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    assert "embedded: 0, reused: 5" in capsys.readouterr().out


def test_search_tolerates_an_unrelated_fingerprint_change(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, embedder
) -> None:
    source = make_repo(tmp_path / "source")
    index_path = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index_path)
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()

    (source / "unrelated.md").write_text("an unrelated change\n", encoding="utf-8")
    assert (
        main(["index", "search", "--config", str(config), "--query", "alpha"], embedder=embedder)
        == 0
    )
    captured = capsys.readouterr()
    assert "alpha" in captured.out
    assert "another source" not in captured.err


def test_search_warns_about_a_stale_index(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, embedder
) -> None:
    source = make_repo(tmp_path / "source")
    index_path = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index_path)
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()

    raw = json.loads(index_path.read_text(encoding="utf-8"))
    raw["builtAt"] = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    index_path.write_text(json.dumps(raw), encoding="utf-8")
    assert (
        main(["index", "search", "--config", str(config), "--query", "alpha"], embedder=embedder)
        == 0
    )
    assert "30 days old" in capsys.readouterr().err

    del raw["builtAt"]
    index_path.write_text(json.dumps(raw), encoding="utf-8")
    assert (
        main(["index", "search", "--config", str(config), "--query", "alpha"], embedder=embedder)
        == 0
    )
    assert "no known build time" in capsys.readouterr().err


def test_body_change_rebuilds_fresh_lexical_index_without_reembedding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, unit_vector
) -> None:
    source = make_repo(tmp_path / "source")
    index_path = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index_path)
    calls: list[list[str]] = []
    embedder = counting_embedder(unit_vector, calls)
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()
    calls.clear()

    skill = source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md"
    skill.write_text(
        "---\nname: alpha\ndescription: Description for alpha\n---\n\n"
        "Use the prismatic-lockfile recovery protocol.\n",
        encoding="utf-8",
    )

    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    built = capsys.readouterr()
    assert "Wrote" in built.out
    assert "embedded: 0, reused: 5" in built.out
    assert calls == []
    assert (
        main(
            ["index", "search", "--config", str(config), "--query", "prismatic-lockfile", "--json"],
            cwd=tmp_path,
            embedder=embedder,
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)[0]
    assert result["canonicalId"] == "plugins/one/skills/alpha/SKILL.md"
    assert "prismatic-lockfile" in result["snippet"]


def test_metadata_change_rebuilds_fresh_index_and_reembeds_only_changed_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, unit_vector
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    calls: list[list[str]] = []
    embedder = counting_embedder(unit_vector, calls)
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()
    calls.clear()

    skill = source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md"
    skill.write_text(
        "---\nname: alpha\ndescription: Updated metadata\n---\n\n# unchanged body\n",
        encoding="utf-8",
    )

    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0

    assert "embedded: 1, reused: 4" in capsys.readouterr().out
    assert len(calls) == 1
    assert calls[0] == ["name: alpha\ndescription: Updated metadata"]


def test_search_text_and_json_include_identity_and_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, embedder
) -> None:
    source = make_repo(tmp_path / "source")
    skill = source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md"
    skill.write_text(
        "---\nname: alpha\ndescription: Description for alpha\n---\n\n"
        "Run the iridescent-bundle verifier.\n",
        encoding="utf-8",
    )
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()

    assert (
        main(
            ["index", "search", "--config", str(config), "--query", "iridescent-bundle", "--json"],
            embedder=embedder,
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)[0]
    assert payload["canonicalId"] == "plugins/one/skills/alpha/SKILL.md"
    assert "iridescent-bundle" in payload["snippet"]

    assert (
        main(
            ["index", "search", "--config", str(config), "--query", "iridescent-bundle"],
            embedder=embedder,
        )
        == 0
    )
    table = capsys.readouterr().out
    assert table.splitlines()[0] == "score\tkind\tcanonical_id\tpath\tname\tsnippet"
    assert "plugins/one/skills/alpha/SKILL.md" in table
    assert "iridescent-bundle" in table


def test_search_warns_when_results_are_missing_from_the_source_catalog(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, embedder
) -> None:
    source = make_repo(tmp_path / "source")
    index_path = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index_path)
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()

    search_json = ["index", "search", "--config", str(config), "--query", "alpha", "--json"]
    assert main(search_json, embedder=embedder) == 0
    captured = capsys.readouterr()
    assert "out of sync" not in captured.err
    assert all(item["inSourceCatalog"] is True for item in json.loads(captured.out))

    # A fresh index whose IDs no longer exist: age alone would not warn.
    old = source / "plugins" / "one" / "skills" / "alpha"
    old.rename(source / "plugins" / "one" / "skills" / "alpha-moved")
    assert main(search_json, embedder=embedder) == 0
    captured = capsys.readouterr()
    items = json.loads(captured.out)
    ids = [item["canonicalId"] for item in items]
    moved = "plugins/one/skills/alpha/SKILL.md"
    assert moved in ids
    assert {item["canonicalId"]: item["inSourceCatalog"] for item in items}[moved] is False
    assert sum(1 for item in items if item["inSourceCatalog"] is False) == 1
    assert (
        f"warning: 1 of {len(ids)} result(s) are not in the source's current catalog "
        f"(the index is out of sync with the source): skill {moved}; run `skill-tools index build`"
    ) in captured.err

    # The table output keeps its columns; the IDs go to stderr only.
    assert (
        main(["index", "search", "--config", str(config), "--query", "alpha"], embedder=embedder)
        == 0
    )
    captured = capsys.readouterr()
    assert captured.out.splitlines()[0] == "score\tkind\tcanonical_id\tpath\tname\tsnippet"
    assert f"source): skill {moved};" in captured.err


def test_unknown_result_warning_lists_only_the_first_ids(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from skill_tools.cli.index_cmd import _warn_about_unknown_results

    results = [
        SimpleNamespace(kind="skill", canonical_id=f"p/s{number}/SKILL.md") for number in range(8)
    ]
    _warn_about_unknown_results(results, [False] * 7 + [True])
    message = capsys.readouterr().err
    assert "7 of 8 result(s)" in message
    assert "p/s4/SKILL.md, and 2 more;" in message
    assert "p/s5/SKILL.md" not in message

    _warn_about_unknown_results(results, [None] * 8)
    assert capsys.readouterr().err == ""


@pytest.fixture
def mixed(tmp_path: Path, capsys, make_repo, make_hook_repo, write_config, embedder):
    """An index of 2 skills, 1 hook, and 3 tools, and a ``--json`` search over it."""

    source = make_hook_repo(make_repo(tmp_path / "source"))
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    assert (
        "Wrote 6 entries (skills: 2, hooks: 1, tools: 3, templates: 0)" in capsys.readouterr().out
    )

    def search(*extra: str, query: str = "alpha"):
        argv = ["index", "search", "--config", str(config), "--query", query, "--json", *extra]
        assert main(argv, embedder=embedder) == 0
        captured = capsys.readouterr()
        return json.loads(captured.out), captured.err

    return SimpleNamespace(source=source, config=config, search=search)


def test_search_covers_every_kind_with_its_own_fields(mixed) -> None:
    items, err = mixed.search()
    assert err == ""
    assert len(items) == 6
    assert all(item["inSourceCatalog"] is True for item in items)
    by_id = {(item["kind"], item["canonicalId"]): item for item in items}

    skill = by_id[("skill", "plugins/one/skills/alpha/SKILL.md")]
    assert (skill["tool"], skill["status"]) == ("Claude Code", {"key": "unset"})
    assert "agents" not in skill and "install" not in skill

    hook = by_id[("hook", "nested_rules")]
    assert hook["agents"] == ["claude", "kilo"]
    assert "install" not in hook

    tool = by_id[("tool", "alpha-tool")]
    assert tool["install"] == "uv tool install --editable tools/alpha-tool"
    assert "agents" not in tool
    for item in (hook, tool):
        assert (item["tool"], item["plugin"], item["status"]) == (None, None, None)


def test_search_kind_is_repeatable_and_validated(mixed, capsys) -> None:
    assert {item["kind"] for item in mixed.search("--kind", "skill")[0]} == {"skill"}
    both, _ = mixed.search("--kind", "hook", "--kind", "tool")
    assert [item["kind"] for item in both].count("tool") == 3
    assert {item["kind"] for item in both} == {"hook", "tool"}
    assert main(["index", "search", "--query", "alpha", "--kind", "workflow"]) == 2
    assert "argument --kind" in capsys.readouterr().err


def test_an_unreadable_catalog_leaves_only_its_kind_unchecked(mixed, tmp_path: Path) -> None:
    (mixed.source / "tools" / "beta-tool").rename(tmp_path / "beta-tool")
    items, err = mixed.search()
    flags = {(item["kind"], item["inSourceCatalog"]) for item in items}
    assert flags == {("skill", True), ("hook", True), ("tool", None)}
    assert "could not check tool results" in err

    # A catalog no result needs is not read.
    assert mixed.search("--kind", "skill")[1] == ""


def test_a_hook_no_longer_distributed_is_reported_as_unknown(
    mixed, hook_catalog: dict, make_hook_repo
) -> None:
    catalog = json.loads(json.dumps(hook_catalog))
    catalog["hooks"][0]["distributable"] = False
    make_hook_repo(mixed.source, catalog)
    items, err = mixed.search("--kind", "hook")
    assert [(item["canonicalId"], item["inSourceCatalog"]) for item in items] == [
        ("nested_rules", False)
    ]
    assert "source): hook nested_rules;" in err


def test_build_index_rebuilds_when_only_an_install_command_changed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, embedder
) -> None:
    source = make_repo(tmp_path / "source")
    index_path = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index_path)
    build = ["index", "build", "--config", str(config)]
    assert main(build, cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()

    registry = source / "registry" / "repo-tools.yaml"
    registry.write_text(
        registry.read_text(encoding="utf-8").replace(
            "uv tool install --editable tools/beta-tool", "pnpm add -g tools/beta-tool"
        ),
        encoding="utf-8",
    )
    assert main(build, cwd=tmp_path, embedder=embedder) == 0
    assert "embedded: 0, reused: 5" in capsys.readouterr().out
    rows = json.loads(index_path.read_text(encoding="utf-8"))["entries"]
    installs = {row["canonicalId"]: row["install"] for row in rows if row["kind"] == "tool"}
    assert installs["beta-tool"] == "pnpm add -g tools/beta-tool"


def test_build_index_warns_and_drops_an_unreadable_kind(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, embedder
) -> None:
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    build = ["index", "build", "--config", str(config)]
    assert main(build, cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()

    # What an uninitialized submodule looks like: the registered path has no files.
    (source / "tools" / "beta-tool").rename(tmp_path / "beta-tool")
    assert main(build, cwd=tmp_path, embedder=embedder) == 0
    captured = capsys.readouterr()
    assert "(skills: 2, hooks: 0, tools: 0, templates: 0)" in captured.out
    assert "warning: tools are left out of the index" in captured.err
    assert "tools/beta-tool" in captured.err
    assert "skill-tools index build" in captured.err

    # Still warned about while the index is otherwise up to date.
    assert main(build, cwd=tmp_path, embedder=embedder) == 0
    captured = capsys.readouterr()
    assert "Index is up to date" in captured.out
    assert "warning: tools are left out" in captured.err

    (tmp_path / "beta-tool").rename(source / "tools" / "beta-tool")
    assert main(build, cwd=tmp_path, embedder=embedder) == 0
    assert "tools: 3" in capsys.readouterr().out


def test_search_with_an_old_schema_points_to_index_build(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], make_repo, write_config, embedder
) -> None:
    source = make_repo(tmp_path / "source")
    index_path = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index_path)
    index_path.write_text(json.dumps({"schemaVersion": 2, "skills": []}), encoding="utf-8")
    assert (
        main(["index", "search", "--config", str(config), "--query", "alpha"], embedder=embedder)
        == 2
    )
    assert "skill-tools index build" in capsys.readouterr().err
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0


@pytest.fixture
def built(tmp_path: Path, capsys, make_repo, write_config, embedder):
    """A built index and a ``--json`` search over it that uses the real API client."""

    config = write_config(
        tmp_path / "cfg.yaml", make_repo(tmp_path / "source"), tmp_path / "index.json"
    )
    assert main(["index", "build", "--config", str(config)], cwd=tmp_path, embedder=embedder) == 0
    capsys.readouterr()

    def search():
        argv = ["index", "search", "--config", str(config), "--query", "alpha", "--json"]
        assert main(argv) == 0
        captured = capsys.readouterr()
        return json.loads(captured.out), captured.err

    return SimpleNamespace(config=config, index=tmp_path / "index.json", search=search)


def test_search_without_an_api_key_uses_words_only(built, monkeypatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    items, err = built.search()
    assert items[0]["name"] == "alpha"
    assert {item["method"] for item in items} == {"lexical"}
    assert err.count("\n") == 1
    assert "words only" in err and "OPENROUTER_API_KEY is not set" in err


def test_search_falls_back_to_words_when_the_api_fails(built, monkeypatch) -> None:
    timeouts = []

    def unreachable(request, timeout):
        timeouts.append(timeout)
        raise OSError("network is\nunreachable")

    monkeypatch.setenv("OPENROUTER_API_KEY", "secret")
    monkeypatch.setattr("skill_tools.index.search.fetch_embeddings", _with_urlopen(unreachable))
    items, err = built.search()
    assert items[0]["name"] == "alpha"
    assert {item["method"] for item in items} == {"lexical"}
    assert err.count("\n") == 1
    assert "network is unreachable" in err
    assert timeouts == [10]


def _with_urlopen(urlopen):
    from skill_tools.index.embedding import fetch_embeddings

    return lambda texts, **options: fetch_embeddings(texts, urlopen=urlopen, **options)


def test_search_says_when_the_index_has_no_embeddings(built, monkeypatch) -> None:
    index = json.loads(built.index.read_text(encoding="utf-8"))
    index["schemaVersion"] = 4
    for row in index["entries"]:
        row["embedding"] = None
    built.index.write_text(json.dumps(index), encoding="utf-8")

    def fail(*args, **kwargs):
        raise AssertionError("nothing to compare the query with")

    monkeypatch.setenv("OPENROUTER_API_KEY", "secret")
    monkeypatch.setattr("skill_tools.index.search.fetch_embeddings", fail)
    items, err = built.search()
    assert {item["method"] for item in items} == {"lexical"}
    assert "the index has no embeddings" in err and "index build" in err


def _rows(index: Path) -> dict[str, list[float] | None]:
    data = json.loads(index.read_text(encoding="utf-8"))
    assert data["schemaVersion"] == 4
    return {row["name"]: row["embedding"] for row in data["entries"]}


def test_build_without_an_api_key_then_with_one(
    tmp_path: Path, capsys, monkeypatch, make_repo, write_config, unit_vector
) -> None:
    index = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", make_repo(tmp_path / "source"), index)
    build = ["index", "build", "--config", str(config)]
    monkeypatch.setenv("OPENROUTER_API_KEY", "")

    assert main(build, cwd=tmp_path) == 0
    captured = capsys.readouterr()
    assert "embedded: 0, reused: 0" in captured.out
    assert captured.err.count("warning:") == 1
    assert "5 of 5 entries have no embedding" in captured.err
    assert set(_rows(index).values()) == {None}

    # Still without a key there is nothing to add.
    assert main(build, cwd=tmp_path) == 0
    captured = capsys.readouterr()
    assert "Index is up to date" in captured.out
    assert "5 of 5 entries have no embedding" in captured.err

    # With a key, the fresh index is rebuilt to add the vectors.
    calls: list[list[str]] = []
    embedder = counting_embedder(unit_vector, calls)
    assert main(build, cwd=tmp_path, embedder=embedder) == 0
    captured = capsys.readouterr()
    assert "embedded: 5, reused: 0" in captured.out
    assert "no embedding" not in captured.err
    assert None not in _rows(index).values()


def test_build_without_an_api_key_keeps_the_vectors_it_can_reuse(
    tmp_path: Path, capsys, monkeypatch, make_repo, write_config, embedder
) -> None:
    source = make_repo(tmp_path / "source")
    index = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index)
    build = ["index", "build", "--config", str(config)]
    assert main(build, cwd=tmp_path, embedder=embedder) == 0
    data = json.loads(index.read_text(encoding="utf-8"))
    index.write_text(json.dumps(dict(data, schemaVersion=3)), encoding="utf-8")
    capsys.readouterr()

    skill = source / "plugins" / "one" / "skills" / "alpha" / "SKILL.md"
    skill.write_text("---\nname: alpha\ndescription: Updated\n---\n", encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    assert main(build, cwd=tmp_path) == 0
    captured = capsys.readouterr()
    assert "embedded: 0, reused: 4" in captured.out
    assert "1 of 5 entries have no embedding" in captured.err
    assert [name for name, vector in _rows(index).items() if vector is None] == ["alpha"]


def test_build_keeps_the_index_when_the_api_fails(
    tmp_path: Path, capsys, monkeypatch, make_repo, write_config
) -> None:
    index = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", make_repo(tmp_path / "source"), index)
    build = ["index", "build", "--config", str(config)]
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    assert main(build, cwd=tmp_path) == 0
    before = index.read_bytes()

    def fail(texts, *, api_key):
        raise EmbeddingError("the API is down")

    monkeypatch.setenv("OPENROUTER_API_KEY", "secret")
    monkeypatch.setattr("skill_tools.index.embedding.fetch_embeddings_batched", fail)
    assert main(build, cwd=tmp_path) == 1
    assert "the API is down" in capsys.readouterr().err
    assert index.read_bytes() == before
