"""`skills upstream`: write skill files edited at the install location back to the local source."""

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
from ..install.manifest_verify import installation_missing, resolve_install_path
from ..install.policy import BundlePolicy, load_bundle_policy
from ..install.scope import InstallScope
from ..install.state import _project_install_lock, load_project_manifest, manifest_path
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
    root, state_dir = scope.root, scope.state_dir
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
        manifest = load_project_manifest(root, state_dir=state_dir)
        entries = _targets(args, scope, manifest["entries"], source)
        if not entries:
            print("(no managed copy-mode skills to upstream)")
            return 0
        restored = _include_restored(source, policy)
        plans = []
        for entry in entries:
            record = records.get(entry["canonicalId"])
            if record is None:
                raise CatalogError(
                    f"{entry['canonicalId']} is no longer in the catalog (moved or renamed?); "
                    "not writing to its old place"
                )
            source_dir = source.root / Path(*record.directory.parts)
            plans.append(
                plan_entry(
                    entry,
                    resolve_install_path(root, entry),
                    entry["files"],
                    source.root,
                    source_dir,
                    policy,
                    options,
                    restored_by_include=lambda relative, d=record.directory: restored(d, relative),
                )
            )
        _print_plans(plans, scope, dry_run=args.dry_run)
        conflicts = [(plan, item) for plan in plans for item in plan.conflicts]
        if conflicts:
            for plan, item in conflicts:
                print(
                    f"conflict: {plan.entry['canonicalId']}: {item.relative}: {item.detail}",
                    file=sys.stderr,
                )
            print(
                "nothing was written; reconcile the source first, or pass --force to keep "
                "the installed version",
                file=sys.stderr,
            )
            raise InstallError(f"{len(conflicts)} conflicting file(s)")
        print(f"source: {_source_description(source)}", file=sys.stderr)
        changing = [plan for plan in plans if plan.changes]
        if args.dry_run or not changing:
            return 0
        written = apply_upstream(changing, lambda files: _record(root, state_dir, manifest, files))
    _print_follow_up(written, [plan.entry for plan in changing], config)
    return 0


def _targets(
    args: argparse.Namespace, scope: InstallScope, entries: Sequence[dict], source
) -> list[dict]:
    """The copy entries to upstream; with --all, others are skipped with a note."""

    named = not args.all
    selected = _select_managed_entries(entries, args.skills if named else ())
    targets: list[dict] = []
    for entry in selected:
        name = entry["canonicalId"]
        problem: Exception | None = None
        if entry["mode"] != "copy":
            problem = InstallError(f"{name} is a link-mode entry; skills upstream handles copies")
        elif not _entry_matches_source(entry, source, scope.root):
            problem = SourceError(
                f"{name} was installed from another source than the configured one; "
                "not writing to a different clone"
            )
        elif installation_missing(scope.root, entry):
            problem = InstallError(
                f"{name}: the installed directory is gone; nothing to write back "
                "(this never deletes the skill from the source)"
            )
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
            print(f"unchanged\t{name}\t{scope.display(plan.install_dir)}")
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
