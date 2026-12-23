from __future__ import annotations

import re
from pathlib import Path

from pyinspect_core.config import TREE_BYTE_LIMIT
from pyinspect_core.index import (
    TreeEntry,
    collapse_tests,
    extract_wheel,
    format_file_tree,
    format_large_files,
    recommended_paths,
    render_index,
    upsert_import_section,
)
from pyinspect_core.layout import find_roots
from pyinspect_core.pypi import ProjectRelease
from wheel_fixtures import build_wheel_bytes, wheel_filename, write_wheel


def _release() -> ProjectRelease:
    return ProjectRelease(
        name="demo",
        version="1.0.0",
        summary="A demo",
        requires_python=">=3.8",
        requires_dist=["packaging"],
        home_page="https://example.com",
        yanked=False,
        yanked_reason=None,
        wheels=[],
        raw_info={},
    )


def test_extract_and_recommended_paths(tmp_path: Path) -> None:
    content = build_wheel_bytes()
    wheel = write_wheel(tmp_path, content, wheel_filename())
    tree = tmp_path / "tree"
    extract_wheel(wheel, tree)
    rec = recommended_paths(tree, tmp_path)
    assert "tree/README.md" in rec
    assert "tree/demo/py.typed" not in rec
    assert "tree/demo/__init__.py" in rec
    assert any(p.endswith(".dist-info/METADATA") for p in rec)
    assert len(rec) <= 8


def _pkg(tree: Path, name: str, *, typed: str | None = None) -> None:
    pkg = tree / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    if typed is not None:
        (pkg / "py.typed").write_text(typed, encoding="utf-8")


def test_recommended_prefers_regular_package_over_underscore(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    _pkg(tree, "_yaml")
    _pkg(tree, "yaml")
    rec = recommended_paths(tree, tmp_path)
    assert "tree/yaml/__init__.py" in rec
    assert "tree/_yaml/__init__.py" not in rec


def test_recommended_falls_back_to_underscore_when_no_regular(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    _pkg(tree, "_yaml")
    rec = recommended_paths(tree, tmp_path)
    assert rec == ["tree/_yaml/__init__.py"]


def test_recommended_never_lists_py_typed(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    _pkg(tree, "bs4", typed="")
    _pkg(tree, "demo", typed="partial\n")
    rec = recommended_paths(tree, tmp_path)
    assert rec == ["tree/bs4/__init__.py", "tree/demo/__init__.py"]


def test_recommended_includes_single_file_module(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "six.py").write_text("VALUE = 1\n", encoding="utf-8")
    assert recommended_paths(tree, tmp_path) == ["tree/six.py"]


def test_recommended_descends_into_namespace_package(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    _pkg(tree, "google/cloud/storage")
    _pkg(tree, "google/cloud/_storage_v2")
    assert recommended_paths(tree, tmp_path) == ["tree/google/cloud/storage/__init__.py"]


def test_recommended_includes_multiple_regular_inits(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    _pkg(tree, "alpha")
    _pkg(tree, "beta")
    rec = recommended_paths(tree, tmp_path)
    assert "tree/alpha/__init__.py" in rec
    assert "tree/beta/__init__.py" in rec


def test_recommended_reserves_slot_for_metadata(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    for i in range(8):
        _pkg(tree, f"pkg{i}")
    meta = tree / "demo-1.0.0.dist-info"
    meta.mkdir()
    (meta / "METADATA").write_text("Name: demo\n", encoding="utf-8")
    rec = recommended_paths(tree, tmp_path)
    assert any(p.endswith(".dist-info/METADATA") for p in rec)
    inits = [p for p in rec if p.endswith("__init__.py")]
    assert len(inits) == 7
    assert len(rec) == 8


def test_file_tree_truncates() -> None:
    entries = [TreeEntry(f"tree/f{i}.py", i) for i in range(5)]
    lines = format_file_tree(entries, limit=3)
    assert len(lines) == 4
    assert "showing 3 of 5" in lines[-1]


def _sizes(lines: list[str]) -> int:
    return len("\n".join([*lines, ""]).encode("utf-8"))


def _totals(lines: list[str]) -> tuple[int, int]:
    """Total files and bytes that the listed rows stand for."""
    files = size = 0
    for line in lines:
        if found := re.search(r"\(collapsed: (\d+) files, (\d+) bytes\)$", line):
            files += int(found[1])
            size += int(found[2])
        elif found := re.search(r"\((\d+) bytes\)$", line):
            files += 1
            size += int(found[1])
    return files, size


def _deep_entries() -> list[TreeEntry]:
    return [
        TreeEntry("tree/demo/__init__.py", 1),
        *(TreeEntry(f"tree/demo/a/b/f{i}.py", 10) for i in range(20)),
        TreeEntry("tree/demo/a/b/tests/", 500, 7),
        *(TreeEntry(f"tree/demo/a/g{i}.py", 100) for i in range(3)),
    ]


def test_file_tree_within_byte_limit_is_not_folded() -> None:
    entries = _deep_entries()
    full = format_file_tree(entries, prefix="tree/", byte_limit=100_000)
    assert len(full) == len(entries)
    assert format_file_tree(entries, prefix="tree/", byte_limit=_sizes(full)) == full
    assert format_file_tree(entries, prefix="tree/", byte_limit=_sizes(full) - 1) != full


def test_file_tree_folds_to_deepest_level_that_fits() -> None:
    entries = _deep_entries()
    lines = format_file_tree(entries, prefix="tree/", byte_limit=400)
    assert "collapsed" in lines[0] and "`tree/`" in lines[0]
    assert lines[1:] == [
        "- tree/demo/__init__.py (1 bytes)",
        "- tree/demo/a/b/ (collapsed: 27 files, 700 bytes)",
        "- tree/demo/a/g0.py (100 bytes)",
        "- tree/demo/a/g1.py (100 bytes)",
        "- tree/demo/a/g2.py (100 bytes)",
    ]
    assert _sizes(lines) <= 400


def test_file_tree_folding_keeps_totals() -> None:
    entries = _deep_entries()
    expected = (31, 1001)
    for byte_limit in (100_000, 400, 250, 180):
        lines = format_file_tree(entries, prefix="tree/", byte_limit=byte_limit)
        assert "truncated" not in lines[-1]
        assert _totals(lines) == expected
    assert lines[1:] == ["- tree/demo/ (collapsed: 31 files, 1001 bytes)"]


def test_file_tree_cuts_at_byte_limit_when_top_level_is_too_large() -> None:
    entries = [TreeEntry(f"tree/モジュール{i:04}.py", i) for i in range(1500)]
    lines = format_file_tree(entries, prefix="tree/")
    assert _sizes(lines) <= TREE_BYTE_LIMIT
    # Nothing was folded, so there is no note; one more row would not fit.
    assert lines[0] == "- tree/モジュール0000.py (0 bytes)"
    assert lines[-1] == f"- (truncated: showing {len(lines) - 1} of 1500 entries)"
    assert _sizes(lines) > TREE_BYTE_LIMIT - 60


def test_collapse_tests_keeps_testing_and_frees_tree_limit(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    _pkg(tree, "demo")
    entries = [
        TreeEntry("tree/demo/__init__.py", 1),
        *(TreeEntry(f"tree/demo/sub/tests/data/f{i}.py", 10) for i in range(5)),
        TreeEntry("tree/demo/testing/__init__.py", 2),
    ]
    collapsed = collapse_tests(entries, find_roots(tree), prefix="tree/")
    assert format_file_tree(collapsed, limit=3) == [
        "- tree/demo/__init__.py (1 bytes)",
        "- tree/demo/sub/tests/ (collapsed: 5 files, 50 bytes)",
        "- tree/demo/testing/__init__.py (2 bytes)",
    ]


def test_large_files_sorted_limited_and_without_tests() -> None:
    entries = [TreeEntry(f"tree/f{i:02}.py", 50_000 + i) for i in range(12)]
    entries += [
        TreeEntry("tree/small.py", 49_999),
        TreeEntry("tree/lib.so", 900_000),
        TreeEntry("tree/tests/", 900_000, 3),
    ]
    lines = format_large_files(entries)
    assert len(lines) == 10
    assert lines[0] == "- tree/f11.py (50011 bytes)"
    assert lines[-1] == "- tree/f02.py (50002 bytes)"
    assert format_large_files([]) == ["- (none)"]


def test_render_index_has_required_sections() -> None:
    text = render_index(
        _release(),
        state="fetched",
        reason="demo-1.0.0-py3-none-any.whl (12 bytes)",
        typed="partial",
        tree_lines=["- tree/demo/__init__.py (10 bytes)"],
        large_lines=["- (none)"],
        recommended=["tree/demo/__init__.py"],
        surface_lines=["- (none)"],
    )
    assert re.findall(r"^## (.+)$", text, re.MULTILINE) == [
        "Metadata",
        "Status",
        "Recommended paths",
        "Public surface",
        "Large files",
        "File tree",
    ]
    assert "- Typed: partial" in text
    assert "## Import" not in text
    assert "Requires-Dist:" in text
    assert "packaging" in text


def test_upsert_import_replaces_old_section() -> None:
    base = render_index(
        _release(),
        state="fetched",
        reason="ok",
        typed="no",
        tree_lines=["- (none)"],
        large_lines=["- (none)"],
        recommended=[],
        surface_lines=["### Importer", "", "- run: tree/x.py:1-2 def run()"],
        import_lines=["- Failed: pass --module"],
    )
    updated = upsert_import_section(base, ["- Module: demo", "- Public names: VALUE"])
    assert updated.count("\n## Import\n") == 1
    assert "### Importer" in updated
    assert "Failed:" not in updated
    assert "Public names: VALUE" in updated
