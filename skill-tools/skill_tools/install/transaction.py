"""The transaction journal: writing it, recovering from it, and file-level transactions."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from .manifest import validate_manifest, write_manifest
from .state import (
    _journal_path,
    _safe_project_entry_path,
    _safe_project_path,
    _safe_state_path,
    _state_directory,
    manifest_path,
)
from ..models import InstallError
from ..fs_links import is_link_like, remove_link, same_link_target

# v1 journals hold only directory swaps; v2 adds per-file operations ("kind": "file")
# whose backups are project-relative; v3 keeps file backups relative to the state
# directory, which may lie outside the project (``--global``); v4 adds link
# operations ("kind": "link") that place or remove a directory link.
JOURNAL_SCHEMA_VERSIONS = (1, 2, 3, 4)
FILE_TRANSACTION_SCHEMA_VERSION = 3
LINK_TRANSACTION_SCHEMA_VERSION = 4


def _write_journal(path: Path, journal: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(journal, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise InstallError(f"could not write managed transaction journal: {exc}") from exc


def _tree_hashes(directory: Path) -> dict[str, str] | None:
    if is_link_like(directory) or not directory.is_dir():
        return None
    hashes: dict[str, str] = {}
    for current, dirs, files in os.walk(directory, followlinks=False):
        current_path = Path(current)
        if any(is_link_like(current_path / name) for name in [*dirs, *files]):
            return None
        for name in files:
            file_path = current_path / name
            hashes[file_path.relative_to(directory).as_posix()] = hashlib.sha256(
                file_path.read_bytes()
            ).hexdigest()
    return hashes


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _file_backup_path(project: Path, state_directory: Path, journal: dict, value: str) -> Path:
    """v2 file backups are project-relative; v3 ones are state-directory-relative."""

    if journal.get("schemaVersion", 1) >= FILE_TRANSACTION_SCHEMA_VERSION:
        return _safe_state_path(state_directory, value)
    return _safe_project_path(project, value)


def _recover_file_operation(
    project: Path, state_directory: Path, journal: dict, operation: dict
) -> None:
    """Undo one file-level operation: restore its backup or delete a file it created."""

    target = _safe_project_path(project, operation.get("target"))
    backup_value = operation.get("backup")
    backup = (
        _file_backup_path(project, state_directory, journal, backup_value)
        if isinstance(backup_value, str)
        else None
    )
    if backup is not None and backup.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(backup, target)
    elif not operation.get("hadTarget", False):
        if target.is_file():
            if _file_hash(target) != operation.get("newHash"):
                raise InstallError(
                    f"interrupted transaction target is ambiguous; refusing cleanup: {target}"
                )
            target.unlink()
    elif operation.get("applied"):
        raise InstallError(f"interrupted transaction backup is missing; refusing cleanup: {target}")


def _recover_link_operation(project: Path, operation: dict) -> None:
    """Undo one link operation: drop the link it created, then restore its backup.

    A link is removed only when it points at the recorded ``linkTarget``;
    anything else at the target is left alone and stops the recovery.
    """

    target = _safe_project_entry_path(project, operation.get("target"))
    backup_value = operation.get("backup")
    backup = (
        _safe_project_entry_path(project, backup_value) if isinstance(backup_value, str) else None
    )
    expected_link = operation.get("linkTarget")
    had_target = operation.get("hadTarget", False)
    replaced = operation.get("replaced", False)
    if os.path.lexists(target) and not (had_target and not replaced):
        if isinstance(expected_link, str) and same_link_target(target, expected_link):
            remove_link(target)
        else:
            raise InstallError(
                f"interrupted transaction target is ambiguous; refusing cleanup: {target}"
            )
    if backup is not None and os.path.lexists(backup):
        if os.path.lexists(target):
            raise InstallError(
                f"interrupted transaction target is ambiguous; refusing cleanup: {target}"
            )
        backup.rename(target)
    elif had_target and replaced:
        raise InstallError(f"interrupted transaction backup is missing; refusing cleanup: {target}")


def _finish_committed(
    project: Path, state_directory: Path, journal: dict, journal_path: Path
) -> None:
    """Drop the backups of a committed transaction, then its journal."""

    for operation in journal["operations"]:
        backup = operation.get("backup")
        if isinstance(backup, str):
            if operation.get("kind") == "file":
                _remove_path(_file_backup_path(project, state_directory, journal, backup))
            else:
                _remove_directory(_safe_project_entry_path(project, backup))
    journal_path.unlink(missing_ok=True)


@contextmanager
def journaled_transaction(
    project: Path,
    operations: list[dict],
    *,
    schema_version: int,
    os_error_message: str,
    state_dir: Path | None = None,
) -> Iterator[Callable[[], None]]:
    """Journal ``operations`` around the body that applies them.

    The body applies the operations, calls the yielded function to rewrite the
    journal whenever it has updated one of them (when to record is part of each
    operation's recovery contract), and writes the new manifest last. Leaving
    the body commits and drops the backups. Any ``Exception`` runs
    ``recover_transaction``, which decides from the journal on disk whether to
    roll back or to finish the cleanup; an ``OSError`` is then reported as an
    ``InstallError`` starting with ``os_error_message``. An interrupt
    (``KeyboardInterrupt``) leaves the journal for the next managed operation.
    The caller must hold the project lock and have run ``recover_transaction``.
    """

    root = project.resolve()
    manifest_file = manifest_path(root, state_dir=state_dir)
    journal_file = _journal_path(root, state_dir=state_dir)
    journal = {
        "schemaVersion": schema_version,
        "phase": "applying",
        "manifestBefore": manifest_file.read_text(encoding="utf-8")
        if manifest_file.exists()
        else None,
        "operations": operations,
    }

    def record() -> None:
        _write_journal(journal_file, journal)

    record()  # nothing has changed yet, so a failure here needs no recovery
    try:
        yield record
        journal["phase"] = "committed"
        record()
        _finish_committed(root, manifest_file.parent, journal, journal_file)
    except Exception as exc:
        try:
            recover_transaction(root, state_dir=state_dir)
        except Exception as recovery_exc:
            raise InstallError(f"{exc}; transaction recovery stopped: {recovery_exc}") from exc
        if isinstance(exc, OSError):
            raise InstallError(f"{os_error_message}: {exc}") from exc
        raise


def recover_transaction(project: Path, *, state_dir: Path | None = None) -> None:
    """Roll back an interrupted transaction or finish cleanup after commit."""

    journal_path = _journal_path(project, state_dir=state_dir)
    if is_link_like(journal_path):
        raise InstallError(f"managed transaction journal must not be a symlink: {journal_path}")
    if not journal_path.exists():
        return
    try:
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InstallError(
            f"managed transaction journal is corrupt; refusing changes: {exc}"
        ) from exc
    if (
        not isinstance(journal, dict)
        or journal.get("schemaVersion") not in JOURNAL_SCHEMA_VERSIONS
        or journal.get("phase") not in {"applying", "committed"}
        or not isinstance(journal.get("operations"), list)
        or not isinstance(journal.get("manifestBefore"), (str, type(None)))
    ):
        raise InstallError(
            "managed transaction journal is invalid or from a newer skill-tools; refusing changes"
        )
    for operation in journal["operations"]:
        if not isinstance(operation, dict) or operation.get("kind", "directory") not in {
            "directory",
            "file",
            "link",
        }:
            raise InstallError("managed transaction journal contains an invalid operation")
        if operation.get("kind") == "link" and journal["schemaVersion"] < 4:
            raise InstallError("managed transaction journal contains an invalid operation")

    state_directory = _state_directory(project, state_dir)
    if journal["phase"] == "committed":
        _finish_committed(project, state_directory, journal, journal_path)
        return

    for operation in reversed(journal["operations"]):
        if operation.get("kind") == "file":
            _recover_file_operation(project, state_directory, journal, operation)
            continue
        if operation.get("kind") == "link":
            _recover_link_operation(project, operation)
            continue
        target = _safe_project_entry_path(project, operation.get("target"))
        incoming = _safe_project_entry_path(project, operation.get("incoming"))
        backup_value = operation.get("backup")
        backup = (
            _safe_project_entry_path(project, backup_value)
            if isinstance(backup_value, str)
            else None
        )
        expected = operation.get("newFiles")
        if not isinstance(expected, dict):
            raise InstallError("managed transaction journal has invalid file hashes")
        if backup is not None and os.path.lexists(backup):
            _remove_directory(target)
            backup.rename(target)
        elif not operation.get("hadTarget", False) and os.path.lexists(target):
            if _tree_hashes(target) != expected:
                raise InstallError(
                    f"interrupted transaction target is ambiguous; refusing cleanup: {target}"
                )
            _remove_directory(target)
        elif operation.get("hadTarget", False) and operation.get("replaced"):
            raise InstallError(
                f"interrupted transaction backup is missing; refusing cleanup: {target}"
            )
        _remove_directory(incoming)

    manifest_file = manifest_path(project, state_dir=state_dir)
    previous = journal["manifestBefore"]
    if previous is None:
        manifest_file.unlink(missing_ok=True)
    else:
        temporary = manifest_file.with_name(f".{manifest_file.name}.{uuid.uuid4().hex}.tmp")
        temporary.write_text(previous, encoding="utf-8", newline="\n")
        os.replace(temporary, manifest_file)
    journal_path.unlink(missing_ok=True)


def _remove_directory(path: Path) -> None:
    if is_link_like(path):
        path.unlink()  # drop the link (junction or symlink), never its target
    elif path.exists():
        shutil.rmtree(path)


def _remove_path(path: Path) -> None:
    if path.is_dir() and not is_link_like(path):
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _atomic_write_bytes(path: Path, content: bytes) -> None:
    """Replace ``path`` via a sibling temporary file so readers never see a partial file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.skill-tools-{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def execute_file_transaction(
    project: Path,
    changes: Sequence[tuple[str, bytes | None]],
    manifest: dict,
    *,
    state_dir: Path | None = None,
) -> None:
    """Apply file writes/deletes and a manifest update as one recoverable transaction.

    ``changes`` maps project-relative POSIX paths to new content, or ``None`` to
    delete. Unlike skill directories, hooks share their directories (and the
    agents' registration files) with unmanaged files, so every operation backs
    up and restores a single file. The caller must hold the project lock and
    have run ``recover_transaction`` already.
    """

    root = project.resolve()
    manifest_file = manifest_path(root, state_dir=state_dir)
    validated = validate_manifest(manifest)
    state_directory = manifest_file.parent
    operations: list[dict] = []
    for relative, content in changes:
        target = _safe_project_path(root, relative)
        current = root
        for part in PurePosixPath(relative).parts:
            current = current / part
            if is_link_like(current):
                raise InstallError(f"managed hook path contains a symlink: {current}")
        if target.exists() and not target.is_file():
            raise InstallError(f"managed hook path is not a regular file: {target}")
        had_target = target.is_file()
        operations.append(
            {
                "kind": "file",
                "target": relative,
                "backup": f"backups/{uuid.uuid4().hex}" if had_target else None,
                "hadTarget": had_target,
                "newHash": hashlib.sha256(content).hexdigest() if content is not None else None,
                "applied": False,
            }
        )
    with journaled_transaction(
        root,
        operations,
        schema_version=FILE_TRANSACTION_SCHEMA_VERSION,
        os_error_message="could not update managed hook files",
        state_dir=state_dir,
    ) as record:
        for (_, content), operation in zip(changes, operations, strict=True):
            target = _safe_project_path(root, operation["target"])
            if operation["backup"] is not None:
                backup = _safe_state_path(state_directory, operation["backup"])
                backup.parent.mkdir(parents=True, exist_ok=True)
                if content is None:
                    os.replace(target, backup)
                else:
                    shutil.copy2(target, backup)
            if content is not None:
                _atomic_write_bytes(target, content)
            elif operation["backup"] is None:
                target.unlink(missing_ok=True)
            operation["applied"] = True
            record()
        write_manifest(manifest_file, validated)
