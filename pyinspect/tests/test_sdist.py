from __future__ import annotations

import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest
from pyinspect_core import sdist as sdist_module
from pyinspect_core.config import EXIT_IMPORT_FAILED, EXIT_METADATA_ONLY, EXIT_SUCCESS
from pyinspect_core.importer import ImportResult
from pyinspect_core.inspect import InspectOutcome, run_inspect
from pyinspect_core.layout import find_roots
from pyinspect_core.sdist import SdistError, SdistTooLargeError, extract_sdist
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
TAR = "demo-1.0.0.tar.gz"
W = "demo-1.0.0"
SRC_LAYOUT = {
    f"{W}/PKG-INFO": "Name: demo\n",
    f"{W}/README.md": "# demo\n",
    f"{W}/setup.py": "raise SystemExit('must not run')\n",
    f"{W}/src/demo/__init__.py": "from demo.core import run\n__all__ = ['run']\n",
    f"{W}/src/demo/core.py": "def run(x: int) -> int:\n    return x\n",
    f"{W}/tests/__init__.py": "",
    f"{W}/tests/test_core.py": "def run(): ...\n",
    f"{W}/docs/conf.py": "def run(): ...\n",
}


def _session(content: bytes, *, filename: str = TAR, **kwargs) -> FakeSession:
    session = FakeSession()
    payload = sdist_payload(content, filename=filename, **kwargs)
    session.add_json(json_url("demo"), payload)
    session.add_json(json_url("demo", "1.0.0"), payload)
    session.add_bytes(FILES + filename, content)
    return session


def _text(outcome: InspectOutcome) -> str:
    assert outcome.index_path is not None
    return outcome.index_path.read_text(encoding="utf-8")


def _downloads(session: FakeSession) -> list[str]:
    return [url for url in session.calls if url.startswith(FILES)]


def _archive(tmp_path: Path, content: bytes, name: str = TAR) -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


def _zip(files: dict[str, str], link: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
        if link:
            info = zipfile.ZipInfo(link)
            info.external_attr = 0o120777 << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def _tree(tmp_path: Path, *files: str) -> Path:
    for rel in ("PKG-INFO", *files):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("kind", ["tar", "zip"])
def test_src_layout_is_indexed(tmp_path: Path, kind: str) -> None:
    name = TAR if kind == "tar" else "demo-1.0.0.zip"
    content = build_sdist_bytes(SRC_LAYOUT) if kind == "tar" else _zip(SRC_LAYOUT)
    outcome = run_inspect("demo", output_dir=tmp_path, session=_session(content, filename=name))
    assert outcome.exit_code == EXIT_SUCCESS
    text = _text(outcome)
    assert "- State: fetched:sdist\n" in text
    assert f"- Reason: {name} ({len(content)} bytes)\n" in text
    assert "### demo\n" in text
    assert "- run: tree/src/demo/core.py:1-2 def run(x: int) -> int" in text
    recommended = text.partition("## Recommended paths\n\n")[2].partition("\n\n")[0]
    assert recommended.splitlines() == [
        "- tree/README.md",
        "- tree/src/demo/__init__.py",
        "- tree/PKG-INFO",
    ]
    assert "- tree/tests/ (collapsed: 2 files" in text


def test_symbol_lists_the_package_before_docs_and_tests(tmp_path: Path) -> None:
    session = _session(build_sdist_bytes(SRC_LAYOUT))
    public = run_inspect("demo", symbol="demo.run", output_dir=tmp_path, session=session)
    assert public.search is not None
    assert [line.partition("/tree/")[2] for line in public.search.lines] == [
        "src/demo/core.py:1-2: def run(x: int) -> int"
    ]
    bare = run_inspect("demo", symbol="run", output_dir=tmp_path, session=session)
    assert bare.search is not None
    assert "/tree/src/demo/core.py:" in bare.search.lines[0]
    assert len(bare.search.lines) == 3


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        (["setup.py", "conftest.py", "noxfile.py", "test_mod.py", "mod.py"], ["mod"]),
        (["docs/__init__.py", "examples/a/__init__.py", "demo/__init__.py"], ["demo"]),
        (["tests/__init__.py", "setup.py"], []),
        (["src/mod.py", "setup.py"], ["mod"]),
        # ``src`` with C sources and a helper script is not the package directory.
        (["src/gen.py", "src/a.c", "demo/__init__.py"], ["demo"]),
        (["src/ns/demo/__init__.py", "tools/__init__.py"], ["ns.demo"]),
    ],
)
def test_sdist_roots(tmp_path: Path, files: list[str], expected: list[str]) -> None:
    assert [root.name for root in find_roots(_tree(tmp_path, *files))] == expected


def test_wheel_with_a_src_directory_keeps_its_import_name(tmp_path: Path) -> None:
    tree = _tree(tmp_path, "src/demo/__init__.py", "demo-1.0.dist-info/METADATA")
    assert [root.name for root in find_roots(tree)] == ["src.demo"]


@pytest.mark.parametrize(
    "name", ["../evil.py", f"{W}/../../evil.py", "/evil.py", f"{W}/C:/evil.py", "other/evil.py"]
)
def test_bad_member_paths_are_rejected(tmp_path: Path, name: str) -> None:
    if ":" in name and Path("C:/x").drive == "":
        pytest.skip("a drive letter is an ordinary name here")
    content = build_sdist_bytes({f"{W}/a.py": "", name: "x"})
    dest = tmp_path / "out" / "tree"
    with pytest.raises(SdistError):
        extract_sdist(_archive(tmp_path, content), dest, max_total=1000)
    assert not dest.exists()
    assert not list(tmp_path.rglob("evil.py"))


def test_links_are_skipped_and_counted_also_from_the_cache(tmp_path: Path) -> None:
    content = build_sdist_bytes(
        SRC_LAYOUT, links={f"{W}/link": "../../outside", f"{W}/abs": "/etc/passwd"}
    )
    session = _session(content)
    first = run_inspect("demo==1.0.0", output_dir=tmp_path, session=session)
    assert first.exit_code == EXIT_SUCCESS
    assert f"{TAR} ({len(content)} bytes); links not unpacked: 2\n" in _text(first)
    assert not (first.index_path.parent / "tree" / "link").exists()
    calls = list(session.calls)
    second = run_inspect("demo==1.0.0", output_dir=tmp_path, session=session)
    assert session.calls == calls
    assert _text(second) == _text(first)


def test_zip_link_is_skipped(tmp_path: Path) -> None:
    archive = _archive(tmp_path, _zip({f"{W}/a.py": "x"}, link=f"{W}/link"), "demo-1.0.0.zip")
    assert extract_sdist(archive, tmp_path / "tree", max_total=1000) == 1
    assert [p.name for p in (tmp_path / "tree").iterdir()] == ["a.py"]


@pytest.mark.parametrize("name", [TAR, "demo-1.0.0.zip"])
def test_unpacked_size_is_limited(tmp_path: Path, name: str) -> None:
    files = {f"{W}/a.py": "x" * 600, f"{W}/b.py": "x" * 600}
    content = build_sdist_bytes(files) if name == TAR else _zip(files)
    dest = tmp_path / "tree"
    with pytest.raises(SdistTooLargeError):
        extract_sdist(_archive(tmp_path, content, name), dest, max_total=1000)
    assert not dest.exists()


def test_size_hidden_in_headers_is_limited(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT) as tar:
        info = tarfile.TarInfo(f"{W}/a.py")
        info.pax_headers = {"comment": "x" * 3_000_000}
        tar.addfile(info)
    with pytest.raises(SdistTooLargeError):
        extract_sdist(_archive(tmp_path, buf.getvalue()), tmp_path / "tree", max_total=1000)


def test_too_large_after_unpacking_is_over_size(tmp_path: Path) -> None:
    content = build_sdist_bytes({f"{W}/a.py": "x" * 100_000})
    outcome = run_inspect(
        "demo", output_dir=tmp_path, max_bytes=len(content), session=_session(content)
    )
    assert outcome.exit_code == EXIT_METADATA_ONLY
    assert "metadata-only:over-size" in _text(outcome)
    assert not (outcome.index_path.parent / "tree").exists()


# The archives hold their creation time, so without ids the test names change on every run.
@pytest.mark.parametrize(
    "content",
    [b"not an archive", build_sdist_bytes(SRC_LAYOUT)[:-40], build_sdist_bytes({})],
    ids=["not-an-archive", "truncated", "empty"],
)
def test_broken_archive_leaves_an_index(tmp_path: Path, content: bytes) -> None:
    outcome = run_inspect("demo", output_dir=tmp_path, session=_session(content))
    assert outcome.exit_code == EXIT_METADATA_ONLY
    text = _text(outcome)
    assert "- State: metadata-only:sdist-unextractable\n" in text
    assert f"sdist {TAR} was not unpacked: " in text
    assert not (outcome.index_path.parent / "tree").exists()
    assert not (outcome.index_path.parent / "wheels").exists()


def test_names_that_differ_only_in_case(tmp_path: Path) -> None:
    (tmp_path / "probe").write_text("", encoding="utf-8")
    if not (tmp_path / "PROBE").exists():
        pytest.skip("this disk distinguishes case")
    content = build_sdist_bytes({f"{W}/Mod.py": "a", f"{W}/mod.py": "b"})
    with pytest.raises(SdistError, match="only in case"):
        extract_sdist(_archive(tmp_path, content), tmp_path / "tree", max_total=1000)


def test_python_without_the_data_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sdist_module.tarfile, "data_filter")
    session = _session(build_sdist_bytes(SRC_LAYOUT))
    outcome = run_inspect("demo", output_dir=tmp_path, session=session)
    assert outcome.exit_code == EXIT_METADATA_ONLY
    assert "Python 3.11.4 or later" in _text(outcome)
    assert _downloads(session) == []


def test_over_size_sdist_is_not_downloaded(tmp_path: Path) -> None:
    session = _session(build_sdist_bytes(SRC_LAYOUT), size=99_000_000)
    outcome = run_inspect("demo", output_dir=tmp_path, session=session)
    assert outcome.exit_code == EXIT_METADATA_ONLY
    text = _text(outcome)
    assert "metadata-only:over-size" in text
    assert f"no wheel; sdist {TAR} is 99000000 bytes" in text
    assert _downloads(session) == []


def _add_wheel(session: FakeSession, sdist: bytes, **kwargs) -> None:
    wheel = build_wheel_bytes()
    payload = project_payload(wheel=wheel, extra_urls=sdist_payload(sdist)["urls"], **kwargs)
    session.add_json(json_url("demo"), payload)
    session.add_json(json_url("demo", "1.0.0"), payload)
    session.add_bytes(FILES + wheel_filename(), wheel)


def test_over_size_wheel_does_not_fall_back_to_the_sdist(tmp_path: Path) -> None:
    sdist = build_sdist_bytes(SRC_LAYOUT)
    session = _session(sdist)
    _add_wheel(session, sdist, size=99_000_000)
    outcome = run_inspect("demo", output_dir=tmp_path, session=session)
    assert outcome.exit_code == EXIT_METADATA_ONLY
    assert _downloads(session) == []


@pytest.mark.parametrize(("spec", "refresh"), [("demo", False), ("demo==1.0.0", True)])
def test_later_wheel_replaces_the_sdist(tmp_path: Path, spec: str, refresh: bool) -> None:
    sdist = build_sdist_bytes(SRC_LAYOUT)
    session = _session(sdist)
    run_inspect("demo", output_dir=tmp_path, session=session)
    _add_wheel(session, sdist)
    outcome = run_inspect(spec, refresh=refresh, output_dir=tmp_path, session=session)
    assert "- State: fetched\n" in _text(outcome)
    assert not (outcome.index_path.parent / "tree" / "src").exists()


def test_cached_wheel_is_kept_when_only_the_sdist_remains(tmp_path: Path) -> None:
    sdist = build_sdist_bytes(SRC_LAYOUT)
    session = FakeSession()
    _add_wheel(session, sdist)
    run_inspect("demo", output_dir=tmp_path, session=session)
    session.add_json(json_url("demo"), sdist_payload(sdist))
    assert "- State: fetched\n" in _text(run_inspect("demo", output_dir=tmp_path, session=session))
    assert len(_downloads(session)) == 1


def test_yanked_is_handled_like_a_wheel(tmp_path: Path) -> None:
    session = _session(build_sdist_bytes(SRC_LAYOUT), yanked=True)
    latest = run_inspect("demo", output_dir=tmp_path, session=session)
    assert latest.exit_code == EXIT_METADATA_ONLY
    assert "metadata-only:yanked-latest" in _text(latest)
    pinned = run_inspect("demo==1.0.0", output_dir=tmp_path, session=session)
    assert pinned.exit_code == EXIT_SUCCESS
    assert "Yanked: true" in _text(pinned)


@pytest.mark.parametrize("cached", [False, True])
def test_import_never_builds(tmp_path: Path, cached: bool) -> None:
    session = _session(build_sdist_bytes(SRC_LAYOUT))
    if cached:
        run_inspect("demo", output_dir=tmp_path, session=session)

    def fail(_wheel: Path, _module: str) -> ImportResult:
        raise AssertionError("must not import")

    outcome = run_inspect(
        "demo", do_import=True, output_dir=tmp_path, session=session, import_runner=fail
    )
    assert outcome.exit_code == EXIT_IMPORT_FAILED
    assert "does not build an sdist" in _text(outcome)
    assert "- run: tree/src/demo/core.py" in _text(outcome)


def test_old_no_wheel_cache_becomes_an_sdist(tmp_path: Path) -> None:
    session = _session(build_sdist_bytes(SRC_LAYOUT))
    cache = tmp_path / "demo" / "1.0.0"
    cache.mkdir(parents=True)
    (cache / "index.md").write_text("old", encoding="utf-8")
    state = {"status": "metadata-only", "reason": "metadata-only:no-wheel"}
    (cache / ".complete").write_text(json.dumps(state), encoding="utf-8")
    outcome = run_inspect("demo==1.0.0", output_dir=tmp_path, session=session)
    assert "- State: fetched:sdist\n" in _text(outcome)
