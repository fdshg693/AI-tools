"""`skills installed` and `skills remove`, and the remove plan shared with `skills sync`."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ..install.installer import execute_remove
from ..install.manifest_verify import (
    install_path_of,
    installation_missing,
    link_store_root,
    verify_managed_entry,
)
from ..install.note_guard import PASS_FORCE, refuse_unsaved_notes
from ..install.scope import (
    InstallScope,
    ensure_not_store_state,
)
from ..install.store import Store
from ..models import (
    ConfigError,
    InstallError,
)
from ..projects.fleet import (
    ledger_scopes,
    refuse_global_overrides,
)
from .arguments import (
    _manifest_source_label,
)
from .lock_cmd import check_lock
from .needs_notice import warn_still_needed
from .recording import SkillChange, record_skill_changes
from .skills_adopt import _print_unmanaged, _UnmanagedScanner
from .skills_common import (
    NO_VERSION,
    _forget_referrers,
    _managed_entries,
    _print_unmanaged_notice,
    _select_managed_entries,
)

_UNMANAGED_ONLY = (
    ("offline", "--offline"),
    ("all_projects", "--all-projects"),
    ("config", "--config"),
    ("source", "--source"),
    ("repo", "--repo"),
    ("github_owner", "--github-owner"),
    ("github_repository", "--github-repo"),
    ("github_ref", "--github-ref"),
)


def check_installed_options(args: argparse.Namespace) -> None:
    """Without --unmanaged, `skills installed` reads only the manifest; refuse its options."""

    if getattr(args, "unmanaged", False):
        if args.check_lock:
            raise ConfigError("--unmanaged and --check-lock cannot be used together")
        return
    used = [
        flag for name, flag in _UNMANAGED_ONLY if getattr(args, name, None) not in (None, False)
    ]
    if used:
        raise ConfigError(f"{', '.join(used)} can only be used with --unmanaged")


def command_unmanaged_all_projects(args: argparse.Namespace, cwd: Path) -> int:
    """`skills installed --unmanaged --all-projects`: every ledger scope, one table."""

    refuse_global_overrides(args)
    scanner = _UnmanagedScanner(args, cwd)
    reports = [scanner.fleet_item(item) for item in ledger_scopes()]
    if not reports and not args.json:
        print("(no recorded projects; run `skill-tools projects scan <dir>` to add them)")
        return 0
    return _print_unmanaged(args, reports, fleet=True)


def _command_installed(
    args: argparse.Namespace, cwd: Path, scope: InstallScope, *, sources=None
) -> int:
    check_installed_options(args)
    if args.unmanaged:
        scanner = _UnmanagedScanner(args, cwd)
        label = "~ (global)" if scope.is_global else str(scope.root)
        report = scanner.scope(scope, label)
        return _print_unmanaged(args, [report], fleet=False)
    if args.check_lock:
        return check_lock(scope)
    entries = _managed_entries(scope)
    if args.json:
        print(json.dumps(entries, ensure_ascii=False, indent=2))
    elif not entries:
        print("(no managed skills)")
    else:
        print("canonical_id\ttarget\tinstall_path\tsource\tmode\tversion")
        for entry in entries:
            source = entry["source"]
            source_label = _manifest_source_label(source, scope.root)
            print(
                f"{entry['canonicalId']}\t{entry['target'] or '(default)'}\t"
                f"{entry['installPath']}\t{source_label}\t{entry['mode']}\t"
                f"{entry.get('version') or NO_VERSION}"
            )
    return 0


def _command_remove(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    ensure_not_store_state(scope)
    if args.keep_files and not args.skills:
        raise ConfigError(
            "--keep-files needs the skills to stop managing (without names it would apply "
            "to every managed skill)"
        )
    if args.keep_files and args.force:
        raise ConfigError("--keep-files cannot be used with --force (nothing is deleted)")
    entries = _managed_entries(scope)
    selected = _select_managed_entries(entries, args.skills)
    if not selected:
        print("(no managed skills)")
        return 0
    if args.keep_files:
        links = [entry["canonicalId"] for entry in selected if entry["mode"] == "link"]
        if links:
            raise ConfigError(
                f"--keep-files cannot be used with link-mode skills ({', '.join(links)}): "
                "the link would point into the shared store without being managed; "
                "reinstall them with `skills install --mode copy --overwrite` first"
            )
    plan = _plan_remove(scope, selected, args.force, args.dry_run, keep_files=args.keep_files)
    warn_still_needed(args, cwd, scope, skills=selected, keep_files=args.keep_files)
    if not args.dry_run:
        _apply_remove(scope, selected, plan, args.force)
    return 0


@dataclass
class _RemovePlan:
    """What a removal would do; built (and printed) before anything is written."""

    # Store root -> install paths whose referrer records the store should forget.
    stores: dict[Path, list[str]] = field(default_factory=dict)
    # Install paths with nothing there: only their manifest entries go.
    missing: list[str] = field(default_factory=list)
    keep_files: bool = False


def _plan_remove(
    scope: InstallScope,
    selected: Sequence[dict],
    force: bool,
    dry_run: bool,
    *,
    keep_files: bool = False,
) -> _RemovePlan:
    """Check drift and print the removals; nothing is written.

    An entry whose install path is gone altogether is forgotten (dropped from
    the manifest only) with a warning instead of stopping: there is nothing to
    delete. A link entry's store referrer record is then left for `store gc`,
    which drops it once no link exists. Every other drift still stops.
    """

    plan = _RemovePlan(keep_files=keep_files)
    forget = "would forget" if dry_run else "forget"
    for entry in selected:
        if keep_files:
            path = install_path_of(scope.root, entry)
            print(f"{forget}\t{entry['canonicalId']}\t{scope.display(path)} (files kept)")
            continue
        if installation_missing(scope.root, entry):
            path = install_path_of(scope.root, entry)
            plan.missing.append(entry["installPath"])
            print(f"{forget}\t{entry['canonicalId']}\t{scope.display(path)} (directory missing)")
            print(
                f"warning: managed skill {entry['canonicalId']} is missing at "
                f"{scope.display(path)}; dropping it from the manifest only",
                file=sys.stderr,
            )
            continue
        path = verify_managed_entry(scope.root, entry, force=force)
        if entry["mode"] != "link" and not force:
            refuse_unsaved_notes(
                path,
                entry["files"],
                {},
                discard=PASS_FORCE,
                skill=None if scope.is_global else entry["canonicalId"],
            )
        action = "would remove" if dry_run else "remove"
        if entry["mode"] == "link":
            suffix = " (link only; the shared store entry is kept)"
            store_root = link_store_root(path, entry)
            if store_root is not None:
                plan.stores.setdefault(store_root, []).append(entry["installPath"])
        else:
            suffix = " (force: modified managed files will be deleted)" if force else ""
        print(f"{action}\t{entry['canonicalId']}\t{scope.display(path)}{suffix}")
        if entry["mode"] != "link":
            _print_unmanaged_notice(path, entry, "deleted", force=force)
    return plan


def _apply_remove(
    scope: InstallScope, selected: Sequence[dict], plan: _RemovePlan, force: bool
) -> None:
    execute_remove(
        scope.root,
        tuple(selected),
        force=force,
        missing=plan.missing,
        keep_files=plan.keep_files,
        state_dir=scope.state_dir,
    )
    for store_root, paths in plan.stores.items():
        _forget_referrers(Store(store_root), scope.root, paths)
    _record_removals(scope, selected)


def _record_removals(scope: InstallScope, selected: Sequence[dict]) -> None:
    """A ``remove`` event only for skills the scope's manifest no longer has at all.

    Dropping one of several targets is no removal (an extra target is recorded
    as ``reinstall``, not ``install``), so nothing is recorded for it. A manifest
    that cannot be read back only warns: the removal itself succeeded.
    """

    try:
        remaining = {entry["canonicalId"] for entry in _managed_entries(scope)}
    except (InstallError, OSError) as exc:
        print(
            f"warning: removal was not recorded (could not read the manifest back: {exc})",
            file=sys.stderr,
        )
        return
    record_skill_changes(
        scope,
        (
            SkillChange(
                "remove",
                entry["canonicalId"],
                entry["mode"],
                entry["source"],
                entry.get("version"),
            )
            for entry in selected
            if entry["canonicalId"] not in remaining
        ),
    )
