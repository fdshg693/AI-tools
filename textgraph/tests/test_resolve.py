from __future__ import annotations

import pytest

from textgraph.resolve import (
    ResolvedLink,
    directories_of,
    fallback_candidates,
    lookup_candidates,
    narrow_candidates,
    resolve_link,
)

FILES = {
    "README.md",
    "docs/guide.md",
    "docs/README.md",
    "docs/intro.md",
    "notes/unique-name.md",
    "old/deep/file.md",
    "other/file.md",
    "a/SKILL.md",
    "b/SKILL.md",
}


def test_resolves_relative_to_source_directory() -> None:
    assert resolve_link("./guide.md", "docs/intro.md", FILES) == ResolvedLink(
        resolved="docs/guide.md",
        confidence="exact",
        anchor=None,
    )


def test_resolves_relative_to_repo_root() -> None:
    assert resolve_link("docs/guide.md", "README.md", FILES) == ResolvedLink(
        resolved="docs/guide.md",
        confidence="exact",
        anchor=None,
    )


def test_resolves_case_insensitively() -> None:
    assert resolve_link("Docs/Guide.md", "README.md", FILES) == ResolvedLink(
        resolved="docs/guide.md",
        confidence="exact",
        anchor=None,
    )


def test_appends_md_when_extension_is_missing() -> None:
    assert resolve_link("docs/guide", "README.md", FILES) == ResolvedLink(
        resolved="docs/guide.md",
        confidence="exact",
        anchor=None,
    )


def test_unique_basename() -> None:
    assert resolve_link("unique-name.md", "README.md", FILES) == ResolvedLink(
        resolved="notes/unique-name.md",
        confidence="unique-basename",
        anchor=None,
    )


def test_unique_suffix_when_basename_is_ambiguous() -> None:
    assert resolve_link("deep/file.md", "README.md", FILES) == ResolvedLink(
        resolved="old/deep/file.md",
        confidence="unique-suffix",
        anchor=None,
    )


def test_ambiguous_basename_without_unique_suffix_is_unresolved() -> None:
    assert resolve_link("SKILL.md", "README.md", FILES) == ResolvedLink(
        resolved=None,
        confidence="unresolved",
        anchor=None,
    )


def test_lookup_candidates_lists_ambiguous_basenames() -> None:
    assert lookup_candidates("SKILL.md", FILES) == ["a/SKILL.md", "b/SKILL.md"]
    assert lookup_candidates("guide.md", FILES) == []


def test_fallback_candidates_prefers_ambiguous_suffix() -> None:
    files = {"a/deep/file.md", "b/deep/file.md", "c/file.md"}
    assert fallback_candidates("deep/file.md", files) == [
        "a/deep/file.md",
        "b/deep/file.md",
    ]
    assert fallback_candidates("SKILL.md", FILES) == ["a/SKILL.md", "b/SKILL.md"]


def test_directory_prefers_readme_then_agents_then_index() -> None:
    assert resolve_link("docs", "README.md", FILES).resolved == "docs/README.md"
    agents_only = {"pkg/AGENTS.md", "pkg/index.md"}
    assert resolve_link("pkg", "README.md", agents_only).resolved == "pkg/AGENTS.md"
    index_only = {"pkg/index.md"}
    assert resolve_link("pkg", "README.md", index_only).resolved == "pkg/index.md"


def test_keeps_anchor_but_resolves_path() -> None:
    assert resolve_link("./guide.md#section", "docs/intro.md", FILES) == ResolvedLink(
        resolved="docs/guide.md",
        confidence="exact",
        anchor="section",
    )


def test_strips_at_prefix_before_resolving() -> None:
    assert resolve_link("@./README.md", "docs/intro.md", FILES) == ResolvedLink(
        resolved="docs/README.md",
        confidence="exact",
        anchor=None,
    )


def test_directory_without_index_file_resolves_exactly() -> None:
    files = {"pkg/skills/a/SKILL.md", "pkg/README.md"}
    assert resolve_link("skills/", "pkg/README.md", files) == ResolvedLink(
        resolved="pkg/skills",
        confidence="exact",
        anchor=None,
    )
    assert resolve_link("../pkg/skills", "pkg/README.md", files).resolved == "pkg/skills"
    assert resolve_link("missing/", "pkg/README.md", files).confidence == "unresolved"


def test_directories_of_includes_every_ancestor_and_root() -> None:
    assert directories_of({"a/b/c.md", "d.md"}) == frozenset({"", "a", "a/b"})
    assert directories_of(set()) == frozenset()


def test_parent_relative_link_found_by_suffix_is_not_exact() -> None:
    files = {"tools/_plugin/guide.md", "tools/_plugin/other/guide.md"}
    hit = resolve_link("../_plugin/guide.md", "tools/plugin/deep/README.md", files)
    assert hit == ResolvedLink(
        resolved="tools/_plugin/guide.md",
        confidence="unique-suffix",
        anchor=None,
    )


def test_narrow_candidates_keeps_paths_sharing_a_directory_name() -> None:
    candidates = ["maintenance/plugin/README.md", "tools/coding-agent/README.md"]
    assert narrow_candidates("../tools/x/README.md", candidates) == ["tools/coding-agent/README.md"]
    assert narrow_candidates("../workflow/README.md", candidates) == []


@pytest.mark.parametrize(
    ("raw", "anchor"),
    [("", None), ("   ", None), ("@", None), ("#", None), ("#top", "top")],
)
def test_empty_path_is_unresolved_without_reading_files(raw: str, anchor: str | None) -> None:
    # Not a set subclass: frozenset() would copy a set without calling __iter__.
    class UnreadableFiles:
        def __iter__(self):
            raise AssertionError("files must not be read")

    assert resolve_link(raw, "docs/intro.md", UnreadableFiles()) == ResolvedLink(
        resolved=None,
        confidence="unresolved",
        anchor=anchor,
    )


@pytest.mark.parametrize(
    ("raw", "files", "expected"),
    [
        ("a.md", {"docs/a.md", "a.md"}, "docs/a.md"),
        ("a.md", {"docs/A.md", "a.md"}, "a.md"),
        ("a.md", {"docs/A.md", "A.md"}, "docs/A.md"),
        ("a.md", {"A.md", "x/b.md"}, "A.md"),
        # Every step for the written path comes before the ".md" variant.
        ("g", {"docs/g.md", "G"}, "G"),
        ("g", {"docs/G.md", "g.md"}, "g.md"),
        # ".md" is appended to the path as written, trailing "/" included.
        ("foo/", {"FOO/.md"}, "FOO/.md"),
    ],
)
def test_lookup_order(raw: str, files: set[str], expected: str) -> None:
    assert resolve_link(f"{raw}#s", "docs/intro.md", files) == ResolvedLink(
        resolved=expected,
        confidence="exact",
        anchor="s",
    )


def test_trailing_slash_does_not_resolve_to_sibling_md() -> None:
    assert resolve_link("foo/", "README.md", {"foo.md"}) == ResolvedLink(
        resolved=None,
        confidence="unresolved",
        anchor=None,
    )


def test_narrow_candidates_passes_bare_basename_through() -> None:
    candidates = ["a/SKILL.md", "b/SKILL.md"]
    assert narrow_candidates("SKILL.md", candidates) == candidates
    assert narrow_candidates("./SKILL.md", candidates) == candidates
