"""`skills upstream`: write skill files edited at the install location back to the local source.

A link entry's files live in the skill store: the store entry is planned and
re-recorded under the store lock, while copy entries use the project lock.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import replace
from functools import partial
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
from ..install.store_links import link_entry_files
from ..install.upstream import (
    ADD,
    CONFLICT,
    DELETE,
    SAME,
    SOURCE_CHANGES,
    SKIP_DELETED,
    SKIP_IGNORED,
    SKIP_NEW,
    SKIP_NOTE,
    WRITE,
    EntryUpstream,
    UpstreamOptions,
    apply_upstream,
    git_ignored,
    patch_entry,
    plan_entry,
    source_file_path,
)
from ..models import CatalogError, ConfigError, InstallError, SourceError
from ..repo_notes import SHARED_COPY, NoteWriter, is_note_path, note_selection
from ..source import GitHubSource, LocalSource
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
    if args.patch is not None:
        return _command_patch(args, cwd, scope, config)
    source = create_source(config)
    if not isinstance(source, LocalSource):
        raise SourceError(
            "skills upstream writes only to a local source (a clone on this machine); the "
            "configured source is GitHub: pass --patch to get the changes as a diff"
        )
    records = {record.canonical_id: record for record in discover_catalog(source)}
    policy = load_bundle_policy(source)
    options = UpstreamOptions(
        force=args.force,
        include_new=args.include_new,
        include_deleted=args.include_deleted,
        notes=_note_writer(config, scope),
    )
    restored = _include_restored(source, policy)

    def plan(entry: dict, install_dir: Path, options: UpstreamOptions) -> EntryUpstream:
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

    plan_copy = partial(plan, options=options)
    plan_link = partial(plan, options=_for_shared_copy(options))
    root, state_dir = scope.root, scope.state_dir
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
        manifest = load_project_manifest(root, state_dir=state_dir)
        targets = _targets(args, scope, manifest["entries"], source)
        copies = [entry for entry in targets if entry["mode"] == "copy"]
        copy_plans = _plan_copies(root, copies, plan_copy)
    if not targets:
        print("(no managed skills to upstream)")
        return 0
    stores = _link_stores(root, [entry for entry in targets if entry["mode"] == "link"])
    link_plans: dict[Store, list[EntryUpstream]] = {}
    for store, store_paths in stores.items():
        with store.locked_manifest() as store_manifest:
            link_plans[store] = _plan_links(store, store_manifest, store_paths, plan_link)
    plans = [*copy_plans, *(item for group in link_plans.values() for item in group)]
    _print_plans(plans, scope, dry_run=args.dry_run)
    _stop_on_conflicts(plans)
    _warn_published_notes(
        action.relative for item in plans for action in item.files if action.action in (WRITE, ADD)
    )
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
                root, [current.get(entry["installPath"]) for entry in copies], plan_copy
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
            again = _plan_links(store, store_manifest, store_paths, plan_link)
            _require_same(link_plans[store], again)
            written += apply_upstream(
                [item for item in again if item.changes],
                lambda files, m=store_manifest, s=store: s.record_files_locked(m, files),
            )
    _print_follow_up(written, changing, config)
    return 0


def _note_writer(config, scope: InstallScope) -> NoteWriter:
    if scope.is_global:
        return NoteWriter(None, SHARED_COPY)
    selection = note_selection(config, scope.root)
    return NoteWriter(selection.own, selection.reason)


def _for_shared_copy(options: UpstreamOptions) -> UpstreamOptions:
    """For a link entry: the store's record must not hold the notes of one repository."""

    return replace(options, notes=NoteWriter(None, SHARED_COPY))


def _warn_published_notes(relatives: Iterable[str]) -> None:
    if any(is_note_path(relative) for relative in relatives):
        print(
            "note: repo notes become part of the source repository; do not include secrets or "
            "private names",
            file=sys.stderr,
        )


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
        "nothing was written; reconcile the source first, pass --force to keep the "
        "installed version, or pass --patch to hand the changes over as a diff",
        file=sys.stderr,
    )
    raise InstallError(f"{len(conflicts)} conflicting file(s)")


def _targets(
    args: argparse.Namespace, scope: InstallScope, entries: Sequence[dict], source
) -> list[dict]:
    """The entries to upstream; with --all, the ones that cannot be are skipped with a note.

    ``source`` None (``--patch``) accepts entries from any source.
    """

    named = not args.all
    selected = _select_managed_entries(entries, args.skills if named else ())
    targets: list[dict] = []
    for entry in selected:
        name = entry["canonicalId"]
        problem: Exception | None = None
        if source is not None and not _entry_matches_source(entry, source, scope.root):
            problem = SourceError(
                f"{name} was installed from another source than the configured one; "
                "not writing to a different clone (pass --patch to get a diff)"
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


def _command_patch(args: argparse.Namespace, cwd: Path, scope: InstallScope, config) -> int:
    """``--patch``: print or save the diff from each entry's source; nothing is written there."""

    if args.force:
        raise ConfigError("--patch writes nothing to the source; it does not take --force")
    options = UpstreamOptions(
        include_new=args.include_new,
        include_deleted=args.include_deleted,
        notes=_note_writer(config, scope),
    )
    root, state_dir = scope.root, scope.state_dir
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
        manifest = load_project_manifest(root, state_dir=state_dir)
    targets = _targets(args, scope, manifest["entries"], None)
    bases = _PatchBases(root)
    diffs: list[str] = []
    published: list[str] = []
    for entry in targets:
        install_dir, base_hashes = _patch_location(root, entry)
        chosen = _for_shared_copy(options) if entry["mode"] == "link" else options
        files = bases.patch(entry, install_dir, base_hashes, chosen)
        published += [item.relative for item in files if item.diff is not None]
        name = entry["canonicalId"]
        for item in files:
            if item.diff is not None:
                diffs.append(item.diff)
                print(f"patch\t{name}\t{item.relative}", file=sys.stderr)
            else:
                print(f"skip: {name}: {item.relative}: {item.skip}", file=sys.stderr)
    _warn_published_notes(published)
    return emit_patch(diffs, args.patch, cwd)


def emit_patch(diffs: Sequence[str], target: str, cwd: Path) -> int:
    """Print the diffs (``target`` "-") or save them to the file ``target``."""

    text = "".join(diffs)
    if not text:
        print("(nothing to patch)", file=sys.stderr)
        return 0
    if target == "-":
        sys.stdout.flush()
        stream = getattr(sys.stdout, "buffer", None)
        if stream is not None:
            stream.write(text.encode("utf-8"))
            stream.flush()
        else:
            sys.stdout.write(text)
        return 0
    destination = Path(target).expanduser()
    if not destination.is_absolute():
        destination = cwd / destination
    try:
        destination.write_bytes(text.encode("utf-8"))
    except OSError as exc:
        raise ConfigError(f"could not write the patch: {destination}: {exc}") from exc
    print(
        f"wrote {len(diffs)} file diff(s) to {destination}; in the source repository: "
        f"git apply {destination}",
        file=sys.stderr,
    )
    return 0


def _patch_location(root: Path, entry: dict) -> tuple[Path, dict[str, str]]:
    """Where the edited files are and their recorded base: the store copy for a link entry."""

    if entry["mode"] != "link":
        return resolve_install_path(root, entry), entry["files"]
    link = verify_link_entry(root, entry)
    base = link_store_root(link, entry)
    hashes = link_entry_files(root, entry)
    if base is None or hashes is None:
        raise InstallError(f"{entry['canonicalId']}: the skill store entry cannot be read")
    store_entry = {**entry, "installPath": entry["store"], "files": hashes}
    return resolve_install_path(Store(base).root, store_entry), hashes


class _PatchBases:
    """The original content of a skill's files, from the source each entry was installed from.

    A local source is read from disk (a file is the original only while it still
    hashes as recorded); a GitHub source is fetched at the commit recorded in
    the manifest. Sources are opened once per run; a local clone that is gone
    gives no originals.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self._sources: dict[tuple, object | None] = {}

    def open(self, recorded: dict):
        """The source an entry was installed from (None: a local clone that is gone)."""

        return self._open(recorded)

    def _open(self, recorded: dict):
        if recorded.get("type") == "local":
            path = Path(str(recorded.get("path"))).expanduser()
            if not path.is_absolute():
                path = self.root / path
            key: tuple = ("local", str(path.resolve()))
            if key not in self._sources:
                self._sources[key] = LocalSource(path) if path.is_dir() else None
        else:
            # The manifest always records the commit a GitHub entry was installed from.
            commit = str(recorded["commit"])
            key = ("github", recorded["owner"], recorded["repository"], commit)
            if key not in self._sources:
                self._sources[key] = GitHubSource(
                    str(recorded["owner"]), str(recorded["repository"]), commit
                )
        return self._sources[key]

    def patch(self, entry: dict, install_dir: Path, base_hashes: dict[str, str], options):
        source = self._open(entry["source"])
        skill_dir = PurePosixPath(entry["canonicalId"]).parent
        if source is None:
            print(
                f"note: {entry['canonicalId']}: its source cannot be read (the clone is gone); "
                "changed files are left out",
                file=sys.stderr,
            )
            policy = BundlePolicy()
            restored = lambda _relative: False  # noqa: E731
        else:
            policy = load_bundle_policy(source)
            check = _include_restored(source, policy)
            restored = lambda relative: check(skill_dir, relative)  # noqa: E731
        return patch_entry(
            install_dir,
            base_hashes,
            skill_dir,
            lambda relative: _read_base(source, skill_dir, relative),
            policy,
            options,
            restored_by_include=restored,
            ignored=lambda relatives: _ignored(source, skill_dir, relatives),
        )


def _read_base(source, skill_dir: PurePosixPath, relative: str) -> tuple[bytes, Path | None] | None:
    if isinstance(source, LocalSource):
        try:
            path = source_file_path(source.root, source.root / Path(*skill_dir.parts), relative)
        except SourceError:
            return None
        return (path.read_bytes(), path) if path.is_file() else None
    if isinstance(source, GitHubSource):
        try:
            return source.read_file(skill_dir / relative), None
        except SourceError:
            return None
    return None


def _ignored(source, skill_dir: PurePosixPath, relatives: list[str]) -> set[str]:
    if not isinstance(source, LocalSource):
        return set()
    directory = source.root / Path(*skill_dir.parts)
    return git_ignored(directory, relatives) if directory.is_dir() else set()


def _include_restored(source, policy: BundlePolicy):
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
            if item.action in (SKIP_DELETED, SKIP_IGNORED, SKIP_NEW, SKIP_NOTE):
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


def _print_follow_up(written: Sequence[Path], plans: Sequence[EntryUpstream], config) -> None:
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
        changed = [
            is_note_path(action.relative)
            for plan in plans
            for action in plan.files
            if action.action in SOURCE_CHANGES
        ]
        # A new version would reach every repository that has the skill.
        bump = "" if all(changed) else "bump meta.version of the changed skills, then "
        kept = " Repo notes alone are no reason to bump meta.version." if any(changed) else ""
        print(
            f"next: {bump}commit in the repository above (for a submodule, commit there first "
            f"and then update the pointer).{kept}",
            file=sys.stderr,
        )
    _print_feedback_notes([plan.entry for plan in plans], config)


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
