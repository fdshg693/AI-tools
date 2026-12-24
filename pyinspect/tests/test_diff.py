from __future__ import annotations

from pathlib import Path

import pytest

from pyinspect_cli import main
from pyinspect_core.config import (
    DIFF_BYTE_LIMIT,
    DIFF_MEMBER_LIMIT,
    DIFF_SIGNATURE_LIMIT,
    EXIT_METADATA_ONLY,
    EXIT_SUCCESS,
    EXIT_USAGE,
)
from pyinspect_core.diff import _excerpts
from pyinspect_core.inspect import InspectOutcome, run_inspect
from pyinspect_core.pypi import NotFoundError, UsageError
from wheel_fixtures import (
    FakeSession,
    build_sdist_bytes,
    build_wheel_bytes,
    json_url,
    project_payload,
    sdist_payload,
    wheel_filename,
)

FILES = "https://files.example.test/"


def _add(
    session: FakeSession,
    version: str,
    files: dict[str, str],
    *,
    tag: str = "py3-none-any",
    latest: bool = False,
    **kwargs,
) -> None:
    wheel = build_wheel_bytes(version=version, modules=["base"], tag=tag, extra_files=files)
    name = wheel_filename(version=version, tag=tag)
    payload = project_payload(version=version, wheel=wheel, filename=name, **kwargs)
    session.add_json(json_url("demo", version), payload)
    if latest:
        session.add_json(json_url("demo"), payload)
    session.add_bytes(FILES + name, wheel)


def _pair(old: dict[str, str], new: dict[str, str]) -> FakeSession:
    session = FakeSession()
    _add(session, "1.9.0", old)
    _add(session, "1.10.0", new, latest=True)
    return session


def _diff(
    tmp_path: Path, session: FakeSession, spec: str = "demo==1.9.0", other: str = "1.10.0", **kwargs
) -> InspectOutcome:
    return run_inspect(spec, diff=other, output_dir=tmp_path, session=session, **kwargs)


def _text(outcome: InspectOutcome) -> str:
    assert outcome.index_path is not None
    return outcome.index_path.read_text(encoding="utf-8")


def _section(text: str, name: str) -> str:
    return text.partition(f"\n## {name}\n")[2].partition("\n## ")[0]


@pytest.mark.parametrize(
    ("spec", "other"), [("demo==1.9.0", "1.10"), ("demo==1.10.0", "1.9.0"), ("demo", "1.9.0")]
)
def test_direction_is_old_to_new(tmp_path: Path, spec: str, other: str) -> None:
    session = _pair({"demo/__init__.py": ""}, {"demo/__init__.py": "def f(): ...\n"})
    session.routes[json_url("demo", "1.10")] = session.routes[json_url("demo", "1.10.0")]
    outcome = _diff(tmp_path, session, spec, other)
    assert outcome.exit_code == EXIT_SUCCESS
    assert outcome.index_path == tmp_path / "demo" / "diff" / "1.9.0..1.10.0.md"
    text = _text(outcome)
    assert text.startswith("# demo 1.9.0 -> 1.10.0\n")
    assert "#### Added (1)\n\n- f: demo/__init__.py:1-1 def f()" in _section(text, "Public names")
    assert "## Notes" not in text


def test_metadata(tmp_path: Path) -> None:
    session = FakeSession()
    _add(session, "1.0", {}, requires_python=">=3.8", requires_dist=["Same (>=1)", "gone", "up>=1"])
    _add(session, "2.0", {}, requires_python=">=3.9", requires_dist=["same>=1", "up>=2", "new"])
    section = _section(_text(_diff(tmp_path, session, "demo==1.0", "2.0")), "Metadata")
    assert section.split("\n")[1:-1] == [
        "- Requires-Python: >=3.8 -> >=3.9",
        "- Requires-Dist:",
        "  - removed: gone",
        "  - removed: up>=1",
        "  - added: up>=2",
        "  - added: new",
    ]


def test_files(tmp_path: Path) -> None:
    old = {
        "demo/__init__.py": "",
        "demo/same_size.py": "A = 1\n",
        "demo/gone.py": "",
        "demo/tests/test_a.py": "",
        "demo-1.9.0.data/scripts/run": "x",
    }
    new = {
        "demo/__init__.py": "",
        "demo/same_size.py": "A = 2\n",
        "demo/fresh.py": "",
        "demo/tests/test_a.py": "changed",
        "demo/tests/test_b.py": "",
        "demo-1.10.0.data/scripts/run": "x",
    }
    section = _section(_text(_diff(tmp_path, _pair(old, new))), "Files")
    assert [line for line in section.splitlines() if line] == [
        "#### Added (1)",
        "- demo/fresh.py (0 bytes)",
        "#### Removed (1)",
        "- demo/gone.py (0 bytes)",
        "#### Changed (1)",
        "- demo/same_size.py (6 -> 6 bytes)",
        "- Files in test directories: 1 added, 0 removed, 1 changed",
    ]


def test_public_names(tmp_path: Path) -> None:
    overload = "@overload\ndef o(a: int): ...\n@overload\ndef o(a: {}): ...\n"
    old = {
        "demo/__init__.py": "from .impl import moved\ndef gone(): ...\ndef f(a): ...\n"
        + overload.format("str"),
        "demo/impl.py": "def moved(): ...\n",
        "old_mod.py": "",
    }
    new = {
        "demo/__init__.py": "\n\nfrom .impl import moved\ndef f(a, b=1): ...\n"
        + overload.format("bytes"),
        "demo/impl.py": "\n\ndef moved(): ...\n",
        "new_mod.py": "",
    }
    section = _section(_text(_diff(tmp_path, _pair(old, new))), "Public names")
    assert "#### Added" not in section
    assert "#### Removed (1)\n\n- gone: demo/__init__.py:2-2 def gone()\n" in section
    assert "#### Changed (2)" in section
    assert (
        "- f\n  - 1.9.0: demo/__init__.py:3-3 def f(a)\n"
        "  - 1.10.0: demo/__init__.py:4-4 def f(a, b=1)\n"
    ) in section
    assert "def o(a: int); def o(a: bytes)" in section
    assert "- moved" not in section
    assert "### old_mod\n\n- Only in 1.9.0" in section
    assert "### new_mod\n\n- Only in 1.10.0" in section
    assert "Partial" not in section


def test_partial_names_are_marked(tmp_path: Path) -> None:
    old = {"demo/__init__.py": "def f(): ...\n"}
    new = {"demo/__init__.py": "def __getattr__(name): ...\n"}
    section = _section(_text(_diff(tmp_path, _pair(old, new))), "Public names")
    assert "- Partial (1.10.0): demo/__init__.py: `__getattr__`" in section
    assert "Partial (1.9.0)" not in section
    assert "not certain" in section


def test_different_basis_is_noted(tmp_path: Path) -> None:
    old = {"demo/__init__.py": "def f(): ...\ndef g(): ...\n"}
    new = {"demo/__init__.py": "__all__ = ['f']\ndef f(): ...\ndef g(): ...\n"}
    section = _section(_text(_diff(tmp_path, _pair(old, new))), "Public names")
    assert "- Names: 2 from definitions and re-exports -> 1 from `__all__`" in section
    assert "- Only one version has a readable `__all__`" in section
    assert "#### Removed (1)" in section


def test_long_signatures_show_the_difference() -> None:
    same = "x" * DIFF_SIGNATURE_LIMIT
    old, new = _excerpts(f"{same}OLD{same}", f"{same}NEW{same}")
    assert "OLD" in old and "NEW" in new
    assert max(len(old), len(new)) <= DIFF_SIGNATURE_LIMIT + 6
    assert _excerpts("a", "b") == ("a", "b")


def test_wheel_against_sdist_is_noted(tmp_path: Path) -> None:
    session = FakeSession()
    content = build_sdist_bytes(
        {"demo-1.0/PKG-INFO": "Name: demo\n", "demo-1.0/src/demo/__init__.py": "def f(): ...\n"}
    )
    name = "demo-1.0.tar.gz"
    session.add_json(json_url("demo", "1.0"), sdist_payload(content, filename=name, version="1.0"))
    session.add_bytes(FILES + name, content)
    _add(session, "2.0", {"demo/__init__.py": "def f(): ...\n"})
    outcome = _diff(tmp_path, session, "demo==1.0", "2.0")
    assert outcome.exit_code == EXIT_SUCCESS
    notes = _section(_text(outcome), "Notes")
    assert "1.0 is an sdist and 2.0 is a wheel" in notes
    assert "no dependencies for 1.0" in notes
    assert "PKG-INFO" not in _section(_text(outcome), "Files")


def test_different_wheel_tags_are_noted(tmp_path: Path) -> None:
    session = FakeSession()
    _add(session, "1.0", {}, tag="cp39-cp39-win32")
    _add(session, "2.0", {})
    notes = _section(_text(_diff(tmp_path, session, "demo==1.0", "2.0")), "Notes")
    assert "cp39-cp39-win32 and py3-none-any" in notes


def test_metadata_only_compares_metadata(tmp_path: Path) -> None:
    session = FakeSession()
    _add(session, "1.0", {})
    _add(session, "2.0", {}, size=10**9, requires_dist=["new"])
    outcome = _diff(tmp_path, session, "demo==1.0", "2.0")
    assert outcome.exit_code == EXIT_METADATA_ONLY
    text = _text(outcome)
    assert "2.0 has no files here (metadata-only:over-size)" in text
    assert "  - added: new" in text
    assert "## Files" not in text and "## Public names" not in text


@pytest.mark.parametrize(("spec", "other"), [("demo==1.9.0", "3.0"), ("demo==3.0", "1.9.0")])
def test_missing_version_writes_nothing(tmp_path: Path, spec: str, other: str) -> None:
    with pytest.raises(NotFoundError):
        _diff(tmp_path, _pair({}, {}), spec, other)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("spec", "other", "kwargs"),
    [
        ("demo==1.10.0", "1.10", {}),
        ("demo", "1.10.0", {}),
        ("demo", "demo==1.9.0", {}),
        ("demo", "", {}),
        ("demo", "1.9.0", {"do_import": True}),
        ("demo", "1.9.0", {"symbol": "f"}),
    ],
)
def test_usage_errors(tmp_path: Path, spec: str, other: str, kwargs: dict) -> None:
    session = _pair({}, {})
    with pytest.raises(UsageError):
        _diff(tmp_path, session, spec, other, **kwargs)
    assert list(tmp_path.iterdir()) == []


def test_cached_versions_need_no_network(tmp_path: Path) -> None:
    session = _pair({}, {})
    _diff(tmp_path, session)
    offline = FakeSession()
    assert _diff(tmp_path, offline).exit_code == EXIT_SUCCESS
    assert offline.calls == []
    session.calls.clear()
    _diff(tmp_path, session, refresh=True)
    assert session.calls == [json_url("demo", "1.9.0"), json_url("demo", "1.10.0")]


def test_cli_prints_the_diff_path(monkeypatch, capsys, tmp_path: Path) -> None:
    path = tmp_path / "1.0..2.0.md"

    def fake_run(_specifier, **kwargs):
        assert kwargs["diff"] == "2.0"
        return InspectOutcome(EXIT_METADATA_ONLY, path)

    monkeypatch.setattr("pyinspect_cli.run_inspect", fake_run)
    assert main(["demo==1.0", "--diff", "2.0"]) == EXIT_METADATA_ONLY
    assert capsys.readouterr().out == f"{path.as_posix()}\n"


def test_cli_rejects_diff_with_symbol(capsys) -> None:
    assert main(["demo", "--diff", "1.0", "--symbol", "f"]) == EXIT_USAGE
    assert "--diff" in capsys.readouterr().err


def _members(tmp_path: Path, old: dict[str, str], new: dict[str, str]) -> str:
    text = _section(_text(_diff(tmp_path, _pair(old, new))), "Public names")
    # The ``demo`` root only; the wheel has other files.
    return text.partition("### demo\n")[2].partition("\n### ")[0]


def _one(tmp_path: Path, old: str, new: str) -> str:
    return _members(tmp_path, {"demo/__init__.py": old}, {"demo/__init__.py": new})


def test_members_added_removed_changed(tmp_path: Path) -> None:
    old = (
        "class C:\n    def __init__(self, a, b): ...\n    def gone(self): ...\n"
        "    def same(self): ...\n    def io(self): ...\n    def attr(self): ...\n"
        "    def _private(self): ...\n    __slots__ = ('a',)\nclass Old:\n    x = 1\n"
    )
    new = (
        "\nclass C:\n    def __init__(self, a): ...\n    size: int = 0\n"
        "    def same(self): ...\n    async def io(self): ...\n    attr = 1\n"
        "    def _private(self, a): ...\n    __slots__ = ('b',)\nclass New:\n    x = 1\n"
    )
    section = _one(tmp_path, old, new)
    assert (
        "#### Added members (1)\n\n- C.size: demo/__init__.py:4-4 variable size: int = 0\n"
    ) in section
    assert "#### Removed members (1)\n\n- C.gone: demo/__init__.py:3-3 def gone(self)\n" in section
    assert (
        "#### Changed members (3)\n\n"
        "- C.__init__\n  - 1.9.0: demo/__init__.py:2-2 def __init__(self, a, b)\n"
        "  - 1.10.0: demo/__init__.py:3-3 def __init__(self, a)\n"
        "- C.attr\n  - 1.9.0: demo/__init__.py:6-6 def attr(self)\n"
        "  - 1.10.0: demo/__init__.py:7-7 variable attr = 1\n"
        "- C.io\n  - 1.9.0: demo/__init__.py:5-5 def io(self)\n"
        "  - 1.10.0: demo/__init__.py:6-6 async def io(self)\n"
    ) in section
    for name in ("same", "_private", "__slots__", "Old.x", "New.x"):
        assert name not in section
    assert "No differences" not in section
    assert "could not be followed" not in section


def test_member_moved_to_a_base_is_no_difference(tmp_path: Path) -> None:
    old = "class _Base: ...\nclass C(_Base):\n    def f(self): ...\n"
    new = "class _Base:\n    def f(self): ...\nclass C(_Base): ...\n"
    section = _one(tmp_path, old, new)
    assert "members" not in section
    assert "- No differences" in section


def test_change_in_a_private_base_is_listed_once(tmp_path: Path) -> None:
    names = "ABCDEFGH"
    children = "".join(f"class {name}(Base): ...\n" for name in names)
    init = f"from .base import {', '.join(names)}\n"
    base = "class Base:\n    def f(self{}): ...\n"
    old = {"demo/__init__.py": init, "demo/base.py": base.format("") + children}
    new = {"demo/__init__.py": init, "demo/base.py": base.format(", a") + children}
    section = _members(tmp_path, old, new)
    assert "#### Changed members (1)\n\n- A.f\n" in section
    assert "  - Also in: B, C, D, E, F, and 2 more\n" in section


def test_member_is_listed_under_the_class_that_defines_it(tmp_path: Path) -> None:
    source = "class Z:\n    def f(self{}): ...\nclass A(Z): ...\n"
    section = _one(tmp_path, source.format(""), source.format(", a"))
    assert "#### Changed members (1)\n\n- Z.f\n" in section
    assert "  - Also in: A\n" in section


def test_override_in_one_child_is_its_own_difference(tmp_path: Path) -> None:
    base = "class _Base:\n    def f(self{}): ...\n"
    old = base.format("") + "class A(_Base): ...\nclass B(_Base): ...\nclass C(_Base): ...\n"
    new = (
        base.format(", new")
        + "class A(_Base): ...\nclass B(_Base):\n    def f(self, own): ...\nclass C(_Base): ...\n"
    )
    section = _one(tmp_path, old, new)
    assert "#### Changed members (2)" in section
    a, _, b = section.partition("- B.f\n")
    assert "def f(self, new)\n  - Also in: C\n" in a
    assert "def f(self, own)" in b and "Also in" not in b


def test_aliases_and_other_roots_list_a_member_once(tmp_path: Path) -> None:
    source = "class C:\n    def f(self{}): ...\n"
    shared = {
        "demo/__init__.py": "from .impl import C, C as Alias\n",
        "other.py": "from demo.impl import C as C\n",
        "third.py": "from demo.impl import C as C\nclass D(C): ...\n",
    }
    old = {**shared, "demo/impl.py": source.format("")}
    new = {**shared, "demo/impl.py": source.format(", a")}
    section = _section(_text(_diff(tmp_path, _pair(old, new))), "Public names")
    assert section.count("def f(self, a)") == 1
    assert "#### Changed members (1)\n\n- Alias.f\n" in section
    assert "  - Also in: third.D\n" in section
    for name in ("other", "third"):
        body = section.partition(f"### {name}\n")[2].partition("\n### ")[0]
        assert "- More member differences of these classes are under: demo\n" in body
        assert "No differences" not in body


def test_member_overloads(tmp_path: Path) -> None:
    source = (
        "class C:\n    @overload\n    def f(self, a: int): ...\n"
        "    @overload\n    def f(self, a: {}): ...\n"
    )
    section = _one(tmp_path, source.format("str"), source.format("bytes"))
    assert "def f(self, a: int); def f(self, a: bytes)" in section


def test_disabled_special_method(tmp_path: Path) -> None:
    source = "class _Base:\n    def __hash__(self): ...\nclass C(_Base):\n    {}\n"
    section = _one(tmp_path, source.format("pass"), source.format("__hash__ = None"))
    assert (
        "- C.__hash__\n  - 1.9.0: demo/__init__.py:2-2 def __hash__(self)\n"
        "  - 1.10.0: demo/__init__.py:4-4 variable __hash__ = None\n"
    ) in section


def test_outside_bases_of_different_classes(tmp_path: Path) -> None:
    source = (
        "import enum\nfrom ext import Base\n"
        "class A(Base):\n    {0}\nclass B(enum.Enum):\n    {0}\nclass Same(Base): ...\n"
    )
    old, new = source.format("x = 1"), source.format("y = 1").replace("A(Base)", "A(make())")
    section = _one(tmp_path, old, new)
    assert "- A.y: " in section and "- B.y: " in section
    assert (
        "#### Classes above with base classes that could not be followed (1)\n\n"
        "- A: ext.Base -> make()\n"
    ) in section
    assert "not certain" in section


def test_members_use_the_implementation_not_the_stub(tmp_path: Path) -> None:
    source = "class C:\n    def f(self{}): ...\n"
    old = {"demo/__init__.py": source.format(""), "demo/__init__.pyi": source.format("")}
    new = {"demo/__init__.py": source.format(""), "demo/__init__.pyi": source.format(", a")}
    assert "- No differences" in _members(tmp_path, old, new)


def test_member_limit(tmp_path: Path) -> None:
    body = "".join(f"    x{i} = {i}\n" for i in range(DIFF_MEMBER_LIMIT + 1))
    section = _one(tmp_path, "class C: ...\n", f"class C:\n{body}")
    assert f"#### Added members ({DIFF_MEMBER_LIMIT + 1})" in section
    assert f"- (truncated: showing {DIFF_MEMBER_LIMIT} of {DIFF_MEMBER_LIMIT + 1})" in section


def test_large_diff_keeps_every_name_and_drops_details(tmp_path: Path) -> None:
    count = 150
    pad = "p" * 120

    def source(suffix: str) -> str:
        functions = "".join(f"def f{i:03}({pad}{suffix}): ...\n" for i in range(count))
        methods = "".join(f"    def m{i:03}(self, {pad}{suffix}): ...\n" for i in range(count))
        return f"{functions}class C:\n{methods}"

    gone = f"    def gone(self, {pad}): ...\n"
    outcome = _diff(
        tmp_path,
        _pair({"demo/__init__.py": source("") + gone}, {"demo/__init__.py": source("_new")}),
    )
    text = _text(outcome)
    assert len(text.encode()) <= DIFF_BYTE_LIMIT
    changed = text.partition(f"#### Changed ({count})\n")[2].partition("\n#### ")[0]
    members = text.partition(f"#### Changed members ({count})\n")[2]
    for i in range(count):
        assert f"- f{i:03}\n" in changed
        assert f"- C.m{i:03}\n" in members
    # The public names keep their details first; removed items always keep theirs.
    assert 0 < changed.count("  - 1.10.0: ") < count
    assert f"Details of the first {changed.count('  - 1.10.0: ')} only" in changed
    assert "Details of the first 0 only" in members and "  - 1.10.0: " not in members
    assert "- C.gone: demo/__init__.py:302-302 def gone(self, ppp" in text
