"""Where a scope keeps its managed state, and the per-scope install lock."""

from __future__ import annotations

import hashlib
import os
import tempfile
from contextlib import contextmanager
from collections.abc import Iterator
from pathlib import Path

from .manifest import MANIFEST_RELATIVE_PATH, load_manifest
from ..models import InstallError
from ..fs_links import is_link_like


def _state_directory(project: Path, state_dir: Path | None) -> Path:
    """The managed-state directory: ``state_dir`` or ``<project>/.skill-tools``."""

    root = project.resolve()
    directory = root / MANIFEST_RELATIVE_PATH.parent if state_dir is None else Path(state_dir)
    if not directory.is_absolute():
        raise InstallError(f"managed metadata directory must be absolute: {directory}")
    if is_link_like(directory):
        raise InstallError(f"managed metadata directory is unsafe: {directory}")
    # A state directory inside the project must not escape it through a link.
    if directory.is_relative_to(root) and not directory.resolve().is_relative_to(root):
        raise InstallError(f"managed metadata directory is unsafe: {directory}")
    return directory


def uses_project_state(project: Path, state_dir: Path | None) -> bool:
    """True when the state lives in ``<project>/.skill-tools`` (any non-global scope)."""

    if state_dir is None:
        return True
    root = project.resolve()
    return Path(state_dir).resolve() == root / MANIFEST_RELATIVE_PATH.parent


def manifest_path(project: Path, *, state_dir: Path | None = None) -> Path:
    return _state_directory(project, state_dir) / "manifest.json"


def load_project_manifest(project: Path, *, state_dir: Path | None = None) -> dict:
    path = manifest_path(project, state_dir=state_dir)
    if is_link_like(path):
        raise InstallError(f"managed manifest must not be a symlink: {path}")
    return load_manifest(path)


def _safe_project_path(project: Path, relative: str) -> Path:
    from .manifest import _safe_relative

    path = project.resolve().joinpath(*_safe_relative(relative, "transaction").parts)
    if not path.resolve(strict=False).is_relative_to(project.resolve()):
        raise InstallError(f"transaction path resolves outside the project: {relative}")
    return path


def _safe_project_entry_path(project: Path, relative: str) -> Path:
    """Like ``_safe_project_path`` but without following the last component.

    Skill directories, their backups and link installs may be links (to the
    store) whose target lies outside the project; only the parent must resolve
    inside it. Callers remove such a path with ``_remove_directory``, which
    drops a link instead of descending into it.
    """

    from .manifest import _safe_relative

    root = project.resolve()
    path = root.joinpath(*_safe_relative(relative, "transaction").parts)
    if not path.parent.resolve(strict=False).is_relative_to(root):
        raise InstallError(f"transaction path resolves outside the project: {relative}")
    return path


def _safe_state_path(state_directory: Path, relative: str) -> Path:
    """A journal path relative to the managed-state directory (v3 file backups)."""

    from .manifest import _safe_relative

    base = state_directory.resolve()
    path = base.joinpath(*_safe_relative(relative, "transaction").parts)
    if not path.resolve(strict=False).is_relative_to(base):
        raise InstallError(f"transaction backup resolves outside the state directory: {relative}")
    return path


def _journal_path(project: Path, *, state_dir: Path | None = None) -> Path:
    return manifest_path(project, state_dir=state_dir).with_name("transaction.json")


@contextmanager
def _project_install_lock(cwd: Path, *, state_dir: Path | None = None) -> Iterator[None]:
    """Serialize installs targeting the same resolved project across processes.

    Project scopes keep the historical key (the resolved root) so older and
    newer skill-tools versions still exclude each other. A state directory
    outside ``<root>/.skill-tools`` (the global scope) is keyed by itself, so a
    project rooted at home and the global scope do not share a lock by accident.
    """

    key_path = cwd if uses_project_state(cwd, state_dir) else Path(state_dir)
    project_key = str(key_path.resolve()).casefold().encode("utf-8")
    lock_root = Path(tempfile.gettempdir()) / "skill-tools-locks"
    lock_root.mkdir(parents=True, exist_ok=True)
    lock_path = lock_root / f"{hashlib.sha256(project_key).hexdigest()}.lock"
    with lock_path.open("a+b") as lock_file:
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt

            if lock_file.read(1) == b"":
                lock_file.write(b"0")
                lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
