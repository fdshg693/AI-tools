from __future__ import annotations

import warnings
from pathlib import Path

import pytest

from pyinspect_core.config import SURFACE_LINE_LIMIT, SURFACE_NAME_LIMIT
from pyinspect_core.inspect import run_inspect
from pyinspect_core.layout import find_roots
from pyinspect_core.surface import SourceTree, Surface, format_surface
from wheel_fixtures import FakeSession, build_wheel_bytes, json_url, project_payload, wheel_filename


def _write(tree: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = tree / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _surface(tree: Path, files: dict[str, str], root: int = 0) -> Surface:
    _write(tree, files)
    return SourceTree(tree).surface(find_roots(tree)[root])


def _names(surface: Surface) -> list[str]:
    return [item.name for item in surface.names]


def _where(surface: Surface) -> dict[str, str]:
    result = {}
    for item in surface.names:
        target = item.target
        line = f":{target.definition.line}" if target.definition else ""
        result[item.name] = f"{target.path}{line}" if target.is_found else target.kind
    return result


@pytest.mark.parametrize(
    "source",
    [
        "__all__ = ['a', 'b', 'c']",
        "__all__: list[str] = ['a', 'b', 'c']",
        "__all__ = ('a',) + ('b', 'c')",
        "__all__ = ['a']\n__all__ += ['b', 'c']",
        "__all__ = ['a']\n__all__.append('b')\n__all__.extend(('c',))",
        "__all__ = ['a']\n__all__ = __all__ + ['b', 'c']",
        "__all__ = ['a', *['b', 'c']]",
        "__all__ = ['old']\n__all__ = ['a', 'b', 'c']",
        "if X:\n    __all__ = ['a']\nelse:\n    __all__ = ['b', 'c']",
    ],
)
def test_static_all(tmp_path: Path, source: str) -> None:
    surface = _surface(tmp_path, {"demo/__init__.py": f"def other(): ...\n{source}\n"})
    assert _names(surface) == ["a", "b", "c"]
    assert surface.from_all
    assert surface.partial == []


@pytest.mark.parametrize(
    "source",
    [
        "__all__ = list(set(x.__all__))",
        "__all__ = [n for n in dir()]",
        "__all__ += sub.__all__",
        "__all__, other = make()",
        "__all__ = []\n__all__.remove('a')",
        "__all__ = []\nfor n in names:\n    __all__.append(n)",
        "__all__: list[str]",
    ],
)
def test_dynamic_all_is_partial(tmp_path: Path, source: str) -> None:
    surface = _surface(tmp_path, {"demo/__init__.py": f"def shown(): ...\n{source}\n"})
    assert "shown" in _names(surface)
    assert not surface.from_all
    assert surface.partial == [("demo/__init__.py", "`__all__` is computed at run time")]


def test_reading_all_does_not_make_it_partial(tmp_path: Path) -> None:
    source = "__all__ = ['a']\nfor n in __all__:\n    print(n)\ndef __dir__(): return __all__\n"
    assert _surface(tmp_path, {"demo/__init__.py": source}).partial == []


def test_without_all_lists_definitions_and_reexports(tmp_path: Path) -> None:
    surface = _surface(
        tmp_path,
        {
            "demo/__init__.py": (
                "import sys\n"
                "from typing import Any\n"
                "from ext import status as status\n"
                "from ext import thing as renamed\n"
                "from .core import run, _hidden\n"
                "from . import core\n"
                "VALUE = 1\n"
                "_private = 2\n"
                "temp = 3\n"
                "del temp\n"
                "if sys.platform:\n    def conditional(): ...\n"
                "try:\n    import fast\nexcept ImportError:\n    class Fallback: ...\n"
            ),
            "demo/core.py": "\ndef run(): ...\ndef _hidden(): ...\n",
        },
    )
    assert _where(surface) == {
        "status": "external",
        "run": "demo/core.py:2",
        "core": "demo/core.py",
        "VALUE": "demo/__init__.py:7",
        "conditional": "demo/__init__.py:12",
        "Fallback": "demo/__init__.py:16",
    }
    assert surface.partial == []


def test_relative_imports_from_package_and_module(tmp_path: Path) -> None:
    surface = _surface(
        tmp_path,
        {
            "demo/__init__.py": "from .sub import a, b, c\n",
            "demo/sub/__init__.py": "from .mod import a\nfrom ..top import b\nfrom .mod import c\n",
            "demo/sub/mod.py": "def a(): ...\nfrom .sibling import c\n",
            "demo/sub/sibling.py": "def c(): ...\n",
            "demo/top.py": "def b(): ...\n",
        },
    )
    assert _where(surface) == {
        "a": "demo/sub/mod.py:1",
        "b": "demo/top.py:1",
        "c": "demo/sub/sibling.py:1",
    }


def test_star_imports(tmp_path: Path) -> None:
    surface = _surface(
        tmp_path,
        {
            "demo/__init__.py": "from .a import *\nfrom .b import *\nfrom ext import *\n",
            "demo/a.py": "__all__ = ['x', '_y']\ndef x(): ...\ndef _y(): ...\ndef z(): ...\n",
            "demo/b.py": "import os\nfrom .a import z\ndef w(): ...\n",
        },
    )
    assert _where(surface) == {
        "x": "demo/a.py:2",
        "_y": "demo/a.py:3",
        "z": "demo/a.py:4",
        "w": "demo/b.py:3",
    }
    assert surface.partial == [("demo/__init__.py", "`from ext import *` cannot be expanded")]


def test_cycles_end(tmp_path: Path) -> None:
    surface = _surface(
        tmp_path,
        {
            "demo/__init__.py": "from .a import lost\nfrom .a import *\nfrom . import a\n",
            "demo/a.py": "from .b import lost\nfrom .b import *\n",
            "demo/b.py": "from .a import lost\nfrom .a import *\ndef found(): ...\n",
        },
    )
    assert _where(surface) == {
        "lost": "unresolved",
        "a": "demo/a.py",
        "found": "demo/b.py:3",
    }


def test_type_checking_and_module_getattr(tmp_path: Path) -> None:
    source = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    from .main import Model\n"
        "def __getattr__(name): ...\n"
    )
    files = {"demo/__init__.py": source, "demo/main.py": "class Model: ...\n"}
    surface = _surface(tmp_path, files)
    assert _where(surface) == {"Model": "demo/main.py:1"}
    assert surface.partial == [("demo/__init__.py", "`__getattr__` may provide more names")]
    # A static __all__ is complete whatever __getattr__ does.
    files["demo/__init__.py"] = source + "__all__ = ['Model', 'Lazy']\n"
    surface = _surface(tmp_path, files)
    assert _where(surface) == {"Model": "demo/main.py:1", "Lazy": "unresolved"}
    assert surface.partial == []


def test_stub_is_used_when_the_implementation_has_no_definition(tmp_path: Path) -> None:
    surface = _surface(
        tmp_path,
        {
            "demo/__init__.py": "from ._c import fast, gone\nfrom ._d import only\nfrom .m import f\n",
            "demo/_c.pyi": "\ndef fast() -> int: ...\n",
            "demo/_c.cp313-win_amd64.pyd": "",
            "demo/_d.abi3.so": "",
            "demo/m.py": "def f(): ...\n",
            "demo/m.pyi": "\n\ndef f() -> int: ...\n",
        },
    )
    assert _where(surface) == {
        "fast": "demo/_c.pyi:2",
        "gone": "compiled",
        "only": "compiled",
        "f": "demo/m.py:1",
    }


def test_stub_only_distribution(tmp_path: Path) -> None:
    surface = _surface(
        tmp_path,
        {
            "demo-stubs/__init__.pyi": (
                "from .api import get as get, hidden\nfrom demo.api import put as put\n"
            ),
            "demo-stubs/api.pyi": "def get(): ...\ndef hidden(): ...\ndef put(): ...\n",
        },
    )
    assert _where(surface) == {"get": "demo-stubs/api.pyi:1", "put": "demo-stubs/api.pyi:3"}


def test_import_from_another_root_and_namespace(tmp_path: Path) -> None:
    surface = _surface(
        tmp_path,
        {
            "ns/one/__init__.py": "from ns.two import f\nfrom ns.other import g as g\n",
            "ns/two/__init__.py": "def f(): ...\n",
        },
    )
    assert _where(surface) == {"f": "ns/two/__init__.py:1", "g": "external"}


def test_lookup_is_case_sensitive(tmp_path: Path) -> None:
    surface = _surface(
        tmp_path,
        {"demo/__init__.py": "from . import Session\n", "demo/session.py": "x = 1\n"},
    )
    assert _where(surface) == {"Session": "unresolved"}


def test_unparsable_files_are_reported(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "demo/__init__.py": "from .bad import x\nfrom .nul import y\nfrom .deep import z\nOK = 1\n",
            "demo/bad.py": "def (:\n",
            "demo/nul.py": "a = 1\0\n",
            "demo/deep.py": "a = " + "(" * 5000 + ")" * 5000 + "\n",
            "other/__init__.py": "def (:\n",
        },
    )
    lines = format_surface(tmp_path, find_roots(tmp_path), prefix="tree/")
    text = "\n".join(lines)
    assert "- OK: tree/demo/__init__.py:4-4 variable OK = 1" in lines
    assert "- x: definition not found" in lines
    assert "- Partial: tree/other/__init__.py: could not be parsed" in lines
    for name in ("demo/bad", "demo/nul", "demo/deep", "other/__init__"):
        assert f"- Not parsed: tree/{name}.py (" in text


def test_declared_encoding_and_no_warnings(tmp_path: Path) -> None:
    pkg = tmp_path / "demo"
    pkg.mkdir()
    (pkg / "__init__.py").write_bytes(
        "# -*- coding: cp932 -*-\nNAME = '日本'\nPATTERN = '\\d'\n".encode("cp932")
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        lines = format_surface(tmp_path, find_roots(tmp_path))
    assert "- NAME: demo/__init__.py:2-2 variable NAME = '日本'" in lines


def test_signatures(tmp_path: Path) -> None:
    long_type = "Annotated[int, '" + "x" * 200 + "']"
    _write(
        tmp_path,
        {
            "demo/__init__.py": (
                "from typing import overload\n"
                "async def go(a, /, b: int = 1, *args, c='x', **kw) -> str: ...\n"
                "class C(Base, metaclass=M): ...\n"
                "class D: ...\n"
                "@overload\ndef o(a: int): ...\n"
                "@overload\ndef o(a: str): ...\n"
                "def o(a): ...\n"
                f"def long(a: {long_type}, *, b: int = 2): ...\n"
                f"BIG = '{'y' * 300}'\n"
            )
        },
    )
    lines = format_surface(tmp_path, find_roots(tmp_path))
    at = "demo/__init__.py"
    assert f"- go: {at}:2-2 async def go(a, /, b: int=1, *args, c='x', **kw) -> str" in lines
    assert f"- C: {at}:3-3 class C(Base, metaclass=M)" in lines
    assert f"- D: {at}:4-4 class D" in lines
    assert f"- o: {at}:6-6 def o(a: int) (3 definitions)" in lines
    assert f"- long: {at}:10-10 def long(a, *, b=2) (annotations omitted)" in lines
    big = next(line for line in lines if line.startswith("- BIG"))
    assert len(big) == SURFACE_LINE_LIMIT
    assert big.endswith("...")


def test_only_the_display_is_truncated(tmp_path: Path) -> None:
    total = SURFACE_NAME_LIMIT + 5
    source = "".join(f"v{i} = {i}\n" for i in range(total))
    surface = _surface(tmp_path, {"demo/__init__.py": source})
    assert len(surface.names) == total
    lines = format_surface(tmp_path, find_roots(tmp_path))
    assert f"- Names: {total} (from definitions and re-exports)" in lines
    assert lines[-1] == f"- (truncated: showing {SURFACE_NAME_LIMIT} of {total} names)"


def test_no_roots(tmp_path: Path) -> None:
    assert format_surface(tmp_path / "missing", []) == ["- (none)"]


def test_index_has_surface_after_fetch_and_cache_hit(tmp_path: Path) -> None:
    content = build_wheel_bytes()
    session = FakeSession()
    session.add_json(json_url("demo"), project_payload(wheel=content))
    session.add_bytes(f"https://files.example.test/{wheel_filename()}", content)
    expected = "- VALUE: tree/demo/__init__.py:1-1 variable VALUE = 1"
    first = run_inspect("demo", output_dir=tmp_path, session=session)
    assert expected in first.index_path.read_text(encoding="utf-8")
    first.index_path.write_text("# old format\n", encoding="utf-8")
    second = run_inspect("demo", output_dir=tmp_path, session=session)
    assert expected in second.index_path.read_text(encoding="utf-8")
