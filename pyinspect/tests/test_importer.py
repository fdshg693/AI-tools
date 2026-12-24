from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pyinspect_core import importer
from pyinspect_core.config import (
    IMPORT_REASON_LIMIT,
    IMPORT_TIMEOUT_SECONDS,
    INSTALL_TIMEOUT_SECONDS,
)
from pyinspect_core.importer import ImportResult, run_isolated_import

Reply = tuple[int, str, str] | Exception
OK: Reply = (0, "", "")


class FakeRun:
    """Replies in order to ``uv venv``, ``uv pip install``, and the import."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.commands: list[list[str]] = []
        self.kwargs: list[dict] = []

    def __call__(self, command: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        self.kwargs.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        code, stdout, stderr = reply
        return subprocess.CompletedProcess(command, code, stdout, stderr)


def _import(monkeypatch, *replies: Reply) -> tuple[ImportResult, FakeRun]:
    fake = FakeRun(*replies)
    monkeypatch.setattr(importer.shutil, "which", lambda _name: "uv")
    monkeypatch.setattr(importer.subprocess, "run", fake)
    return run_isolated_import(Path("cache/demo-1.0.0-py3-none-any.whl"), "demo"), fake


def _option(command: list[str], name: str) -> str:
    return command[command.index(name) + 1]


def test_installs_dependencies_from_old_enough_wheels_only(monkeypatch) -> None:
    result, fake = _import(monkeypatch, OK, OK, (0, '["VALUE"]\n', ""))
    assert result == ImportResult(True, "demo", ["VALUE"], "")

    venv, install, run = fake.commands
    assert "--no-config" in venv
    assert _option(venv, "--python") == sys.executable

    assert "--no-config" in install
    assert "--no-deps" not in install
    assert "--no-index" not in install
    assert _option(install, "--only-binary") == ":all:"
    limit = datetime.strptime(_option(install, "--exclude-newer"), "%Y-%m-%dT%H:%M:%SZ")
    age = datetime.now(UTC) - limit.replace(tzinfo=UTC)
    assert timedelta(days=7) <= age < timedelta(days=7, minutes=5)

    assert run[0] == _option(install, "--python")
    assert run[-1] == "demo"


def test_relative_wheel_path_survives_the_working_directory(monkeypatch) -> None:
    _result, fake = _import(monkeypatch, OK, OK, (0, "[]\n", ""))
    assert Path(fake.commands[1][-1]).is_absolute()
    assert {kwargs["cwd"] for kwargs in fake.kwargs} != {None}


def test_install_and_import_have_separate_timeouts(monkeypatch) -> None:
    _result, fake = _import(monkeypatch, OK, OK, (0, "[]\n", ""))
    assert [kwargs["timeout"] for kwargs in fake.kwargs] == [
        INSTALL_TIMEOUT_SECONDS,
        INSTALL_TIMEOUT_SECONDS,
        IMPORT_TIMEOUT_SECONDS,
    ]


def test_output_printed_by_the_package_is_ignored(monkeypatch) -> None:
    result, _fake = _import(monkeypatch, OK, OK, (0, 'hello\n\n["VALUE"]\n', ""))
    assert result.names == ["VALUE"]


def test_import_script_lists_names(tmp_path: Path) -> None:
    (tmp_path / "noisy.py").write_text(
        "import sys\nsys.stdout.write('no newline')\nVALUE = 1\n_hidden = 2\n", encoding="utf-8"
    )
    done = subprocess.run(
        [sys.executable, "-c", importer._IMPORT_SCRIPT, "noisy"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(done.stdout.splitlines()[-1]) == ["VALUE", "sys"]


TRACEBACK = "Traceback (most recent call last):\n"


@pytest.mark.parametrize(
    ("stderr", "expected"),
    [
        (
            f'{TRACEBACK}  File "<string>", line 2, in <module>\n'
            "ModuleNotFoundError: No module named 'x'\n",
            "ModuleNotFoundError: No module named 'x'",
        ),
        (
            f"{TRACEBACK}  File a\nKeyError: 1\n\n"
            "During handling of the above exception, another exception occurred:\n\n"
            f"{TRACEBACK}  File b\nImportError: second\nmore detail\n",
            "ImportError: second",
        ),
        (f"{TRACEBACK}  File a\nImportError: \n\nfirst line\nother\n", "ImportError: first line"),
        ("needs a display\n", "needs a display"),
        ("", "exit 1"),
    ],
)
def test_import_failure_keeps_the_exception_line(monkeypatch, stderr: str, expected: str) -> None:
    result, _fake = _import(monkeypatch, OK, OK, (1, "", stderr))
    assert not result.ok
    assert result.reason == f"import 'demo' failed: {expected}"


def test_install_failure_is_one_line_and_skips_the_import(monkeypatch) -> None:
    stderr = (
        "Using Python 3.13 environment at: venv\n"
        "  \u00d7 No solution found when resolving dependencies:\n"
        "  \u2570\u2500\u25b6 Because a was not found,\n      we can conclude.\n"
    )
    result, fake = _import(monkeypatch, OK, (1, "", stderr))
    assert len(fake.commands) == 2
    assert result.reason.startswith("uv pip install failed: \u00d7 No solution found")
    assert result.reason.endswith("Because a was not found, we can conclude.")

    result, _fake = _import(monkeypatch, OK, (1, "", "error: " + "x" * 5000))
    assert len(result.reason) <= IMPORT_REASON_LIMIT + len("uv pip install failed: ")


def test_timeout_names_the_phase(monkeypatch) -> None:
    result, _fake = _import(monkeypatch, OK, subprocess.TimeoutExpired("uv", 1))
    assert result.reason == f"uv pip install failed: timed out after {INSTALL_TIMEOUT_SECONDS}s"
    result, _fake = _import(monkeypatch, OK, OK, subprocess.TimeoutExpired("python", 1))
    assert result.reason == f"import 'demo' failed: timed out after {IMPORT_TIMEOUT_SECONDS}s"
