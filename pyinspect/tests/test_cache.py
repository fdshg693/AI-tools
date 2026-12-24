from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from pyinspect_cli import main
from pyinspect_core.cache import atomic_replace
from pyinspect_core.config import (
    EXIT_IMPORT_FAILED,
    EXIT_METADATA_ONLY,
    EXIT_RUNTIME_ERROR,
    EXIT_SUCCESS,
)
from pyinspect_core.importer import ImportResult
from pyinspect_core.inspect import InspectOutcome, run_inspect
from pyinspect_core.pypi import NotFoundError, RuntimeRequestError
from wheel_fixtures import FakeSession, build_wheel_bytes, json_url, project_payload, wheel_filename

FILES = "https://files.example.test/"
OTHER_TAG = "cp27-cp27m-win32"  # no supported interpreter can install this


def _publish(
    session: FakeSession, *, version: str = "1.0.0", tag: str = "py3-none-any", **payload
) -> None:
    """Serve one version, both as the latest and pinned."""
    wheel = build_wheel_bytes(version=version, tag=tag)
    filename = wheel_filename("demo", version, tag)
    data = project_payload(version=version, wheel=wheel, filename=filename, **payload)
    session.add_json(json_url("demo"), data)
    session.add_json(json_url("demo", version), data)
    session.add_bytes(FILES + filename, wheel)


@pytest.fixture
def session() -> FakeSession:
    fake = FakeSession()
    _publish(fake)
    return fake


def _text(outcome: InspectOutcome) -> str:
    assert outcome.index_path is not None
    return outcome.index_path.read_text(encoding="utf-8")


def _downloads(session: FakeSession) -> list[str]:
    return [url for url in session.calls if url.startswith(FILES)]


def _importer(_wheel: Path, module: str) -> ImportResult:
    return ImportResult(True, module, ["VALUE"], "")


@pytest.mark.parametrize("first", ["demo", "demo==1.0.0"])
@pytest.mark.parametrize("second", ["demo==1.0.0", "demo==1.0", "Demo==1.0.0"])
def test_pinned_hit_sends_nothing(
    tmp_path: Path, session: FakeSession, first: str, second: str
) -> None:
    before = run_inspect(first, output_dir=tmp_path, session=session)
    text = _text(before)
    offline = FakeSession()
    after = run_inspect(second, output_dir=tmp_path, session=offline)
    assert offline.calls == []
    assert after == before
    assert _text(after) == text


def test_pinned_symbol_sends_nothing(tmp_path: Path, session: FakeSession) -> None:
    run_inspect("demo", output_dir=tmp_path, session=session)
    offline = FakeSession()
    outcome = run_inspect("demo==1.0.0", symbol="VALUE", output_dir=tmp_path, session=offline)
    assert outcome.exit_code == EXIT_SUCCESS
    assert outcome.search is not None and len(outcome.search.lines) == 1
    assert offline.calls == []


def test_work_directories_and_other_versions_do_not_match(
    tmp_path: Path, session: FakeSession
) -> None:
    first = run_inspect("demo", output_dir=tmp_path, session=session)
    cache = first.index_path.parent
    cache.rename(cache.with_name("1.0.0.tmp-1"))
    for specifier in ("demo==1.0.0", "demo==1.0.1"):
        with pytest.raises(NotFoundError):
            run_inspect(specifier, output_dir=tmp_path, session=FakeSession())


def test_reason_names_the_file_on_download_and_on_a_hit(
    tmp_path: Path, session: FakeSession
) -> None:
    line = f"- Reason: demo-1.0.0-py3-none-any.whl ({len(build_wheel_bytes())} bytes)\n"
    for specifier in ("demo", "demo", "demo==1.0.0"):
        assert line in _text(run_inspect(specifier, output_dir=tmp_path, session=session))
    # The limit applies to downloads, not to what is already here.
    assert line in _text(run_inspect("demo", output_dir=tmp_path, max_bytes=1, session=session))


@pytest.mark.parametrize(
    ("specifier", "refresh"), [("demo", False), ("demo==1.0.0", True), ("demo", True)]
)
def test_yanked_is_updated_when_pypi_is_asked(
    tmp_path: Path, session: FakeSession, specifier: str, refresh: bool
) -> None:
    run_inspect("demo", output_dir=tmp_path, session=session)
    downloads = _downloads(session)
    _publish(session, yanked=True, yanked_reason="broken")

    assert "Yanked: false" in _text(
        run_inspect("demo==1.0.0", output_dir=tmp_path, session=session)
    )
    outcome = run_inspect(specifier, refresh=refresh, output_dir=tmp_path, session=session)
    assert outcome.exit_code == EXIT_SUCCESS
    assert "Yanked: true (broken)" in _text(outcome)
    assert _downloads(session) == downloads
    # The next offline run keeps the new state.
    assert "Yanked: true (broken)" in _text(
        run_inspect("demo==1.0.0", output_dir=tmp_path, session=FakeSession())
    )


def test_refresh_downloads_a_better_wheel(tmp_path: Path) -> None:
    session = FakeSession()
    _publish(session, tag=OTHER_TAG)
    run_inspect("demo==1.0.0", output_dir=tmp_path, session=session)
    _publish(session)
    assert OTHER_TAG in _text(run_inspect("demo==1.0.0", output_dir=tmp_path, session=session))
    outcome = run_inspect("demo==1.0.0", refresh=True, output_dir=tmp_path, session=session)
    assert "Reason: demo-1.0.0-py3-none-any.whl" in _text(outcome)
    assert len(_downloads(session)) == 2


def test_checked_time_changes_only_when_pypi_is_asked(tmp_path: Path, session: FakeSession) -> None:
    first = run_inspect("demo", output_dir=tmp_path, session=session)
    snapshot = first.index_path.parent / "pypi.json"
    data = json.loads(snapshot.read_text(encoding="utf-8"))
    assert f"- PyPI checked: {data['checked_at']}\n" in _text(first)

    data["checked_at"] = "2020-01-01T00:00:00Z"
    snapshot.write_text(json.dumps(data), encoding="utf-8")
    pinned = run_inspect("demo==1.0.0", output_dir=tmp_path, session=session)
    assert "- PyPI checked: 2020-01-01T00:00:00Z\n" in _text(pinned)
    assert "2020-01-01" not in _text(run_inspect("demo", output_dir=tmp_path, session=session))

    del data["checked_at"]
    snapshot.write_text(json.dumps(data), encoding="utf-8")
    old = run_inspect("demo==1.0.0", output_dir=tmp_path, session=FakeSession())
    assert "- PyPI checked: (unknown)\n" in _text(old)


def test_broken_snapshot_asks_pypi(tmp_path: Path, session: FakeSession) -> None:
    first = run_inspect("demo", output_dir=tmp_path, session=session)
    snapshot = first.index_path.parent / "pypi.json"
    snapshot.write_text("{", encoding="utf-8")
    outcome = run_inspect("demo==1.0.0", output_dir=tmp_path, session=session)
    assert outcome.exit_code == EXIT_SUCCESS
    assert session.calls[-1] == json_url("demo", "1.0.0")
    assert json.loads(snapshot.read_text(encoding="utf-8"))["name"] == "demo"


def test_metadata_only_asks_pypi_and_is_updated(tmp_path: Path, session: FakeSession) -> None:
    def inspect(max_bytes: int) -> InspectOutcome:
        return run_inspect("demo==1.0.0", output_dir=tmp_path, max_bytes=max_bytes, session=session)

    assert inspect(1).exit_code == EXIT_METADATA_ONLY
    _publish(session, yanked=True)
    again = inspect(1)
    assert again.exit_code == EXIT_METADATA_ONLY
    assert "Yanked: true" in _text(again)
    assert inspect(50_000_000).exit_code == EXIT_SUCCESS


def test_offline_import_uses_the_wheel_that_was_read(tmp_path: Path, session: FakeSession) -> None:
    run_inspect("demo", output_dir=tmp_path, session=session)
    offline = FakeSession()
    wheels: list[Path] = []

    def importer(wheel: Path, module: str) -> ImportResult:
        wheels.append(wheel)
        return _importer(wheel, module)

    for _ in range(2):
        outcome = run_inspect(
            "demo==1.0.0",
            do_import=True,
            output_dir=tmp_path,
            session=offline,
            import_runner=importer,
        )
        assert outcome.exit_code == EXIT_SUCCESS
        assert "Public names: VALUE" in _text(outcome)
    assert [wheel.name for wheel in wheels] == ["demo-1.0.0-py3-none-any.whl"]
    assert offline.calls == []


def test_import_asks_pypi_without_a_usable_local_wheel(tmp_path: Path) -> None:
    session = FakeSession()
    _publish(session, tag=OTHER_TAG)
    first = run_inspect("demo==1.0.0", output_dir=tmp_path, session=session)
    # A partial file of an interrupted download is not in the recorded names.
    partial = first.index_path.parent / "wheels" / wheel_filename()
    partial.write_bytes(b"PK")
    session.calls.clear()
    outcome = run_inspect(
        "demo==1.0.0",
        do_import=True,
        output_dir=tmp_path,
        session=session,
        import_runner=_importer,
    )
    assert outcome.exit_code == EXIT_IMPORT_FAILED
    assert session.calls == [json_url("demo", "1.0.0")]


@pytest.mark.parametrize(("specifier", "refresh"), [("demo", False), ("demo==1.0.0", True)])
def test_failed_request_names_the_cached_versions(
    tmp_path: Path, session: FakeSession, specifier: str, refresh: bool
) -> None:
    for version in ("1.0.0", "1.10.0", "1.9.0"):
        _publish(session, version=version)
        run_inspect("demo", output_dir=tmp_path, session=session)
    broken = FakeSession()
    for url in (json_url("demo"), json_url("demo", "1.0.0")):
        broken.add_json(url, {}, status_code=503)
    with pytest.raises(
        RuntimeRequestError, match=r"503[^\n]*\ncached versions: 1\.0\.0, 1\.9\.0, 1\.10\.0 "
    ):
        run_inspect(specifier, refresh=refresh, output_dir=tmp_path, session=broken)


def test_failed_request_without_a_cache_has_no_hint(tmp_path: Path) -> None:
    broken = FakeSession()
    broken.add_json(json_url("demo"), {}, status_code=503)
    with pytest.raises(RuntimeRequestError) as caught:
        run_inspect("demo", output_dir=tmp_path, session=broken)
    assert "cached versions" not in str(caught.value)


def test_cli_passes_refresh_and_reports_the_failure(monkeypatch, capsys) -> None:
    seen: list[bool] = []

    def fake_run(_specifier, **kwargs):
        seen.append(kwargs["refresh"])
        raise RuntimeRequestError("no network\ncached versions: 1.0.0")

    monkeypatch.setattr("pyinspect_cli.run_inspect", fake_run)
    assert main(["demo"]) == EXIT_RUNTIME_ERROR
    assert main(["demo==1.0.0", "--refresh"]) == EXIT_RUNTIME_ERROR
    assert seen == [False, True]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cached versions: 1.0.0" in captured.err


def test_startup_does_not_load_requests() -> None:
    code = "import sys, pyinspect_cli; print('requests' in sys.modules)"
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.strip() == "False"


def _import(root: Path, session: FakeSession, specifier: str = "demo", **kwargs) -> InspectOutcome:
    return run_inspect(
        specifier,
        do_import=True,
        output_dir=root,
        session=session,
        import_runner=_importer,
        **kwargs,
    )


def _publish_with_foreign_wheel(session: FakeSession, **payload) -> None:
    """Serve a wheel for this interpreter next to the foreign one."""
    _publish(session, tag=OTHER_TAG)
    foreign = session.routes[json_url("demo")].json()["urls"]
    _publish(session, extra_urls=foreign, **payload)


@pytest.mark.parametrize("specifier", ["demo", "demo==1.0.0"])
def test_import_wheel_over_the_limit_is_not_downloaded(tmp_path: Path, specifier: str) -> None:
    session = FakeSession()
    _publish(session, tag=OTHER_TAG)
    run_inspect("demo", output_dir=tmp_path, session=session)
    _publish_with_foreign_wheel(session)
    downloads = _downloads(session)

    outcome = _import(tmp_path, session, specifier, max_bytes=1)
    assert outcome.exit_code == EXIT_IMPORT_FAILED
    assert _downloads(session) == downloads
    text = _text(outcome)
    assert f"Reason: demo-1.0.0-{OTHER_TAG}.whl" in text
    assert "import wheel demo-1.0.0-py3-none-any.whl is" in text.partition("## Import\n")[2]
    assert "(max 1)" in text
    assert (outcome.index_path.parent / "tree" / "demo" / "__init__.py").is_file()

    # The failure is not final: a higher limit imports it.
    assert _import(tmp_path, session, specifier).exit_code == EXIT_SUCCESS


def test_import_over_the_limit_uses_the_wheel_that_is_here(
    tmp_path: Path, session: FakeSession
) -> None:
    run_inspect("demo", output_dir=tmp_path, session=session)
    downloads = _downloads(session)
    assert _import(tmp_path, session, max_bytes=1).exit_code == EXIT_SUCCESS
    assert _downloads(session) == downloads


def test_import_of_a_yanked_latest_uses_the_wheel_that_is_here(
    tmp_path: Path, session: FakeSession
) -> None:
    run_inspect("demo", output_dir=tmp_path, session=session)
    downloads = _downloads(session)
    _publish(session, yanked=True)
    outcome = _import(tmp_path, session)
    assert outcome.exit_code == EXIT_SUCCESS
    assert "Yanked: true" in _text(outcome)
    assert "Public names: VALUE" in _text(outcome)
    assert _downloads(session) == downloads


def test_import_of_a_yanked_latest_downloads_nothing(tmp_path: Path) -> None:
    session = FakeSession()
    _publish(session, tag=OTHER_TAG)
    run_inspect("demo", output_dir=tmp_path, session=session)
    downloads = _downloads(session)
    _publish_with_foreign_wheel(session, yanked=True)
    outcome = _import(tmp_path, session)
    assert outcome.exit_code == EXIT_IMPORT_FAILED
    assert "latest version is yanked" in _text(outcome).partition("## Import\n")[2]
    assert _downloads(session) == downloads


def _directory(path: Path, content: str) -> Path:
    path.mkdir()
    (path / "file.txt").write_text(content, encoding="utf-8")
    return path


def _fail_renames(monkeypatch, source: Path, times: int) -> list[Path]:
    """Make the first ``times`` renames of ``source`` fail, as an open handle does on Windows."""
    failed: list[Path] = []
    rename = Path.rename

    def fake(self: Path, target: Path) -> Path:
        if self == source and len(failed) < times:
            failed.append(self)
            raise PermissionError(13, "Access is denied", str(self))
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", fake)
    monkeypatch.setattr("pyinspect_core.cache.time.sleep", lambda _seconds: None)
    return failed


@pytest.mark.parametrize("locked", ["new", "1.0.0"])
def test_replace_retries_a_short_lock(tmp_path: Path, monkeypatch, locked: str) -> None:
    dest = _directory(tmp_path / "1.0.0", "old")
    new = _directory(tmp_path / "new", "new")
    failed = _fail_renames(monkeypatch, tmp_path / locked, 2)
    atomic_replace(new, dest)
    assert len(failed) == 2
    assert (dest / "file.txt").read_text(encoding="utf-8") == "new"
    assert list(tmp_path.iterdir()) == [dest]


def test_failed_replace_keeps_the_old_directory(tmp_path: Path, monkeypatch) -> None:
    dest = _directory(tmp_path / "1.0.0", "old")
    new = _directory(tmp_path / "new", "new")
    _fail_renames(monkeypatch, new, 10_000)
    with pytest.raises(PermissionError):
        atomic_replace(new, dest)
    assert (dest / "file.txt").read_text(encoding="utf-8") == "old"
    assert sorted(tmp_path.iterdir()) == [dest, new]


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to rename the parent")
def test_replace_waits_for_an_open_file(tmp_path: Path) -> None:
    new = _directory(tmp_path / "new", "new")
    handle = (new / "file.txt").open("rb")
    timer = threading.Timer(0.2, handle.close)
    timer.start()
    try:
        atomic_replace(new, tmp_path / "1.0.0")
    finally:
        timer.join()
    assert (tmp_path / "1.0.0" / "file.txt").is_file()
