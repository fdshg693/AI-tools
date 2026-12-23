"""Copy installs, removals and version updates of managed skill directories."""

from __future__ import annotations

import os
import uuid
from collections.abc import Collection
from pathlib import Path, PurePosixPath

from .manifest import validate_manifest, with_version, write_manifest
from .manifest_entries import make_entry
from .manifest_verify import installation_missing, verify_entry, verify_managed_entry
from .plan import InstallPlan, _validate_plan_target
from .state import (
    _journal_path,
    _project_install_lock,
    _safe_project_entry_path,
    load_project_manifest,
    manifest_path,
    uses_project_state,
)
from .transaction import (
    LINK_TRANSACTION_SCHEMA_VERSION,
    _remove_directory,
    _tree_hashes,
    _write_journal,
    recover_transaction,
)
from ..models import InstallError, SkillBundle
from ..fs_links import link_target


def _safe_relative_path(path: PurePosixPath) -> Path:
    if path.is_absolute() or not path.parts or ".." in path.parts or "." in path.parts:
        raise InstallError(f"source bundle contains unsafe path: {path}")
    return Path(*path.parts)


def _write_staging_bundle(source, bundle: SkillBundle, destination: Path) -> None:
    for relative_path in bundle.files:
        local_relative = _safe_relative_path(relative_path)
        output = (destination / local_relative).resolve()
        if not output.is_relative_to(destination.resolve()):
            raise InstallError(f"source bundle path escapes staging directory: {relative_path}")
        output.parent.mkdir(parents=True, exist_ok=True)
        try:
            output.write_bytes(source.read_file(bundle.directory / relative_path))
        except OSError as exc:
            raise InstallError(
                f"could not stage {bundle.canonical_id}:{relative_path}: {exc}"
            ) from exc


def record_entry_versions(
    cwd: Path,
    versions: dict[str, str | None],
    *,
    state_dir: Path | None = None,
) -> None:
    """Rewrite only the manifest so each entry records its version; no file moves.

    ``versions`` maps an install path (compared case-insensitively) to the
    version to record (None drops it). This is how ``skills update`` fills in
    the version of an unchanged skill without re-copying it. A single atomic
    manifest replace needs no journal.
    """

    with _project_install_lock(cwd, state_dir=state_dir):
        record_entry_versions_locked(cwd, versions, state_dir=state_dir)


def record_entry_versions_locked(
    cwd: Path,
    versions: dict[str, str | None],
    *,
    state_dir: Path | None = None,
) -> None:
    """``record_entry_versions`` for a caller that already holds the project lock."""

    wanted = {path.casefold(): version for path, version in versions.items()}
    recover_transaction(cwd, state_dir=state_dir)
    manifest = load_project_manifest(cwd, state_dir=state_dir)
    changed = False
    entries = []
    for entry in manifest["entries"]:
        key = entry["installPath"].casefold()
        if key in wanted and entry.get("version") != wanted[key]:
            entry = with_version(entry, wanted[key])
            changed = True
        entries.append(entry)
    if changed:
        write_manifest(manifest_path(cwd, state_dir=state_dir), {**manifest, "entries": entries})


def execute_install(
    source,
    plan: tuple[InstallPlan, ...],
    cwd: Path,
    *,
    overwrite: bool | None = None,
    managed_entries: tuple[dict, ...] = (),
    force_managed: bool = False,
    state_dir: Path | None = None,
) -> None:
    """Stage every bundle, then replace targets with rollback on a later failure."""

    try:
        with _project_install_lock(cwd, state_dir=state_dir):
            execute_install_locked(
                source,
                plan,
                cwd,
                overwrite=overwrite,
                managed_entries=managed_entries,
                force_managed=force_managed,
                state_dir=state_dir,
            )
    except InstallError:
        raise
    except OSError as exc:
        raise InstallError(f"could not create or update skill directories: {exc}") from exc


def execute_install_locked(
    source,
    plan: tuple[InstallPlan, ...],
    cwd: Path,
    *,
    overwrite: bool | None = None,
    managed_entries: tuple[dict, ...] = (),
    force_managed: bool = False,
    state_dir: Path | None = None,
) -> None:
    """``execute_install`` for a caller that already holds ``_project_install_lock``.

    The lock is not re-entrant, so a caller that must do more work in the same
    critical section (the link store records referrers) uses this instead.
    """

    try:
        allow_overwrite = (
            overwrite if overwrite is not None else all(item.overwrite for item in plan)
        )
        recover_transaction(cwd, state_dir=state_dir)
        if managed_entries:
            current = load_project_manifest(cwd, state_dir=state_dir)["entries"]
            by_path = {entry["installPath"].casefold(): entry for entry in current}
            for expected in managed_entries:
                entry = by_path.get(expected["installPath"].casefold())
                if entry != expected:
                    raise InstallError("managed manifest changed before update; refusing changes")
                if force_managed and installation_missing(cwd, entry):
                    # --force puts a copy whose directory is gone back in place.
                    continue
                verify_entry(cwd, entry, force=force_managed)
        for item in plan:
            _validate_plan_target(item, cwd, allow_overwrite)
        _execute_install_locked(source, plan, cwd, allow_overwrite, state_dir=state_dir)
    except InstallError:
        raise
    except OSError as exc:
        raise InstallError(f"could not create or update skill directories: {exc}") from exc


def execute_remove(
    project: Path,
    entries: tuple[dict, ...],
    *,
    force: bool = False,
    missing: Collection[str] = (),
    keep_files: bool = False,
    state_dir: Path | None = None,
) -> None:
    """Remove only verified manifest entries, recording a recoverable transaction."""

    root = project.resolve()
    try:
        with _project_install_lock(root, state_dir=state_dir):
            execute_remove_locked(
                root,
                entries,
                force=force,
                missing=missing,
                keep_files=keep_files,
                state_dir=state_dir,
            )
    except InstallError:
        raise
    except OSError as exc:
        raise InstallError(f"could not remove managed skill directory: {exc}") from exc


def execute_remove_locked(
    project: Path,
    entries: tuple[dict, ...],
    *,
    force: bool = False,
    missing: Collection[str] = (),
    keep_files: bool = False,
    state_dir: Path | None = None,
) -> None:
    """``execute_remove`` for a caller that already holds ``_project_install_lock``.

    ``missing`` names (by ``installPath``) the entries the caller planned as
    "nothing is installed there": they are only dropped from the manifest, and
    only if their install path is still absent now. Every other entry must still
    be installed (an entry that vanished since the plan stops the removal, as the
    result would differ from what was shown). With ``keep_files`` every entry is
    dropped from the manifest and its files are left alone, unchecked; link
    entries are refused (the link would point into the shared store unmanaged).
    The default (no ``missing``) keeps the strict behaviour ``store gc`` relies on.
    """

    root = project.resolve()
    try:
        recover_transaction(root, state_dir=state_dir)
        manifest = load_project_manifest(root, state_dir=state_dir)
        selected_paths = {entry["installPath"].casefold() for entry in entries}
        current = [
            entry
            for entry in manifest["entries"]
            if entry["installPath"].casefold() in selected_paths
        ]
        if len(current) != len(selected_paths):
            raise InstallError("managed manifest changed before remove; refusing changes")
        planned = _plan_removal(root, current, force=force, missing=missing, keep_files=keep_files)
        retained = [
            entry
            for entry in manifest["entries"]
            if entry["installPath"].casefold() not in selected_paths
        ]
        _commit_removal(
            root, planned, {**manifest, "entries": retained}, force=force, state_dir=state_dir
        )
    except InstallError:
        raise
    except OSError as exc:
        raise InstallError(f"could not remove managed skill directory: {exc}") from exc


def _remove_operation(root: Path, entry: dict, target: Path) -> dict:
    """Build the journal operation that moves one installed entry aside."""

    backup = target.parent / f".{target.name}.skill-tools-backup-{uuid.uuid4().hex}"
    if entry["mode"] == "link":
        return {
            "kind": "link",
            "target": target.relative_to(root).as_posix(),
            "backup": backup.relative_to(root).as_posix(),
            "linkTarget": str(link_target(target)),
            "hadTarget": True,
            "replaced": False,
        }
    incoming = target.parent / f".{target.name}.unused-{uuid.uuid4().hex}"
    return {
        "target": target.relative_to(root).as_posix(),
        "incoming": incoming.relative_to(root).as_posix(),
        "backup": backup.relative_to(root).as_posix(),
        "hadTarget": True,
        "replaced": False,
        "newFiles": {},
    }


def _plan_removal(
    root: Path,
    current: list[dict],
    *,
    force: bool,
    missing: Collection[str],
    keep_files: bool,
) -> list[tuple[dict, dict]]:
    """Decide which entries a removal moves, paired with their journal operations."""

    forget = {path.casefold() for path in missing}
    planned: list[tuple[dict, dict]] = []
    for entry in current:
        if keep_files:
            if entry["mode"] == "link":
                raise InstallError(
                    f"--keep-files cannot be used with a link entry: {entry['installPath']}"
                )
            continue
        if entry["installPath"].casefold() in forget:
            if not installation_missing(root, entry):
                raise InstallError(
                    "managed installation reappeared after it was found missing; "
                    f"refusing changes: {entry['installPath']}"
                )
            continue
        target = verify_managed_entry(root, entry, force=force)
        planned.append((entry, _remove_operation(root, entry, target)))
    return planned


def _commit_removal(
    root: Path,
    planned: list[tuple[dict, dict]],
    remaining_manifest: dict,
    *,
    force: bool,
    state_dir: Path | None,
) -> None:
    """Apply a planned removal as a recoverable transaction."""

    path = manifest_path(root, state_dir=state_dir)
    before = path.read_text(encoding="utf-8") if path.exists() else None
    journal_file = _journal_path(root, state_dir=state_dir)
    operations = [operation for _, operation in planned]
    journal = {
        "schemaVersion": LINK_TRANSACTION_SCHEMA_VERSION
        if any(operation.get("kind") == "link" for operation in operations)
        else 1,
        "phase": "applying",
        "manifestBefore": before,
        "operations": operations,
    }
    _write_journal(journal_file, journal)
    try:
        for entry, operation in planned:
            target = _safe_project_entry_path(root, operation["target"])
            backup = _safe_project_entry_path(root, operation["backup"])
            # Re-check after the lock and immediately before moving the directory
            # (a link moves as itself; its target is never touched).
            verify_managed_entry(root, entry, force=force)
            target.rename(backup)
            operation["replaced"] = True
            _write_journal(journal_file, journal)
        write_manifest(path, validate_manifest(remaining_manifest))
        journal["phase"] = "committed"
        _write_journal(journal_file, journal)
        for operation in operations:
            _remove_directory(_safe_project_entry_path(root, operation["backup"]))
        journal_file.unlink(missing_ok=True)
    except Exception as exc:
        try:
            recover_transaction(root, state_dir=state_dir)
        except Exception as recovery_exc:
            raise InstallError(f"{exc}; transaction recovery stopped: {recovery_exc}") from exc
        if isinstance(exc, InstallError):
            raise
        if isinstance(exc, OSError):
            raise InstallError(f"could not remove managed skill directory: {exc}") from exc
        raise


def _execute_install_locked(
    source,
    plan: tuple[InstallPlan, ...],
    cwd: Path,
    overwrite: bool,
    *,
    state_dir: Path | None = None,
) -> None:
    root = cwd.resolve()
    manifest_file = manifest_path(root, state_dir=state_dir)
    manifest = load_project_manifest(root, state_dir=state_dir)
    previous_manifest = (
        manifest_file.read_text(encoding="utf-8") if manifest_file.exists() else None
    )
    journal_file = _journal_path(root, state_dir=state_dir)
    operations: list[dict] = []
    for item in plan:
        item.target.parent.mkdir(parents=True, exist_ok=True)
        incoming = (
            item.target.parent / f".{item.target.name}.skill-tools-incoming-{uuid.uuid4().hex}"
        )
        backup = item.target.parent / f".{item.target.name}.skill-tools-backup-{uuid.uuid4().hex}"
        operations.append(
            {
                "target": item.target.relative_to(root).as_posix(),
                "incoming": incoming.relative_to(root).as_posix(),
                "backup": backup.relative_to(root).as_posix(),
                "hadTarget": os.path.lexists(item.target),
                "replaced": False,
                "newFiles": {},
            }
        )
    journal = {
        "schemaVersion": 1,
        "phase": "applying",
        "manifestBefore": previous_manifest,
        "operations": operations,
    }
    _write_journal(journal_file, journal)
    try:
        for item, operation in zip(plan, operations, strict=True):
            incoming = _safe_project_entry_path(root, operation["incoming"])
            incoming.mkdir()
            _write_staging_bundle(source, item.bundle, incoming)
            hashes = _tree_hashes(incoming)
            if hashes is None:
                raise InstallError(
                    f"staged skill bundle contains an unsupported symlink: {incoming}"
                )
            operation["newFiles"] = hashes
            _write_journal(journal_file, journal)

        for item, operation in zip(plan, operations, strict=True):
            _validate_plan_target(item, root, overwrite)
            target = item.target
            incoming = _safe_project_entry_path(root, operation["incoming"])
            backup = _safe_project_entry_path(root, operation["backup"])
            if os.path.lexists(target):
                target.rename(backup)
            target.parent.mkdir(parents=True, exist_ok=True)
            incoming.rename(target)
            operation["replaced"] = True
            _write_journal(journal_file, journal)

        entries = list(manifest["entries"])
        for item in plan:
            entry = make_entry(
                canonical_id=item.bundle.canonical_id,
                bundle_name=item.bundle.name,
                target_name=item.target_name,
                destination=item.target.parent.relative_to(root).as_posix(),
                install_path=item.target,
                project_root=root,
                source_descriptor=source.descriptor,
                bundle=item.bundle,
                relativize_source=uses_project_state(root, state_dir),
            )
            entries = [
                old
                for old in entries
                if not (
                    old["canonicalId"] == entry["canonicalId"]
                    and old["installPath"].casefold() == entry["installPath"].casefold()
                )
            ]
            entries.append(entry)
        write_manifest(manifest_file, validate_manifest({**manifest, "entries": entries}))
        journal["phase"] = "committed"
        _write_journal(journal_file, journal)
        for operation in operations:
            _remove_directory(_safe_project_entry_path(root, operation["backup"]))
        journal_file.unlink(missing_ok=True)
    except Exception as exc:
        try:
            recover_transaction(root, state_dir=state_dir)
        except Exception as recovery_exc:
            raise InstallError(f"{exc}; transaction recovery stopped: {recovery_exc}") from exc
        if isinstance(exc, InstallError):
            raise
        if isinstance(exc, OSError):
            raise InstallError(f"could not replace skill directory: {exc}") from exc
        raise
