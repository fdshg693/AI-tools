from __future__ import annotations

from pathlib import Path

import pytest

from pyinspect_core.importer import infer_modules
from pyinspect_core.layout import collapsible_test_dir, find_roots, typed_summary


def _write(tree: Path, *files: str, text: str = "") -> None:
    for rel in files:
        path = tree / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _names(tree: Path) -> list[str]:
    return [root.name for root in find_roots(tree)]


def test_roots_stop_at_first_init_and_skip_metadata(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "google/cloud/storage/__init__.py",
        "google/cloud/storage/sub/__init__.py",
        "demo-1.0.dist-info/pkg/__init__.py",
        "demo-1.0.data/purelib/pkg/__init__.py",
        "six.py",
    )
    assert _names(tmp_path) == ["google.cloud.storage", "six"]


def test_missing_tree_has_no_roots(tmp_path: Path) -> None:
    assert find_roots(tmp_path / "missing") == []
    assert typed_summary(tmp_path / "missing", []) == "(unknown)"


def test_implementation_is_preferred_over_stub(tmp_path: Path) -> None:
    _write(tmp_path, "attr/__init__.py", "attr/__init__.pyi", "mod.py", "mod.pyi")
    assert [root.entry.name for root in find_roots(tmp_path)] == ["__init__.py", "mod.py"]


def test_private_and_test_roots_are_fallbacks(tmp_path: Path) -> None:
    _write(tmp_path, "_impl/__init__.py")
    assert _names(tmp_path) == ["_impl"]
    _write(tmp_path, "tests/__init__.py", "mod.py")
    assert _names(tmp_path) == ["mod"]


def test_infer_modules_skips_what_cannot_be_imported(tmp_path: Path) -> None:
    _write(tmp_path, "requests-stubs/__init__.pyi", "only_types.pyi", "ns/real/__init__.py")
    assert infer_modules(tmp_path) == ["ns.real"]


@pytest.mark.parametrize(
    ("files", "marker", "expected"),
    [
        (["demo/__init__.py"], None, "no"),
        (["demo/__init__.py"], "", "yes"),
        (["demo/__init__.py"], "# Marker file for PEP 561.\n", "yes"),
        (["demo/__init__.py"], "partial\n", "partial"),
        (["demo-stubs/__init__.pyi"], None, "yes"),
    ],
)
def test_typed_status(tmp_path: Path, files: list[str], marker: str | None, expected: str) -> None:
    _write(tmp_path, *files)
    if marker is not None:
        _write(tmp_path, "demo/py.typed", text=marker)
    assert typed_summary(tmp_path, find_roots(tmp_path)) == expected


def test_typed_is_listed_per_root_when_different(tmp_path: Path) -> None:
    _write(tmp_path, "alpha/__init__.py", "alpha/py.typed", "beta/__init__.py")
    assert typed_summary(tmp_path, find_roots(tmp_path)) == "alpha: yes, beta: no"


def test_collapsible_test_dir(tmp_path: Path) -> None:
    _write(tmp_path, "demo/__init__.py", "tests/__init__.py")
    roots = find_roots(tmp_path)
    assert collapsible_test_dir(("demo", "tests", "test", "a.py"), roots) == ("demo", "tests")
    assert collapsible_test_dir(("tests", "a.py"), roots) == ("tests",)
    assert collapsible_test_dir(("demo", "testing", "a.py"), roots) is None
    assert collapsible_test_dir(("demo", "test"), roots) is None


def test_selected_test_package_is_not_collapsed(tmp_path: Path) -> None:
    _write(tmp_path, "test/__init__.py")
    roots = find_roots(tmp_path)
    assert collapsible_test_dir(("test", "a.py"), roots) is None
    assert collapsible_test_dir(("test", "tests", "a.py"), roots) == ("test", "tests")
