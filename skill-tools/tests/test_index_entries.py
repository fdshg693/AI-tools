"""Turning the skill, hook, and tool catalogs into common index entries."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from skill_tools.index import (
    build_embedding_text,
    collect_entries,
    index_entries_match,
    make_index,
    validate_index,
)
from skill_tools.models import CatalogError, IndexError
from skill_tools.source import LocalSource


@pytest.fixture
def repo(tmp_path: Path, make_repo, make_hook_repo) -> Path:
    return make_hook_repo(make_repo(tmp_path / "source"))


def _by_id(entries) -> dict:
    return {(entry.kind, entry.canonical_id): entry for entry in entries}


def test_every_kind_becomes_an_entry_with_its_install_id(repo: Path) -> None:
    entries, skipped = collect_entries(LocalSource(repo))
    assert skipped == ()
    assert list(_by_id(entries)) == [
        ("skill", "plugins/one/skills/alpha/SKILL.md"),
        ("skill", "plugins/two/beta/SKILL.md"),
        ("hook", "nested_rules"),  # repo_only is not distributable
        ("tool", "alpha-tool"),
        ("tool", "beta-tool"),
        ("tool", "gamma-tool"),
    ]


def test_hook_entry_shows_the_source_path_and_searches_agents_and_tools(
    repo: Path, hook_catalog: dict, make_hook_repo
) -> None:
    catalog = copy.deepcopy(hook_catalog)
    catalog["hooks"][0]["requiresTools"] = ["aim"]
    del catalog["hooks"][0]["agents"]["claude"]  # kilo's main is not its first file
    make_hook_repo(repo, catalog)
    hook = _by_id(collect_entries(LocalSource(repo))[0])[("hook", "nested_rules")]
    assert hook.path == "hooks/generated/kilo/nested_rules.ts"
    assert hook.attributes == {"agents": ["kilo"], "requiresTools": ["aim"]}
    for word in ("nested_rules", "Inject nested rules", "kilo", "aim"):
        assert word in hook.lexical_text


def test_tool_entry_uses_the_readme_for_lexical_text_only(repo: Path) -> None:
    (repo / "tools" / "alpha-tool" / "README.md").write_bytes(b"readme-only words\n")
    entries = _by_id(collect_entries(LocalSource(repo))[0])
    alpha = entries[("tool", "alpha-tool")]
    assert alpha.path == "tools/alpha-tool"
    assert alpha.attributes == {"install": "uv tool install --editable tools/alpha-tool"}
    assert alpha.lexical_text == "alpha-tool\nAlpha tool summary\nreadme-only words\n"
    assert build_embedding_text(alpha) == "name: alpha-tool\ndescription: Alpha tool summary"
    # No description locator and no README.
    beta = entries[("tool", "beta-tool")]
    assert (beta.description, beta.lexical_text) == ("", "beta-tool")


def test_missing_registries_are_silent(repo: Path) -> None:
    (repo / "registry" / "repo-tools.yaml").unlink()
    (repo / "registry" / "repo-hooks.yaml").unlink()
    entries, skipped = collect_entries(LocalSource(repo))
    assert {entry.kind for entry in entries} == {"skill"}
    assert skipped == ()


def test_an_unreadable_catalog_skips_only_its_kind(repo: Path) -> None:
    (repo / "hooks" / "generated" / "catalog.json").unlink()
    entries, skipped = collect_entries(LocalSource(repo))
    assert {entry.kind for entry in entries} == {"skill", "tool"}
    assert [item.kind for item in skipped] == ["hook"]
    assert "repo-hooks.yaml" in skipped[0].reason

    (repo / "tools" / "beta-tool" / "pyproject.toml").unlink()
    entries, skipped = collect_entries(LocalSource(repo))
    assert {entry.kind for entry in entries} == {"skill"}
    assert [item.kind for item in skipped] == ["hook", "tool"]


def test_a_broken_skill_catalog_still_raises(repo: Path) -> None:
    (repo / "registry" / "ai-tools.yaml").write_text("tools: []\n", encoding="utf-8")
    with pytest.raises(CatalogError):
        collect_entries(LocalSource(repo))


def test_match_sees_metadata_changes_and_same_ids_of_other_kinds(repo: Path, embedder) -> None:
    source = LocalSource(repo)
    entries, _ = collect_entries(source)
    index = make_index(entries, source, embedder=embedder)
    assert index_entries_match(index, entries)
    assert not index_entries_match(index, entries[:-1])
    for position, key, value in (
        (2, "agents", ["codex"]),
        (3, "install", "other"),
        (3, "path", "x"),
    ):
        changed = copy.deepcopy(index)
        changed["entries"][position][key] = value
        assert not index_entries_match(changed, entries)

    renamed = copy.deepcopy(index)
    renamed["entries"][3]["canonicalId"] = "nested_rules"  # the hook's ID, as a tool
    assert len(validate_index(renamed)["entries"]) == len(entries)
    assert not index_entries_match(renamed, entries)


@pytest.mark.parametrize(
    ("position", "key", "value"),
    [(0, "status", None), (2, "agents", "claude"), (3, "install", None), (3, "kind", "other")],
)
def test_rows_are_validated_per_kind(repo: Path, embedder, position, key, value) -> None:
    source = LocalSource(repo)
    index = make_index(collect_entries(source)[0], source, embedder=embedder)
    index["entries"][position][key] = value
    with pytest.raises(IndexError):
        validate_index(index)
