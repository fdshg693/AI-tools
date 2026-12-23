"""Optional isolated import: ephemeral venv, public names only, then delete."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pyinspect_core.config import (
    DEPENDENCY_COOLDOWN_DAYS,
    IMPORT_REASON_LIMIT,
    IMPORT_TIMEOUT_SECONDS,
    INSTALL_TIMEOUT_SECONDS,
)
from pyinspect_core.layout import find_roots

_TRACEBACK_HEADING = "Traceback (most recent call last):"

# Importing runs arbitrary code from the package and from its dependencies.
# The venv isolates the Python environment only, not the OS permissions.
_IMPORT_SCRIPT = (
    "import importlib, json, sys\n"
    "mod = importlib.import_module(sys.argv[1])\n"
    "declared = getattr(mod, '__all__', None)\n"
    "if declared is not None:\n"
    "    names = [str(n) for n in declared]\n"
    "else:\n"
    "    names = sorted(n for n in dir(mod) if not n.startswith('_'))\n"
    "print()\n"
    "print(json.dumps(names))\n"
)


@dataclass(frozen=True)
class ImportResult:
    ok: bool
    module: str | None
    names: list[str]
    reason: str


def infer_modules(tree_root: Path) -> list[str]:
    """``*.dist-info/top_level.txt``, then the detected roots. Deterministic order."""
    names: list[str] = []
    if tree_root.is_dir():
        for top_level in sorted(tree_root.glob("*.dist-info/top_level.txt")):
            for line in top_level.read_text(encoding="utf-8", errors="replace").splitlines():
                item = line.strip()
                if item and not item.startswith("#") and item not in names:
                    names.append(item)
    if names:
        return names

    return [root.name for root in find_roots(tree_root) if root.is_importable]


def resolve_module(tree_root: Path, module: str | None) -> tuple[str | None, str]:
    """Return ``(module, error)``. Error is set when inference is ambiguous."""
    if module:
        return module, ""
    inferred = infer_modules(tree_root)
    if len(inferred) == 1:
        return inferred[0], ""
    if not inferred:
        return None, "could not infer an import name; pass --module"
    listed = ", ".join(inferred)
    return None, f"multiple import names ({listed}); pass --module"


def _venv_python(venv: Path) -> Path:
    if sys.platform == "win32":
        return venv / "Scripts" / "python.exe"
    return venv / "bin" / "python"


def _find_uv() -> str:
    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError("uv was not found on PATH; required for --import")
    return uv


def _run(
    command: list[str], *, cwd: Path, timeout: int
) -> tuple[subprocess.CompletedProcess[str] | None, str]:
    """Return ``(completed, error)``. Error is set on a timeout or a start failure."""
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            # uv always writes UTF-8, and the import runs with ``-X utf8``.
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, f"timed out after {timeout}s"
    except OSError as exc:
        return None, f"could not start: {exc}"
    return completed, ""


def _shorten(text: str) -> str:
    line = " ".join(text.split())
    if len(line) > IMPORT_REASON_LIMIT:
        return line[: IMPORT_REASON_LIMIT - 3] + "..."
    return line


def _uv_error(completed: subprocess.CompletedProcess[str]) -> str:
    """uv's message on one line, without the progress lines that precede it."""
    lines = (completed.stderr or completed.stdout or "").splitlines()
    for number, line in enumerate(lines):
        if line.lstrip().startswith(("error:", "\u00d7")):
            lines = lines[number:]
            break
    return _shorten(" ".join(lines)) or f"exit {completed.returncode}"


def _import_error(completed: subprocess.CompletedProcess[str]) -> str:
    """The line that names the exception of the last traceback in stderr."""
    _before, traceback, after = (completed.stderr or "").rpartition(_TRACEBACK_HEADING)
    lines = [line for line in after.splitlines() if line.strip()]
    if traceback:
        for number, line in enumerate(lines):
            if line[0].isspace():
                continue
            # A message can start with a line break; its first line comes next.
            if line.rstrip().endswith(":"):
                line = " ".join(lines[number : number + 2])
            return _shorten(line)
    return _shorten(lines[-1]) if lines else f"exit {completed.returncode}"


def _exclude_newer() -> str:
    """An absolute time: older uv versions cannot read ``7 days``."""
    limit = datetime.now(UTC) - timedelta(days=DEPENDENCY_COOLDOWN_DAYS)
    return limit.strftime("%Y-%m-%dT%H:%M:%SZ")


def run_isolated_import(wheel_path: Path, module: str) -> ImportResult:
    """Install ``wheel_path`` with its dependencies in a new venv and list public names."""
    uv = _find_uv()
    tmp = Path(tempfile.mkdtemp(prefix="pyinspect-venv-"))
    venv = tmp / "venv"
    python = str(_venv_python(venv))

    def failed(reason: str) -> ImportResult:
        return ImportResult(False, module, [], reason)

    try:
        # The wheel was chosen by this interpreter's tags, so the venv must use it too.
        created, error = _run(
            [uv, "venv", "--no-config", "--python", sys.executable, str(venv)],
            cwd=tmp,
            timeout=INSTALL_TIMEOUT_SECONDS,
        )
        if created is None or created.returncode != 0:
            return failed(f"uv venv failed: {error or _uv_error(created)}")

        installed, error = _run(
            [
                uv,
                "pip",
                "install",
                "--no-config",
                "--python",
                python,
                # Building an sdist would run arbitrary code during the install.
                "--only-binary",
                ":all:",
                "--exclude-newer",
                _exclude_newer(),
                # The command runs in ``tmp``; the cache path can be relative.
                str(wheel_path.resolve()),
            ],
            cwd=tmp,
            timeout=INSTALL_TIMEOUT_SECONDS,
        )
        if installed is None or installed.returncode != 0:
            return failed(f"uv pip install failed: {error or _uv_error(installed)}")

        # ``-I``: PYTHONPATH and the working directory must not shadow the venv.
        imported, error = _run(
            [python, "-I", "-X", "utf8", "-c", _IMPORT_SCRIPT, module],
            cwd=tmp,
            timeout=IMPORT_TIMEOUT_SECONDS,
        )
        if imported is None or imported.returncode != 0:
            return failed(f"import {module!r} failed: {error or _import_error(imported)}")

        # The package itself can print while it is imported; the names come last.
        printed = imported.stdout.splitlines()
        try:
            names = json.loads(printed[-1] if printed else "")
        except json.JSONDecodeError as exc:
            return failed(f"import output was not JSON: {exc}")
        if not isinstance(names, list):
            return failed("import output was not a list")
        return ImportResult(True, module, [str(n) for n in names], "")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def format_import_lines(result: ImportResult) -> list[str]:
    if result.ok:
        names = ", ".join(result.names) if result.names else "(none)"
        return [
            f"- Module: {result.module}",
            f"- Public names: {names}",
        ]
    return [
        f"- Failed: {result.reason}",
    ]
