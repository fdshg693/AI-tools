from __future__ import annotations

from pathlib import Path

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
        reason="downloaded demo-1.0.0-py3-none-any.whl (12 bytes)",
        typed="partial",
        tree_lines=["- tree/demo/__init__.py (10 bytes)"],
        large_lines=["- (none)"],
        recommended=["tree/demo/__init__.py"],
        surface_lines=["- (none)"],
    )
    assert "## Metadata" in text
    assert "## Status" in text
    assert "## File tree" in text
    assert "## Large files" in text
    assert "## Recommended paths" in text
    assert "## Public surface" in text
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
