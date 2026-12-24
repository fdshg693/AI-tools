"""Placing link installs through the store, and reading a link entry's store record."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any

from ..fs_links import same_path
from ..models import InstallError, SkillBundle
from .link_install import execute_link_install
from .plan import InstallPlan
from .state import load_project_manifest, _project_install_lock
from .transaction import recover_transaction
from .manifest import MANIFEST_RELATIVE_PATH
from .manifest_verify import link_install_path, link_store_root
from .store import Store
from .store_keys import Referrer, entry_relative_path


def install_links(
    store: Store,
    source,
    plan: Sequence[InstallPlan],
    project_root: Path,
    *,
    overwrite: bool | None = None,
    state_dir: Path | None = None,
) -> tuple[InstallPlan, ...]:
    """Link install: ensure the store entries, then place the links in the project.

    Two transactions, never nested: the store (entries + referrer records) under
    the store lock, then the links and the project manifest under the project
    lock. If the project step fails, the referrer records it added are taken
    back and the records of links it left in place are restored; a record that
    survives anyway is harmless (``collect_garbage`` drops it once its grace
    period is over and no link exists).
    """

    root = project_root.resolve()
    store.ensure_outside(root, "project root")
    for item in plan:
        # The parent: an existing link at the target would resolve into the store.
        store.ensure_outside(item.target.parent, "skill destination")
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
        before = load_project_manifest(root, state_dir=state_dir)["entries"]
    previous = {entry["installPath"].casefold(): entry for entry in before}

    bundles: dict[str, SkillBundle] = {}
    for item in plan:
        bundles.setdefault(item.bundle.canonical_id, item.bundle)
    relative = {
        canonical_id: entry_relative_path(source.descriptor, bundle)
        for canonical_id, bundle in bundles.items()
    }
    install_paths = [item.target.relative_to(root).as_posix() for item in plan]
    referrers = [
        Referrer(
            project_root=root,
            install_path=install_path,
            canonical_id=item.bundle.canonical_id,
            store_path=relative[item.bundle.canonical_id],
        )
        for item, install_path in zip(plan, install_paths, strict=True)
    ]
    entries = {
        entry.canonical_id: entry
        for entry in store.ensure(source, tuple(bundles.values()), referrers=referrers)
    }
    link_plan = tuple(
        replace(
            item,
            # The link records what the store entry holds, which an existing
            # entry may hold at an older version than the catalog's.
            bundle=replace(
                item.bundle, version=entries[item.bundle.canonical_id].entry.get("version")
            ),
            mode="link",
            store_path=entries[item.bundle.canonical_id].store_path,
            link_target=entries[item.bundle.canonical_id].path,
        )
        for item in plan
    )
    try:
        execute_link_install(
            source.descriptor, link_plan, root, overwrite=overwrite, state_dir=state_dir
        )
    except Exception:
        restored: list[Referrer] = []
        for install_path in install_paths:
            old = previous.get(install_path.casefold())
            if old is None or old["mode"] != "link":
                continue
            link = root.joinpath(*PurePosixPath(install_path).parts)
            old_root = link_store_root(link, old)
            if old_root is not None and same_path(old_root, store.root):
                restored.append(Referrer(root, install_path, old["canonicalId"], old["store"]))
        try:
            store.remove_referrers(root, install_paths)
            store.record_referrers(restored)
        except InstallError:
            pass  # stale records are only kept until `store gc` checks them
        raise
    return link_plan


def load_store_manifest(base: Path) -> dict:
    """The manifest of the store at ``base``.

    Read without the store lock or journal recovery, so this never changes the store.
    """

    return load_project_manifest(base, state_dir=base / MANIFEST_RELATIVE_PATH.parent)


def find_store_record(manifest: Mapping[str, Any], store_path: object) -> dict[str, Any] | None:
    """The store manifest's record for a link entry's ``store`` path, or None."""

    wanted = str(store_path).casefold()
    for item in manifest["entries"]:
        if item["installPath"].casefold() == wanted:
            return item
    return None


def link_entry_files(project_root: Path, entry: Mapping[str, Any]) -> dict[str, str] | None:
    """The per-file hashes of the store entry a project link entry points at.

    A link entry records no files; the store's own manifest does. The store is
    the one the link actually points into (not the configured one), read
    without its lock or journal recovery, so this never changes the store.
    None when the link, the store manifest or the store entry is missing.
    """

    try:
        link = link_install_path(project_root, entry)
        base = link_store_root(link, entry)
        if base is None:
            return None
        manifest = load_store_manifest(base)
    except (InstallError, OSError):
        return None
    record = find_store_record(manifest, entry["store"])
    return None if record is None else dict(record["files"])
