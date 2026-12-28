from __future__ import annotations

import random
from datetime import timedelta
from pathlib import Path

import pytest

from skill_tools.catalog import discover_catalog
from skill_tools.cli import main
from skill_tools.index import (
    index_age,
    is_fresh,
    make_index,
    read_index,
    skill_entries,
    utc_now,
    validate_index,
    write_index,
)
from skill_tools.models import IndexEntry, IndexError
from skill_tools.index.search import _bm25_scores, search_index, search_path
from skill_tools.source import LocalSource, display_skill_path


def vector(first: float) -> list[float]:
    values = [0.0] * 1536
    values[0] = first
    return values


def load_entries(source: LocalSource):
    return skill_entries(discover_catalog(source))


def make_source(tmp_path: Path) -> LocalSource:
    root = tmp_path / "source"
    (root / "registry").mkdir(parents=True)
    (root / "registry" / "ai-tools.yaml").write_text(
        "tools:\n  cursor:\n    plugins:\n      - path: plugin\n        kind: plugin\n        skills_layout: direct\n",
        encoding="utf-8",
    )
    for name in ("alpha", "beta"):
        directory = root / "plugin" / name
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {name} description\n---\n",
            encoding="utf-8",
        )
    return LocalSource(root)


def test_index_is_source_bound_and_atomic(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    alpha_body = source.root / "plugin" / "alpha" / "SKILL.md"
    alpha_body.write_text(
        "---\nname: alpha\ndescription: alpha description\n---\n\n# alpha local body\n",
        encoding="utf-8",
    )
    records = load_entries(source)
    calls: list[list[str]] = []

    def embedder(texts):
        calls.append(list(texts))
        return [vector(1.0) for _ in texts]

    index = make_index(records, source, embedder=embedder)
    assert len(calls) == 1
    assert index["schemaVersion"] == 4
    assert "# alpha" in index["entries"][0]["lexicalText"]
    assert index["entries"][0]["lexicalHash"]
    index_path = tmp_path / "cache" / "skill-index.json"
    write_index(index, index_path, source)
    assert read_index(index_path, expected_fingerprint=source.fingerprint)["entries"]
    assert not list(index_path.parent.glob("*.tmp"))
    with pytest.raises(IndexError, match="another source"):
        read_index(index_path, expected_fingerprint={"type": "local", "path": "other"})


def test_lexical_body_is_not_sent_to_the_embedding_provider(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    alpha_body = source.root / "plugin" / "alpha" / "SKILL.md"
    alpha_body.write_text(
        "---\nname: alpha\ndescription: alpha description\n---\n\nprivate lexical-only payload\n",
        encoding="utf-8",
    )
    records = load_entries(source)
    calls: list[list[str]] = []

    def embedder(texts):
        calls.append(list(texts))
        return [vector(1.0) for _ in texts]

    index = make_index(records, source, embedder=embedder)

    assert all("private lexical-only payload" not in text for batch in calls for text in batch)
    assert "private lexical-only payload" in index["entries"][0]["lexicalText"]


def test_oversized_body_is_excluded_from_lexical_index(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    alpha_body = source.root / "plugin" / "alpha" / "SKILL.md"
    alpha_body.write_text(
        "---\nname: alpha\ndescription: alpha description\n---\n\n" + "x" * (1024 * 1024 + 1),
        encoding="utf-8",
    )
    records = load_entries(source)

    with pytest.warns(UserWarning, match="lexical indexing limit"):
        index = make_index(records, source, embedder=lambda texts: [vector(1.0) for _ in texts])

    row = next(row for row in index["entries"] if row["name"] == "alpha")
    assert row["lexicalText"] == ""
    assert row["lexicalHash"]


def test_embedding_hash_reuse_only_reembeds_changed_metadata(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    records = load_entries(source)
    calls: list[list[str]] = []

    def embedder(texts):
        calls.append(list(texts))
        return [vector(1.0) for _ in texts]

    first = make_index(records, source, embedder=embedder)
    assert len(calls[0]) == 2
    calls.clear()
    reused = make_index(records, source, previous=first, embedder=embedder)
    assert calls == []
    assert reused["entries"][0]["embedding"] == first["entries"][0]["embedding"]


def test_search_has_stable_path_tie_break_and_cwd_independent_path(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    records = load_entries(source)
    index = make_index(records, source, embedder=lambda texts: [vector(1.0) for _ in texts])
    index_path = tmp_path / "index.json"
    write_index(index, index_path, source)
    results = search_path(
        "anything",
        index_path,
        expected_fingerprint=source.fingerprint,
        embedder=lambda texts: [vector(1.0) for _ in texts],
    )
    assert [result.path for result in results] == sorted(result.path for result in results)
    assert all(result.score > 0 for result in results)
    expected = {display_skill_path(record.canonical_id, source.descriptor) for record in records}
    assert {result.path for result in results} == expected
    assert all(Path(result.path).is_absolute() for result in results)
    with pytest.raises(IndexError, match="not found"):
        read_index(tmp_path / "missing.json")


def test_hybrid_search_ranks_body_only_terms_and_returns_a_snippet(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    beta_skill = source.root / "plugin" / "beta" / "SKILL.md"
    beta_skill.write_text(
        "---\nname: beta\ndescription: beta description\n---\n\n"
        "Use the quasar-transactions procedure before deployment.\n",
        encoding="utf-8",
    )
    records = load_entries(LocalSource(source.root))
    index = make_index(records, source, embedder=lambda texts: [vector(1.0) for _ in texts])
    calls: list[list[str]] = []

    def query_embedder(texts):
        calls.append(list(texts))
        return [vector(1.0) for _ in texts]

    results = search_index("quasar-transactions", index, top_k=2, embedder=query_embedder)

    assert results[0].name == "beta"
    assert results[0].canonical_id == "plugin/beta/SKILL.md"
    assert "quasar-transactions" in results[0].snippet
    assert calls == [["quasar-transactions"]]


def test_search_omits_snippets_without_a_lexical_match(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    index = make_index(
        load_entries(source), source, embedder=lambda texts: [vector(1.0) for _ in texts]
    )
    results = search_index("unmatchedterm", index, embedder=lambda texts: [vector(1.0)])

    assert all(result.snippet is None for result in results)


def test_lexical_search_casefolds_unicode_and_handles_cjk_terms(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    beta = source.root / "plugin" / "beta" / "SKILL.md"
    beta.write_text(
        "---\nname: beta\ndescription: beta description\n---\n\n"
        "設定ファイルの鮮度を確認する手順。\n",
        encoding="utf-8",
    )
    index = make_index(
        load_entries(LocalSource(source.root)),
        source,
        embedder=lambda texts: [vector(1.0) for _ in texts],
    )

    results = search_index("鮮度", index, embedder=lambda texts: [vector(1.0)])

    assert results[0].name == "beta"
    assert "鮮度" in results[0].snippet


def test_old_schema_requires_explicit_index_rebuild(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    index = make_index(
        load_entries(source), source, embedder=lambda texts: [vector(1.0) for _ in texts]
    )
    old = dict(index, schemaVersion=2)

    with pytest.raises(IndexError, match="schema version.*index build"):
        validate_index(old)


def test_rows_without_an_embedding_are_read_from_version_4_only(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    index = make_index(
        load_entries(source), source, embedder=lambda texts: [vector(1.0) for _ in texts]
    )
    alpha, beta = index["entries"]
    entries = [dict(alpha, embedding=None), beta]
    mixed = validate_index(dict(index, schemaVersion=4, entries=entries))
    with pytest.raises(IndexError, match="invalid embedding"):
        validate_index(dict(index, schemaVersion=3, entries=entries))
    without_key = {key: value for key, value in alpha.items() if key != "embedding"}
    with pytest.raises(IndexError, match="invalid embedding"):
        validate_index(dict(index, schemaVersion=4, entries=[without_key]))

    with pytest.warns(UserWarning, match="1 of 2 searched items have no embedding"):
        results = search_index("alpha", mixed, embedder=lambda _: [vector(1.0)])
    assert {result.name for result in results} == {"alpha", "beta"}
    assert {result.method for result in results} == {"hybrid"}


def test_built_at_is_recorded_and_optional(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    records = load_entries(source)
    index = make_index(records, source, embedder=lambda texts: [vector(1.0) for _ in texts])
    assert isinstance(index["builtAt"], str)
    assert is_fresh(index)
    assert index_age(index) is not None

    legacy = dict(index)
    legacy.pop("builtAt")
    assert validate_index(legacy)["entries"]
    assert index_age(legacy) is None
    assert not is_fresh(legacy)

    index_path = tmp_path / "index.json"
    write_index(legacy, index_path, source)
    assert "builtAt" not in read_index(index_path)

    broken = dict(index, builtAt="not-a-timestamp")
    assert index_age(broken) is None
    assert not is_fresh(broken)

    future = dict(index, builtAt=(utc_now() + timedelta(days=1)).isoformat())
    assert index_age(future) is None
    assert not is_fresh(future)

    with pytest.raises(IndexError, match="builtAt"):
        validate_index(dict(index, builtAt=123))


def test_freshness_window_is_bounded_by_max_age(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    records = load_entries(source)
    index = make_index(
        records,
        source,
        embedder=lambda texts: [vector(1.0) for _ in texts],
        built_at=utc_now() - timedelta(days=3),
    )
    assert is_fresh(index, 7)
    assert not is_fresh(index, 1)
    assert not is_fresh(index, 0)


def test_vectors_are_reused_when_only_the_fingerprint_changed(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    records = load_entries(source)
    calls: list[list[str]] = []

    def embedder(texts):
        calls.append(list(texts))
        return [vector(1.0) for _ in texts]

    first = make_index(records, source, embedder=embedder)
    calls.clear()

    (source.root / "unrelated.md").write_text("an unrelated change\n", encoding="utf-8")
    changed = LocalSource(source.root)
    assert dict(changed.fingerprint) != dict(source.fingerprint)

    stats: dict[str, int] = {}
    reused = make_index(
        load_entries(changed), changed, previous=first, embedder=embedder, stats=stats
    )
    assert calls == []
    assert stats == {"embedded": 0, "reused": 2}
    assert reused["entries"][0]["embedding"] == first["entries"][0]["embedding"]


def test_vectors_are_reused_when_a_skill_moves(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    first = make_index(
        load_entries(source), source, embedder=lambda texts: [vector(1.0) for _ in texts]
    )

    (source.root / "plugin" / "alpha").rename(source.root / "plugin" / "alpha-moved")
    moved = LocalSource(source.root)
    calls: list[list[str]] = []

    def embedder(texts):
        calls.append(list(texts))
        return [vector(0.5) for _ in texts]

    stats: dict[str, int] = {}
    rebuilt = make_index(load_entries(moved), moved, previous=first, embedder=embedder, stats=stats)
    assert calls == []
    assert stats == {"embedded": 0, "reused": 2}
    assert {row["path"] for row in rebuilt["entries"]} != {row["path"] for row in first["entries"]}


def test_changed_description_is_reembedded(tmp_path: Path) -> None:
    source = make_source(tmp_path)
    first = make_index(
        load_entries(source), source, embedder=lambda texts: [vector(1.0) for _ in texts]
    )
    (source.root / "plugin" / "alpha" / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: alpha has a new description\n---\n", encoding="utf-8"
    )
    changed = LocalSource(source.root)
    stats: dict[str, int] = {}
    make_index(
        load_entries(changed),
        changed,
        previous=first,
        embedder=lambda texts: [vector(0.5) for _ in texts],
        stats=stats,
    )
    assert stats == {"embedded": 1, "reused": 1}


def _mixed_index(source: LocalSource):
    """Skills plus short hook and tool rows that share their words, with varied vectors."""

    words = ("deploy", "notify", "index", "search", "browser", "review")
    rng = random.Random(7)
    skills = [
        IndexEntry(
            "skill",
            f"plugin/s{number:02}/SKILL.md",
            f"plugin/s{number:02}/SKILL.md",
            f"s{number:02}",
            "d",
            " ".join(rng.choices(words, k=rng.randint(5, 60))),
            {"tool": "cursor", "plugin": "plugin", "status": {"key": "unset"}, "files": []},
        )
        for number in range(20)
    ]
    others = [
        IndexEntry("hook", "same", "h.py", "same", "d", "notify search", {"agents": ["claude"]}),
        IndexEntry("tool", "same", "tools/same", "same", "d", "search index", {"install": "x"}),
        IndexEntry("tool", "more", "tools/more", "more", "d", "deploy", {"install": "y"}),
    ]

    def embedder(texts):
        result = []
        for _ in texts:
            values = [0.0] * 1536
            values[:3] = [rng.uniform(-1, 1) for _ in range(3)]
            result.append(values)
        return result

    mixed = make_index([*others, *skills], source, embedder=embedder)
    return mixed, dict(mixed, entries=[row for row in mixed["entries"] if row["kind"] == "skill"])


def test_kind_skill_ranks_exactly_like_a_skill_only_index(tmp_path: Path) -> None:
    mixed, skills_only = _mixed_index(make_source(tmp_path))
    for query in ("search index", "notify", "deploy browser", "unmatched"):
        expected = search_index(query, skills_only, top_k=20, embedder=lambda _: [vector(1.0)])
        actual = search_index(
            query, mixed, kinds=["skill"], top_k=20, embedder=lambda _: [vector(1.0)]
        )
        assert actual == expected
        assert len(actual) == 20


def test_equal_scores_are_ordered_by_kind_then_id(tmp_path: Path) -> None:
    mixed, _ = _mixed_index(make_source(tmp_path))
    rows = [dict(row, lexicalText="", embedding=vector(1.0)) for row in mixed["entries"][:4]]
    for ordered in (rows, rows[::-1]):
        results = search_index(
            "anything", dict(mixed, entries=ordered), embedder=lambda _: [vector(1.0)]
        )
        assert [(item.kind, item.canonical_id) for item in results] == [
            ("skill", "plugin/s00/SKILL.md"),
            ("hook", "same"),
            ("tool", "more"),
            ("tool", "same"),
        ]


def test_lexical_and_fused_ties_are_ordered_by_kind_then_id(tmp_path: Path) -> None:
    mixed, _ = _mixed_index(make_source(tmp_path))
    by_kind = {row["kind"]: row for row in mixed["entries"]}
    # IDs whose alphabetical order contradicts the kind order.
    skill = dict(by_kind["skill"], canonicalId="z")
    hook = dict(by_kind["hook"], canonicalId="a")

    def ids(*rows):
        return [
            item.canonical_id
            for item in search_index(
                "notify", dict(mixed, entries=list(rows)), embedder=lambda _: [vector(1.0)]
            )
        ]

    # Lexical only: a zero vector has no cosine similarity.
    tied = {"lexicalText": "notify", "embedding": vector(0.0)}
    assert ids(dict(hook, **tied), dict(skill, **tied)) == ["z", "a"]

    # Fused: ranks (semantic 1, lexical 2) against (semantic 2, lexical 1).
    nearer = dict(skill, lexicalText="notify other words", embedding=vector(1.0))
    farther = dict(hook, lexicalText="notify notify", embedding=vector(-1.0))
    assert ids(farther, nearer) == ["z", "a"]


def test_a_kind_without_rows_gives_no_results_and_an_unknown_kind_is_rejected(
    tmp_path: Path,
) -> None:
    _, skills_only = _mixed_index(make_source(tmp_path))
    embedder = lambda _: [vector(1.0)]  # noqa: E731
    assert search_index("notify", skills_only, kinds=["hook"], embedder=embedder) == []
    with pytest.raises(ValueError, match="kinds"):
        search_index("notify", skills_only, kinds=["workflow"], embedder=embedder)


def test_build_writes_no_index_when_a_submodule_cannot_be_fetched(
    tmp_path: Path, make_repo, make_hook_repo, write_config, embedder, fake_github, capsys
) -> None:
    source = make_hook_repo(make_repo(tmp_path / "source"))
    index = tmp_path / "index.json"
    config = write_config(tmp_path / "cfg.yaml", source, index)
    github = fake_github.add_directory(source, ["plugins", "hooks", "tools"])
    build = ["index", "build", "--config", str(config), *github]

    # Unlike a kind whose files are not there, this one is not left out of the index.
    fake_github.limited_trees.add("o/hooks")
    assert main(build, cwd=tmp_path, embedder=embedder) == 3
    assert "could not read submodule hooks" in capsys.readouterr().err
    assert not index.exists()

    fake_github.limited_trees.clear()
    assert main(build, cwd=tmp_path, embedder=embedder) == 0
    assert "(skills: 2, hooks: 1, tools: 3, templates: 0)" in capsys.readouterr().out


def _lexical_order(query: str, *documents: tuple[str, str, str]) -> list[str]:
    """Names in lexical order, for ``(name, description, body)`` documents."""

    rows = [
        {
            "kind": "skill",
            "canonicalId": name,
            "name": name,
            "description": description,
            "lexicalText": body,
        }
        for name, description, body in documents
    ]
    return [rows[index]["name"] for index, _ in _bm25_scores(query, rows)]


_LEXICAL_DOCUMENTS = (
    ("plans", "機能を足す前に実装プランを書き、状態を更新しながら実行する。", "手順と書式の検査。"),
    ("gh-pr", "Create, check, and merge a pull request with gh.", "変更を push する。"),
    ("doc-transcription", "Extracts text from one local PDF file.", "PDFの文字を取り出す。"),
    ("translate_prompt", "送信された文を英訳する", "translate_prompt\naim"),
    (
        "chat-apps",
        "Answers questions about chat apps.",
        "使い方のまとめ。設定の変え方、画面の見方、共有のやり方から選ぶ。" * 20,
    ),
    ("subagents", "Splits work.", "Open a task, commit to a plan, and wait for a reply. " * 20),
)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("プランの書き方", "plans"),
        ("PDFから文字を取り出す", "doc-transcription"),
        ("merge a pull request", "gh-pr"),
        ("translate prompt", "translate_prompt"),
    ],
)
def test_lexical_search_puts_the_matching_item_first(query: str, expected: str) -> None:
    assert _lexical_order(query, *_LEXICAL_DOCUMENTS)[0] == expected


def test_lexical_search_ignores_hiragana_pairs_unless_the_query_has_nothing_else() -> None:
    documents = (("a", "d", "ここから始める"), ("b", "d", "鮮度の確認"))
    assert _lexical_order("鮮度から", *documents) == ["b"]
    assert _lexical_order("から", *documents) == ["a"]


def test_lexical_search_reads_the_name_and_description() -> None:
    documents = (("alpha", "converts audio", "body"), ("beta", "other", "body"))
    assert _lexical_order("audio", *documents) == ["alpha"]
    assert _lexical_order("beta", *documents) == ["beta"]
