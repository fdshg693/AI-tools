"""Link installs: place directory links into the store and record them, as one transaction."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from .manifest import validate_manifest, write_manifest
from .manifest_entries import make_link_entry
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
    journaled_transaction,
    recover_transaction,
)
from ..models import InstallError
from ..fs_links import create_dir_link, is_link_like


def execute_link_install(
    source_descriptor,
    plan: tuple[InstallPlan, ...],
    cwd: Path,
    *,
    overwrite: bool | None = None,
    state_dir: Path | None = None,
) -> None:
    """Place directory links for ``link`` plans and record them, as one transaction.

    The store entries the links point at must already exist (``Store.ensure``
    runs first, under the store lock; this takes only the project lock).
    """

    try:
        with _project_install_lock(cwd, state_dir=state_dir):
            execute_link_install_locked(
                source_descriptor, plan, cwd, overwrite=overwrite, state_dir=state_dir
            )
    except InstallError:
        raise
    except OSError as exc:
        raise InstallError(f"could not create skill links: {exc}") from exc


def execute_link_install_locked(
    source_descriptor,
    plan: tuple[InstallPlan, ...],
    cwd: Path,
    *,
    overwrite: bool | None = None,
    state_dir: Path | None = None,
) -> None:
    """``execute_link_install`` for a caller that already holds ``_project_install_lock``."""

    root = cwd.resolve()
    try:
        recover_transaction(root, state_dir=state_dir)
        for item in plan:
            if item.mode != "link" or item.link_target is None or item.store_path is None:
                raise InstallError(f"install plan is not a link plan: {item.target}")
            if is_link_like(item.link_target) or not item.link_target.is_dir():
                raise InstallError(f"skill store entry is missing: {item.link_target}")
            _validate_plan_target(item, root, overwrite)
        manifest_file = manifest_path(root, state_dir=state_dir)
        manifest = load_project_manifest(root, state_dir=state_dir)
        recorded = {
            entry["installPath"].casefold(): entry["files"] for entry in manifest["entries"]
        }
        operations: list[dict] = []
        for item in plan:
            had_target = os.path.lexists(item.target)
            backup = (
                item.target.parent / f".{item.target.name}.skill-tools-backup-{uuid.uuid4().hex}"
            )
            operations.append(
                {
                    "kind": "link",
                    "target": item.target.relative_to(root).as_posix(),
                    "backup": backup.relative_to(root).as_posix() if had_target else None,
                    "linkTarget": str(item.link_target),
                    "hadTarget": had_target,
                    "replaced": False,
                }
            )
        with journaled_transaction(
            root,
            operations,
            schema_version=LINK_TRANSACTION_SCHEMA_VERSION,
            os_error_message="could not create skill link",
            state_dir=state_dir,
        ) as record:
            for item, operation in zip(plan, operations, strict=True):
                _validate_plan_target(item, root, overwrite)
                target = _safe_project_entry_path(root, operation["target"])
                if operation["backup"] is not None:
                    refuse_unsaved_notes(
                        target, recorded.get(operation["target"].casefold(), {}), {}
                    )
                    # A directory or link moves as itself; nothing is followed.
                    target.rename(_safe_project_entry_path(root, operation["backup"]))
                    operation["replaced"] = True
                    record()
                create_dir_link(target, item.link_target)

            entries = list(manifest["entries"])
            for item in plan:
                entry = make_link_entry(
                    canonical_id=item.bundle.canonical_id,
                    bundle_name=item.bundle.name,
                    target_name=item.target_name,
                    destination=item.target.parent.relative_to(root).as_posix(),
                    install_path=item.target,
                    project_root=root,
                    source_descriptor=source_descriptor,
                    store_path=item.store_path,
                    version=item.bundle.version,
                    relativize_source=uses_project_state(root, state_dir),
                )
                entries = [
                    old
                    for old in entries
                    if old["installPath"].casefold() != entry["installPath"].casefold()
                ]
                entries.append(entry)
            write_manifest(manifest_file, validate_manifest({**manifest, "entries": entries}))
    except InstallError:
        raise
    except OSError as exc:
        raise InstallError(f"could not create skill links: {exc}") from exc
