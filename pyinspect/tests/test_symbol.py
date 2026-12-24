from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

from pyinspect_cli import main
from pyinspect_core.config import (
    EXIT_METADATA_ONLY,
    EXIT_SUCCESS,
    EXIT_SYMBOL_NOT_FOUND,
    SYMBOL_MATCH_LIMIT,
    SYMBOL_SIGNATURE_LIMIT,
)
from pyinspect_core.inspect import InspectOutcome, run_inspect
from pyinspect_core.pypi import UsageError
from pyinspect_core.surface import SymbolSearch, parse_symbol, search_symbol
from wheel_fixtures import FakeSession, build_wheel_bytes, json_url, project_payload, wheel_filename

SESSIONS = """\
class Base:
    def close(self): ...

class Session(Base):
    timeout: int = 3

    def get(self, url: str) -> str:
        def inner(): ...
        return url

    class Meta:
        flag = True
"""
DEMO = {
    "demo/__init__.py": "from .sessions import Session\nfrom .sessions import Base as Root\n",
    "demo/sessions.py": SESSIONS,
}


def _search(tree: Path, files: dict[str, str], symbol: str) -> SymbolSearch:
    for rel, text in files.items():
        path = tree / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    parts = parse_symbol(symbol)
    assert parts is not None
    return search_symbol(tree, parts)


@pytest.mark.parametrize(
    ("symbol", "line"),
    [
        ("Session", "4-12: class Session(Base)"),
        ("demo.Session", "4-12: class Session(Base)"),
        ("demo.sessions.Session", "4-12: class Session(Base)"),
        ("sessions.Session", "4-12: class Session(Base)"),
        ("Session.get", "7-9: def Session.get(self, url: str) -> str"),
        ("demo.Session.get", "7-9: def Session.get(self, url: str) -> str"),
        ("get", "7-9: def Session.get(self, url: str) -> str"),
        ("Session.timeout", "5-5: variable Session.timeout: int = 3"),
        ("Session.Meta.flag", "12-12: variable Session.Meta.flag = True"),
        # Re-exported under another name: no definition is called ``Root``.
        ("demo.Root", "1-2: class Base"),
        ("Root", "1-2: class Base"),
        ("Root.close", "2-2: def Base.close(self)"),
    ],
)
def test_accepted_forms(tmp_path: Path, symbol: str, line: str) -> None:
    result = _search(tmp_path, DEMO, symbol)
    assert result.lines == [f"demo/sessions.py:{line}"]
    assert result.notes == []


@pytest.mark.parametrize("symbol", ["session", "inner", "Sess", "other.Session", "demo.sessions"])
def test_no_match(tmp_path: Path, symbol: str) -> None:
    result = _search(tmp_path, DEMO, symbol)
    assert result.lines == []
    assert result.notes == [f"symbol not found: {symbol}"]


def test_public_path_excludes_same_name_elsewhere(tmp_path: Path) -> None:
    files = {**DEMO, "demo/other.py": "class Session: ...\n"}
    assert len(_search(tmp_path, files, "Session").lines) == 2
    assert _search(tmp_path, files, "demo.Session").lines == [
        "demo/sessions.py:4-12: class Session(Base)"
    ]


def test_public_path_through_module_alias(tmp_path: Path) -> None:
    files = {"demo/__init__.py": "from . import _impl as api\n", "demo/_impl.py": "def f(): ...\n"}
    assert _search(tmp_path, files, "demo.api.f").lines == ["demo/_impl.py:1-1: def f()"]


def test_missing_member_points_to_class(tmp_path: Path) -> None:
    result = _search(tmp_path, DEMO, "demo.Session.missing")
    assert result.lines == []
    assert result.notes == [
        "symbol not found: demo.Session.missing",
        "class Session: demo/sessions.py:4-12 (bases: Base)",
    ]


def _owners(result: SymbolSearch) -> list[str]:
    """``PATH:LINE`` of each match."""
    return [line.partition("-")[0] for line in result.lines]


@pytest.mark.parametrize("symbol", ["Session.close", "demo.Session.close"])
def test_inherited_member(tmp_path: Path, symbol: str) -> None:
    result = _search(tmp_path, DEMO, symbol)
    assert result.lines == ["demo/sessions.py:2-2: def Base.close(self)"]
    assert result.notes == ["demo.sessions.Session inherits close from demo.sessions.Base"]


@pytest.mark.parametrize(
    "head",
    [
        "from .base import Base\nclass Child(Base): ...\n",
        "from .base import Base as B\nclass Child(B[int]): ...\n",
        "from . import base\nclass Child(base.Base): ...\n",
        "import demo.base\nclass Child(demo.base.Base[int]): ...\n",
        "from .base import *\nclass Child(Base): ...\n",
        "from .base import Base\nclass Mid(Base): ...\nclass Child(Mid): ...\n",
        # The name leads back to the class itself.
        "from .base import Base as Child\nclass Child(Child): ...\n",
        "try:\n    from .base import Base\nexcept ImportError:\n    Base = object\n"
        "class Child(Base): ...\n",
    ],
)
def test_inherited_from_another_module(tmp_path: Path, head: str) -> None:
    files = {
        "demo/__init__.py": "",
        "demo/base.py": "class Base:\n    def f(self): ...\n",
        "demo/child.py": head,
        # The same class name elsewhere must not be used.
        "demo/a.py": "class Base:\n    def f(self, wrong): ...\n",
    }
    result = _search(tmp_path, files, "Child.f")
    assert result.lines == ["demo/base.py:2-2: def Base.f(self)"]
    assert result.notes == ["demo.child.Child inherits f from demo.base.Base"]


def test_inherited_through_namespace_package(tmp_path: Path) -> None:
    files = {
        "ns/demo/__init__.py": "",
        "ns/demo/base.py": "class Base:\n    f = 1\n",
        "ns/demo/child.py": "import ns.demo.base\nclass Child(ns.demo.base.Base): ...\n",
    }
    assert _owners(_search(tmp_path, files, "Child.f")) == ["ns/demo/base.py:2"]


@pytest.mark.parametrize(
    ("source", "line"),
    [
        # The diamond: depth first would find A.f.
        ("class A:\n f = 1\nclass B(A): ...\nclass C(A):\n f = 2\nclass D(B, C): ...\n", 5),
        ("class A:\n f = 1\nclass B:\n f = 2\nclass D(B, A): ...\n", 4),
        # No consistent order exists: depth first from the left.
        ("class A:\n f = 1\nclass B(A):\n f = 2\nclass D(A, B): ...\n", 2),
        # ``Exception`` holds back B until Q has been searched.
        (
            "class B:\n f = 1\nclass P(Exception, B): ...\nclass Q(Exception):\n f = 2\n"
            "class D(P, Q): ...\n",
            5,
        ),
        # Python drops the first Generic.
        (
            "from typing import Generic\nclass A(Generic[T]):\n f = 1\n"
            "class B(A[T]):\n f = 2\nclass C(A[T]): ...\nclass D(Generic[T], C[T], B[T]): ...\n",
            5,
        ),
        # A later definition replaces an earlier one.
        (
            "class A:\n f = 1\nclass A(A):\n f = 2\nclass D(A): ...\nclass A:\n f = 3\n",
            4,
        ),
    ],
)
def test_resolution_order(tmp_path: Path, source: str, line: int) -> None:
    result = _search(tmp_path, {"demo.py": source}, "D.f")
    assert _owners(result) == [f"demo.py:{line}"]
    assert len(result.notes) == 1


def test_direct_definition_wins_over_inherited(tmp_path: Path) -> None:
    files = {
        "demo/__init__.py": "",
        "demo/a.py": "class Base:\n f = 1\nclass Child(Base): ...\n",
        "demo/b.py": "class Child:\n f = 2\n",
    }
    result = _search(tmp_path, files, "Child.f")
    assert (_owners(result), result.notes) == (["demo/b.py:2"], [])
    assert _owners(_search(tmp_path, files, "demo.a.Child.f")) == ["demo/a.py:2"]


def test_same_named_classes_inherit_separately(tmp_path: Path) -> None:
    source = "class {0}:\n f = 1\nclass Child({0}): ...\n"
    files = {
        "demo/__init__.py": "",
        "demo/a.py": source.format("A"),
        "demo/b.py": source.format("B"),
    }
    result = _search(tmp_path, files, "Child.f")
    assert _owners(result) == ["demo/a.py:2", "demo/b.py:2"]
    assert result.notes == [
        "demo.a.Child inherits f from demo.a.A",
        "demo.b.Child inherits f from demo.b.B",
    ]


def test_inheritance_cycle_ends(tmp_path: Path) -> None:
    files = {
        "demo/__init__.py": "",
        "demo/a.py": "from .b import B\nclass A(B): ...\nclass Self(Self): ...\n",
        "demo/b.py": "from .a import A\nclass B(A):\n f = 1\n",
    }
    assert _owners(_search(tmp_path, files, "A.f")) == ["demo/b.py:3"]
    assert _search(tmp_path, files, "A.missing").lines == []
    assert _search(tmp_path, files, "Self.f").lines == []


@pytest.mark.parametrize(
    ("head", "base", "text"),
    [
        ("from other import Ext", "Ext", "other.Ext"),
        ("import other.api", "other.api.Ext[int]", "other.api.Ext"),
        ("", "make(int)", "make(int)"),
        ("Alias = Base", "Alias", "Alias"),
        ("class Outer:\n    class Inner: ...", "Outer.Inner", "Outer.Inner"),
        ("", "Undefined", "Undefined"),
    ],
)
def test_notes_base_that_cannot_be_followed(
    tmp_path: Path, head: str, base: str, text: str
) -> None:
    source = f"class Base:\n f = 1\n{head}\nclass Child({base}, Base): ...\n"
    result = _search(tmp_path, {"demo.py": source}, "Child.f")
    assert _owners(result) == ["demo.py:2"]
    assert result.notes == [
        "demo.Child inherits f from demo.Base",
        "demo.Child may get f from a base class that comes earlier "
        f"and could not be followed: {text}",
    ]


@pytest.mark.parametrize(
    ("head", "bases"),
    [
        ("from other import Ext", "Base, Ext"),  # comes later
        ("", "str, Base"),
        ("from typing import Protocol", "Protocol[T], Base"),
        ("import collections.abc", "collections.abc.Mapping, Base"),
        ("from typing_extensions import TypedDict", "TypedDict, Base"),
    ],
)
def test_no_note_for_later_or_standard_base(tmp_path: Path, head: str, bases: str) -> None:
    source = f"class Base:\n f = 1\n{head}\nclass Child({bases}): ...\n"
    result = _search(tmp_path, {"demo.py": source}, "Child.f")
    assert _owners(result) == ["demo.py:2"]
    assert result.notes == ["demo.Child inherits f from demo.Base"]


def test_inherited_by_nested_class(tmp_path: Path) -> None:
    source = (
        "class Base:\n f = 1\n"
        "class Outer:\n class Base:\n  f = 2\n class Inner(Base): ...\n"
        "class Other:\n class Base(Base): ...\n"
    )
    files = {"demo.py": source}
    assert _owners(_search(tmp_path, files, "Inner.f")) == ["demo.py:5"]
    assert _owners(_search(tmp_path, files, "Other.Base.f")) == ["demo.py:2"]


def test_inherited_from_implementation_and_stub(tmp_path: Path) -> None:
    base = "class Base:\n    def f(self{}): ...\n"
    child = "from .base import Base\nclass Child(Base): ...\n"
    files = {
        "demo/__init__.py": "",
        "demo/base.py": base.format(""),
        "demo/base.pyi": base.format(", a: int"),
        "demo/child.py": child,
        "demo/child.pyi": child,
        "demo/only.py": child.replace("Child", "Only"),
    }
    result = _search(tmp_path, files, "Child.f")
    assert result.lines == [
        "demo/base.py:2-2: def Base.f(self)",
        "demo/base.pyi:2-2: def Base.f(self, a: int)",
    ]
    assert result.notes == ["demo.child.Child inherits f from demo.base.Base"]
    assert _owners(_search(tmp_path, files, "Only.f")) == ["demo/base.py:2"]
    # Both children lead to the same definition.
    (tmp_path / "demo/base.pyi").unlink()
    assert _owners(_search(tmp_path, {}, "Child.f")) == ["demo/base.py:2"]


@pytest.mark.parametrize("symbol", ["f", "demo.f"])
def test_reports_overloads_and_stub(tmp_path: Path, symbol: str) -> None:
    files = {
        "demo/__init__.py": "def f(a): ...\n",
        "demo/__init__.pyi": "@overload\ndef f(a: int): ...\n@overload\ndef f(a: str): ...\n",
    }
    assert _search(tmp_path, files, symbol).lines == [
        "demo/__init__.py:1-1: def f(a)",
        "demo/__init__.pyi:2-2: def f(a: int)",
        "demo/__init__.pyi:4-4: def f(a: str)",
    ]


def test_order_public_private_tests(tmp_path: Path) -> None:
    source = "def f(): ...\n"
    files = {
        "demo/__init__.py": "",
        "demo/_a.py": source,
        "demo/tests/b.py": source,
        "demo/z.py": source,
    }
    paths = [line.partition(":")[0] for line in _search(tmp_path, files, "f").lines]
    assert paths == ["demo/z.py", "demo/_a.py", "demo/tests/b.py"]


def test_dunder_is_not_private(tmp_path: Path) -> None:
    source = "class {}:\n    def __init__(self): ...\n"
    files = {
        "demo/__init__.py": "",
        "demo/_a.py": source.format("A"),
        "demo/z.py": source.format("Z"),
    }
    assert "Z.__init__" in _search(tmp_path, files, "__init__").lines[0]


def test_match_limit(tmp_path: Path) -> None:
    result = _search(tmp_path, {"demo.py": "x = 1\n" * (SYMBOL_MATCH_LIMIT + 3)}, "x")
    assert len(result.lines) == SYMBOL_MATCH_LIMIT
    assert result.notes == ["3 more matches not shown"]


def test_long_signature_drops_annotations(tmp_path: Path) -> None:
    note = "x" * SYMBOL_SIGNATURE_LIMIT
    result = _search(tmp_path, {"demo.py": f"def f(a: Doc('{note}'), b=1): ...\n"}, "f")
    assert result.lines == ["demo.py:1-1: def f(a, b=1) (annotations omitted)"]


def test_counts_unparsed_files(tmp_path: Path) -> None:
    files = {"demo/__init__.py": "def f(): ...\n", "demo/bad.py": "def f(:\n"}
    result = _search(tmp_path, files, "f")
    assert len(result.lines) == 1
    assert result.notes == ["1 files could not be parsed and were skipped"]


def test_non_ascii_name_in_other_encoding(tmp_path: Path) -> None:
    (tmp_path / "demo.py").write_bytes("# coding: cp932\ndef 取得(): ...\n".encode("cp932"))
    assert _search(tmp_path, {}, "取得").lines == ["demo.py:2-2: def 取得()"]


@pytest.mark.parametrize("symbol", ["", "a..b", "a b", "a.", "1a", "a:b"])
def test_invalid_symbol(tmp_path: Path, symbol: str) -> None:
    session = FakeSession()
    with pytest.raises(UsageError):
        run_inspect("demo", symbol=symbol, output_dir=tmp_path, session=session)
    assert session.calls == []


def test_symbol_rejects_import(tmp_path: Path) -> None:
    session = FakeSession()
    with pytest.raises(UsageError, match="--import"):
        run_inspect("demo", symbol="f", do_import=True, output_dir=tmp_path, session=session)
    assert session.calls == []


def _run(tmp_path: Path, symbol: str, size: int | None = None) -> InspectOutcome:
    wheel = build_wheel_bytes(extra_files={"demo/api.py": "def f(): ...\n"})
    session = FakeSession()
    session.add_json(json_url("demo"), project_payload(wheel=wheel, size=size))
    session.add_bytes(f"https://files.example.test/{wheel_filename()}", wheel)
    return run_inspect("demo", symbol=symbol, output_dir=tmp_path, session=session)


def test_run_inspect_fresh_and_cached(tmp_path: Path) -> None:
    for _ in range(2):
        outcome = _run(tmp_path, "f")
        assert outcome.exit_code == EXIT_SUCCESS
        assert outcome.search is not None
        tree = (tmp_path / "demo" / "1.0.0" / "tree").as_posix()
        assert outcome.search.lines == [f"{tree}/demo/api.py:1-1: def f()"]


def test_run_inspect_no_match(tmp_path: Path) -> None:
    outcome = _run(tmp_path, "missing")
    assert outcome.exit_code == EXIT_SYMBOL_NOT_FOUND
    assert outcome.index_path is not None and outcome.index_path.is_file()


def test_run_inspect_metadata_only(tmp_path: Path) -> None:
    outcome = _run(tmp_path, "f", size=99_000_000)
    assert outcome.exit_code == EXIT_METADATA_ONLY
    assert outcome.search is None


@pytest.mark.parametrize(
    ("code", "search"),
    [
        (EXIT_SYMBOL_NOT_FOUND, SymbolSearch([], ["symbol not found: f"])),
        (EXIT_METADATA_ONLY, None),
    ],
)
def test_cli_keeps_stdout_empty(monkeypatch, capsys, code: int, search) -> None:
    outcome = InspectOutcome(code, Path("out/index.md"), search)
    monkeypatch.setattr("pyinspect_cli.run_inspect", lambda *_a, **_k: outcome)
    assert main(["demo", "--symbol", "f"]) == code
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "index: out/index.md" in captured.err


def test_cli_writes_utf8_to_a_legacy_pipe(monkeypatch) -> None:
    line = "demo.py:1-1: variable x = '\u00e9\U0001f600'"
    outcome = InspectOutcome(EXIT_SUCCESS, Path("index.md"), SymbolSearch([line], []))
    monkeypatch.setattr("pyinspect_cli.run_inspect", lambda *_a, **_k: outcome)
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp932"))
    assert main(["demo", "--symbol", "x"]) == EXIT_SUCCESS
    sys.stdout.flush()
    assert raw.getvalue().decode("utf-8").splitlines() == [line]
