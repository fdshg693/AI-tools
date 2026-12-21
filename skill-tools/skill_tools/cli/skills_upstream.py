"""`skills upstream`: write skill files edited at the install location back to the local source.

A link entry's files live in the skill store: the store entry is planned and
re-recorded under the store lock, while copy entries use the project lock.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from ..catalog import discover_catalog
from ..config import create_source
from ..feedback import resolve_fb_root
from ..feedback.records import STATUS_OPEN, iter_records
from ..install.manifest import write_manifest
from ..install.manifest_verify import (
    installation_missing,
    link_store_root,
    resolve_install_path,
    verify_link_entry,
)
from ..install.policy import BundlePolicy, load_bundle_policy
from ..install.scope import InstallScope
from ..install.state import _project_install_lock, load_project_manifest, manifest_path
from ..install.store import Store
from ..install.transaction import recover_transaction
from ..install.upstream import (
    ADD,
    CONFLICT,
    DELETE,
    SAME,
    SKIP_DELETED,
    SKIP_IGNORED,
    SKIP_NEW,
    WRITE,
    EntryUpstream,
    UpstreamOptions,
    apply_upstream,
    plan_entry,
)
from ..models import CatalogError, ConfigError, InstallError, SourceError
from ..source import LocalSource
from .arguments import _entry_matches_source, _load_runtime_config, _source_description
from .skills_common import _select_managed_entries

_SKIP_REASONS = {
    SKIP_DELETED: "deleted here (pass --include-deleted to delete it from the source)",
    SKIP_NEW: "new file (pass --include-new to add it to the source)",
}


def _command_upstream(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    if args.all == bool(args.skills):
        raise ConfigError("upstream needs skill names or --all (not both)")
    config = _load_runtime_config(args, cwd, scope=scope)
    source = create_source(config)
    if not isinstance(source, LocalSource):
        raise SourceError(
            "skills upstream writes only to a local source (a clone on this machine); the "
            "configured source is GitHub"
        )
    records = {record.canonical_id: record for record in discover_catalog(source)}
    policy = load_bundle_policy(source)
    options = UpstreamOptions(
        force=args.force, include_new=args.include_new, include_deleted=args.include_deleted
    )
    restored = _include_restored(source, policy)

    def plan(entry: dict, install_dir: Path) -> EntryUpstream:
        record = records.get(entry["canonicalId"])
        if record is None:
            raise CatalogError(
                f"{entry['canonicalId']} is no longer in the catalog (moved or renamed?); "
                "not writing to its old place"
            )
        return plan_entry(
            entry,
            install_dir,
            entry["files"],
            source.root,
            source.root / Path(*record.directory.parts),
            policy,
            options,
            restored_by_include=lambda relative, d=record.directory: restored(d, relative),
        )

    root, state_dir = scope.root, scope.state_dir
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
        manifest = load_project_manifest(root, state_dir=state_dir)
        targets = _targets(args, scope, manifest["entries"], source)
        copies = [entry for entry in targets if entry["mode"] == "copy"]
        copy_plans = _plan_copies(root, copies, plan)
    if not targets:
        print("(no managed skills to upstream)")
        return 0
    stores = _link_stores(root, [entry for entry in targets if entry["mode"] == "link"])
    link_plans: dict[Store, list[EntryUpstream]] = {}
    for store, store_paths in stores.items():
        with store.locked_manifest() as store_manifest:
            link_plans[store] = _plan_links(store, store_manifest, store_paths, plan)
    plans = [*copy_plans, *(item for group in link_plans.values() for item in group)]
    _print_plans(plans, scope, dry_run=args.dry_run)
    _stop_on_conflicts(plans)
    print(f"source: {_source_description(source)}", file=sys.stderr)
    changing = [item for item in plans if item.changes]
    if args.dry_run or not changing:
        return 0

    # Each group is planned again under its own lock and written only if
    # nothing moved since the first plan. The project lock and a store lock
    # are never held together.
    written: list[Path] = []
    if any(item.changes for item in copy_plans):
        with _project_install_lock(root, state_dir=state_dir):
            recover_transaction(root, state_dir=state_dir)
            manifest = load_project_manifest(root, state_dir=state_dir)
            current = {entry["installPath"]: entry for entry in manifest["entries"]}
            again = _plan_copies(
                root, [current.get(entry["installPath"]) for entry in copies], plan
            )
            _require_same(copy_plans, again)
            written += apply_upstream(
                [item for item in again if item.changes],
                lambda files: _record(root, state_dir, manifest, files),
            )
    for store, store_paths in stores.items():
        if not any(item.changes for item in link_plans[store]):
            continue
        with store.locked_manifest() as store_manifest:
            again = _plan_links(store, store_manifest, store_paths, plan)
            _require_same(link_plans[store], again)
            written += apply_upstream(
                [item for item in again if item.changes],
                lambda files, m=store_manifest, s=store: s.record_files_locked(m, files),
            )
    _print_follow_up(written, [item.entry for item in changing], config)
    return 0


def _plan_copies(root: Path, entries: Sequence[dict | None], plan) -> list[EntryUpstream]:
    plans = []
    for entry in entries:
        if entry is None:
            raise InstallError("a managed skill was removed while planning; run upstream again")
        plans.append(plan(entry, resolve_install_path(root, entry)))
    return plans


def _link_stores(root: Path, entries: Sequence[dict]) -> dict[Store, list[str]]:
    """The stores the link entries point into, with each one's store paths (deduplicated)."""

    stores: dict[Store, list[str]] = {}
    for entry in entries:
        link = verify_link_entry(root, entry)
        base = link_store_root(link, entry)
        assert base is not None  # verify_link_entry checked the link
        paths = stores.setdefault(Store(base), [])
        if entry["store"].casefold() not in {path.casefold() for path in paths}:
            paths.append(entry["store"])
    return stores


def _plan_links(
    store: Store, store_manifest: dict, store_paths: Sequence[str], plan
) -> list[EntryUpstream]:
    """Plan the store entries the links point at: the store copy is what was edited."""

    by_path = {entry["installPath"].casefold(): entry for entry in store_manifest["entries"]}
    plans = []
    for store_path in store_paths:
        entry = by_path.get(store_path.casefold())
        if entry is None:
            raise InstallError(f"the skill store {store.root} has no entry {store_path}")
        plans.append(plan(entry, resolve_install_path(store.root, entry)))
    return plans


def _signature(plans: Sequence[EntryUpstream]) -> list[tuple]:
    return [
        (
            item.entry["installPath"],
            action.relative,
            action.action,
            action.local_hash,
            action.source_hash,
        )
        for item in plans
        for action in item.files
    ]


def _require_same(first: Sequence[EntryUpstream], again: Sequence[EntryUpstream]) -> None:
    if _signature(first) != _signature(again):
        raise InstallError(
            "the installed files or the source changed while planning; nothing more was "
            "written, run upstream again"
        )


def _stop_on_conflicts(plans: Sequence[EntryUpstream]) -> None:
    conflicts = [(item, action) for item in plans for action in item.conflicts]
    if not conflicts:
        return
    for item, action in conflicts:
        print(
            f"conflict: {item.entry['canonicalId']}: {action.relative}: {action.detail}",
            file=sys.stderr,
        )
    print(
        "nothing was written; reconcile the source first, or pass --force to keep "
        "the installed version",
        file=sys.stderr,
    )
    raise InstallError(f"{len(conflicts)} conflicting file(s)")


def _targets(
    args: argparse.Namespace, scope: InstallScope, entries: Sequence[dict], source
) -> list[dict]:
    """The entries to upstream; with --all, the ones that cannot be are skipped with a note."""

    named = not args.all
    selected = _select_managed_entries(entries, args.skills if named else ())
    targets: list[dict] = []
    for entry in selected:
        name = entry["canonicalId"]
        problem: Exception | None = None
        if not _entry_matches_source(entry, source, scope.root):
            problem = SourceError(
                f"{name} was installed from another source than the configured one; "
                "not writing to a different clone"
            )
        elif installation_missing(scope.root, entry):
            problem = InstallError(
                f"{name}: the installed directory is gone; nothing to write back "
                "(this never deletes the skill from the source)"
            )
        elif entry["mode"] == "link":
            try:
                verify_link_entry(scope.root, entry)
            except InstallError as exc:
                problem = exc
        if problem is None:
            targets.append(entry)
        elif named:
            raise problem
        else:
            print(f"skip: {problem}", file=sys.stderr)
    return targets


def _include_restored(source: LocalSource, policy: BundlePolicy):
    """``(skill_dir, relative) -> bool``: in the bundle only through `.skill-tools` include:."""

    if not policy.include_lines:
        return lambda _directory, _relative: False
    without = BundlePolicy(exclude_lines=policy.exclude_lines)
    visible: dict[PurePosixPath, set[str]] = {}

    def restored(directory: PurePosixPath, relative: str) -> bool:
        if not policy.included(relative):
            return False
        if directory not in visible:
            visible[directory] = {
                path.relative_to(directory).as_posix() for path in source.list_files((directory,))
            }
        return relative not in visible[directory] or not without.keep(relative)

    return restored


def _print_plans(plans: Sequence[EntryUpstream], scope: InstallScope, *, dry_run: bool) -> None:
    for plan in plans:
        name = plan.entry["canonicalId"]
        shown = [item for item in plan.files if item.action in (WRITE, ADD, DELETE, SAME)]
        if not shown and not any(item.action == CONFLICT for item in plan.files):
            print(f"unchanged\t{name}\t{_display(scope, plan.install_dir)}")
        for item in shown:
            verb = item.action
            if item.action == SAME:
                verb = "same"
            elif dry_run:
                verb = f"would {item.action}"
            detail = f"\t({item.detail})" if item.detail else ""
            print(f"{verb}\t{name}\t{item.relative}{detail}")
        for item in plan.files:
            if item.action in (SKIP_DELETED, SKIP_IGNORED, SKIP_NEW):
                reason = _SKIP_REASONS.get(item.action, item.detail)
                print(f"skip: {name}: {item.relative}: {reason}", file=sys.stderr)


def _display(scope: InstallScope, path: Path) -> str:
    """The scope-relative path, or ``store <path>`` for a link entry's store copy."""

    if path.is_relative_to(scope.root):
        return scope.display(path)
    return f"store {path}"


def _record(root: Path, state_dir: Path, manifest: dict, files: dict[str, dict[str, str]]) -> None:
    entries = [
        {**entry, "files": files[entry["installPath"]]} if entry["installPath"] in files else entry
        for entry in manifest["entries"]
    ]
    write_manifest(manifest_path(root, state_dir=state_dir), {**manifest, "entries": entries})


def _git_toplevel(directory: Path) -> Path | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return Path(result.stdout.strip())


def _print_follow_up(written: Sequence[Path], entries: Sequence[dict], config) -> None:
    if not written:
        print("nothing to write; the manifest now records the files that already match")
        return
    counts: dict[Path, int] = {}
    for path in written:
        top = _git_toplevel(path.parent if path.parent.exists() else path.parent.parent)
        if top is not None:
            counts[top] = counts.get(top, 0) + 1
    print(f"wrote {len(written)} file(s) to the source", file=sys.stderr)
    for top, count in sorted(counts.items()):
        print(f"  {count} file(s) in the git repository {top}", file=sys.stderr)
    if counts:
        print(
            "next: bump meta.version of the changed skills, then commit in the repository "
            "above (for a submodule, commit there first and then update the pointer)",
            file=sys.stderr,
        )
    _print_feedback_notes(entries, config)


def _print_feedback_notes(entries: Sequence[dict], config) -> None:
    try:
        fb_root = resolve_fb_root(config)
        open_counts: dict[str, int] = {}
        for record in iter_records(fb_root, "skill"):
            if record.status == STATUS_OPEN:
                open_counts[record.folder] = open_counts.get(record.folder, 0) + 1
    except (OSError, ConfigError):
        return
    for name in sorted({entry["bundleName"] for entry in entries}):
        count = open_counts.get(name, 0)
        if count:
            print(
                f"note: {name} has {count} open feedback item(s): "
                f"`skill-tools feedback list {name}`; close the fixed ones with "
                "`skill-tools feedback resolve`",
                file=sys.stderr,
            )
