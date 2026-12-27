"""Copy installs, removals and version updates of managed skill directories."""

from __future__ import annotations

import os
import uuid
from collections.abc import Collection
from pathlib import Path, PurePosixPath

from .manifest import validate_manifest, with_version, write_manifest
from .manifest_entries import make_entry
from .manifest_verify import installation_missing, verify_entry, verify_managed_entry
from .note_guard import refuse_unsaved_notes
from .plan import InstallPlan, _validate_plan_target
from .state import (
    _project_install_lock,
    _safe_project_entry_path,
    load_project_manifest,
    manifest_path,
    uses_project_state,
)
from .transaction import (
    LINK_TRANSACTION_SCHEMA_VERSION,
    _tree_hashes,
    journaled_transaction,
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
            _validate_plan_target(item, cwd, overwrite)
        _execute_install_locked(
            source, plan, cwd, overwrite, state_dir=state_dir, discard_notes=force_managed
        )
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
        moved = _select_removals(root, current, force=force, missing=missing, keep_files=keep_files)
        operations = [_removal_operation(root, entry, target) for entry, target in moved]
        has_link = any(operation.get("kind") == "link" for operation in operations)
        with journaled_transaction(
            root,
            operations,
            schema_version=LINK_TRANSACTION_SCHEMA_VERSION if has_link else 1,
            os_error_message="could not remove managed skill directory",
            state_dir=state_dir,
        ) as record:
            for (entry, _), operation in zip(moved, operations, strict=True):
                target = _safe_project_entry_path(root, operation["target"])
                backup = _safe_project_entry_path(root, operation["backup"])
                # Re-check after the lock and immediately before moving the directory
                # (a link moves as itself; its target is never touched).
                _verify_removal(root, entry, force=force)
                target.rename(backup)
                operation["replaced"] = True
                record()
            retained = [
                entry
                for entry in manifest["entries"]
                if entry["installPath"].casefold() not in selected_paths
            ]
            write_manifest(
                manifest_path(root, state_dir=state_dir),
                validate_manifest({**manifest, "entries": retained}),
            )
    except InstallError:
        raise
    except OSError as exc:
        raise InstallError(f"could not remove managed skill directory: {exc}") from exc


def _select_removals(
    root: Path,
    entries: list[dict],
    *,
    force: bool,
    missing: Collection[str],
    keep_files: bool,
) -> list[tuple[dict, Path]]:
    """The entries whose files must go, with their verified install paths.

    Entries left out are only dropped from the manifest (``keep_files``, or
    planned as ``missing`` and still absent).
    """

    forget = {path.casefold() for path in missing}
    selected: list[tuple[dict, Path]] = []
    for entry in entries:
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
        selected.append((entry, _verify_removal(root, entry, force=force)))
    return selected


def _verify_removal(root: Path, entry: dict, *, force: bool) -> Path:
    """``verify_managed_entry``, and no unsaved repo notes in a directory that will go."""

    path = verify_managed_entry(root, entry, force=force)
    if entry["mode"] == "copy" and not force:
        refuse_unsaved_notes(path, entry["files"], {})
    return path


def _removal_operation(root: Path, entry: dict, target: Path) -> dict:
    """The journal operation that moves one installed skill to its backup."""

    def sibling(label: str) -> str:
        path = target.parent / f".{target.name}.{label}-{uuid.uuid4().hex}"
        return path.relative_to(root).as_posix()

    if entry["mode"] == "link":
        return {
            "kind": "link",
            "target": target.relative_to(root).as_posix(),
            "backup": sibling("skill-tools-backup"),
            "linkTarget": str(link_target(target)),
            "hadTarget": True,
            "replaced": False,
        }
    return {
        "target": target.relative_to(root).as_posix(),
        "incoming": sibling("unused"),
        "backup": sibling("skill-tools-backup"),
        "hadTarget": True,
        "replaced": False,
        "newFiles": {},
    }


def _execute_install_locked(
    source,
    plan: tuple[InstallPlan, ...],
    cwd: Path,
    overwrite: bool | None,
    *,
    state_dir: Path | None = None,
    discard_notes: bool = False,
) -> None:
    root = cwd.resolve()
    manifest_file = manifest_path(root, state_dir=state_dir)
    manifest = load_project_manifest(root, state_dir=state_dir)
    recorded = {entry["installPath"].casefold(): entry["files"] for entry in manifest["entries"]}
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
    with journaled_transaction(
        root,
        operations,
        schema_version=1,
        os_error_message="could not replace skill directory",
        state_dir=state_dir,
    ) as record:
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
            record()

        for item, operation in zip(plan, operations, strict=True):
            _validate_plan_target(item, root, overwrite)
            target = item.target
            incoming = _safe_project_entry_path(root, operation["incoming"])
            backup = _safe_project_entry_path(root, operation["backup"])
            if os.path.lexists(target):
                if not discard_notes:
                    refuse_unsaved_notes(
                        target,
                        recorded.get(operation["target"].casefold(), {}),
                        operation["newFiles"],
                    )
                target.rename(backup)
            target.parent.mkdir(parents=True, exist_ok=True)
            incoming.rename(target)
            operation["replaced"] = True
            record()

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
