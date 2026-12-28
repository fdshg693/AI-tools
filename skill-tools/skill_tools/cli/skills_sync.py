"""`skills sync`: converge the managed skills on `install_skills`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from ..install.lockfile import check_sync_against_lock, load_lockfile, lockfile_path
from ..install.manifest_verify import (
    install_path_of,
    installation_missing,
)
from ..install.plan import InstallPlan, resolve_install_target
from ..install.scope import (
    InstallScope,
    ensure_outside_store,
    ensure_project_root_allowed,
)
from ..install.state import _project_install_lock, load_project_manifest
from ..install.store_links import link_entry_files
from ..install.transaction import recover_transaction
from ..models import (
    ConfigError,
    EmptyInstallListError,
    InstallError,
)
from ..needs.check import InstalledSkill
from ..needs.closure import WantedSkills, wanted_with_needs
from ..projects.fleet import (
    SourceCache,
)
from ..repo_notes import project_records
from .bundle_notice import bundles_to_keep
from .arguments import (
    _entry_matches_source,
    _load_runtime_config,
    _source_description,
    resolve_sync_update,
)
from .doctor_cmd import warn_missing_setup
from .lock_cmd import ensure_project_scope
from .needs_notice import find_missing, source_hook_support, warn_missing
from .skills_common import (
    _managed_entries,
    _missing_hint,
    _source_and_catalog,
    warn_unknown_note_repositories,
)
from .skills_install import _apply_install, _plan_install, _resolve_install_mode, _select_bundles
from .skills_manage import _apply_remove, _plan_remove
from .skills_update import _apply_update, _entries_matching_source, _plan_update, _UpdatePlan


def _command_sync(
    args: argparse.Namespace,
    cwd: Path,
    scope: InstallScope,
    *,
    sources: SourceCache | None = None,
) -> int:
    """Converge the managed skills on ``install_skills`` and the skills those need.

    Managed skills that an installed template comes with are kept too.

    Managed skills are kept as is unless the update stage is on (``--update`` or
    ``sync.update``), which refreshes them like ``skills update``. Every check
    (drift of the skills to remove and update, conflicts of the skills to install)
    runs before anything changes; the stages then run as remove, update, install.
    """

    ensure_project_root_allowed(scope, "skills sync")
    if args.locked:
        ensure_project_scope(scope, "skills sync --locked")
        if args.update:
            raise ConfigError(
                "--update cannot be used with --locked: the lockfile pins the installed contents"
            )
    config = _load_runtime_config(args, cwd, scope=scope)
    if not config.install_skills:
        where = config.config_path or "skill-tools.yaml"
        raise EmptyInstallListError(
            f"install_skills is empty in {where}; list the skills to install "
            "(canonical ID, unique name, or self)"
        )
    # Only now: a scope skipped for an empty install_skills is left untouched.
    with _project_install_lock(scope.root, state_dir=scope.state_dir):
        recover_transaction(scope.root, state_dir=scope.state_dir)
    mode = _resolve_install_mode(None, config.install_mode, scope)
    ensure_outside_store(scope, config.store.path)
    update = resolve_sync_update(args, config)
    source, records = _source_and_catalog(config, sources)
    warn_unknown_note_repositories(records, config, scope)
    copy_records = project_records(records, config, scope)
    if mode == "copy":
        records = copy_records
    listed = _select_bundles(source, config, config.install_skills, records)
    locked = load_lockfile(lockfile_path(scope.root)) if args.locked else None
    managed = _managed_entries(scope)
    managed_ids = {entry["canonicalId"] for entry in managed}
    locked_ids = {item["canonicalId"] for item in locked["skills"]} if locked is not None else set()

    def resolve(bundled: Sequence[InstalledSkill] = ()) -> WantedSkills:
        return wanted_with_needs(
            scope,
            config,
            records,
            listed,
            managed,
            updated=[
                entry["canonicalId"]
                for entry in managed
                if update and _entry_matches_source(entry, source, scope.root)
            ],
            locked=locked_ids,
            bundled=bundled,
        )

    result = resolve()
    if (managed_ids | locked_ids) - {bundle.canonical_id for bundle in result.bundles}:
        # Something would go (or the lockfile has more): it may belong to a template.
        templates = bundles_to_keep(scope, config, source, sources)
        if templates:
            result = resolve([root.skill for root in templates])
    wanted = result.bundles
    wanted_ids = {bundle.canonical_id for bundle in wanted}
    removals = [entry for entry in managed if entry["canonicalId"] not in wanted_ids]
    missing = [bundle for bundle in wanted if bundle.canonical_id not in managed_ids]
    kept = [entry for entry in managed if entry["canonicalId"] in wanted_ids]
    _print_needed(result, managed_ids)
    if locked is not None:
        _check_locked(scope, config, source, locked, result, kept, missing)
    # Every check (drift and conflicts of all stages) runs before anything changes.
    removal = _plan_remove(scope, removals, args.force, args.dry_run)
    updates = _UpdatePlan()
    if update:
        matching = _entries_matching_source(kept, source, scope.root, explicit=False)
        shown = None if sources is None else sources.shown_releases
        updates = _plan_update(
            scope, config, source, copy_records, matching, args.force, args.dry_run, shown
        )
    plan: tuple[InstallPlan, ...] = ()
    if missing:
        plan = _plan_install(scope, config, source, missing, mode, args.overwrite, args.dry_run)
    if not update:
        _warn_missing_kept(scope, kept)
    if not removals and not missing and not updates.changes:
        print("(no changes)")
    if not args.dry_run:
        if removals:
            _apply_remove(scope, removals, removal, args.force)
        if update:
            _apply_update(scope, config, source, updates, args.force)
        if plan:
            _apply_install(scope, config, source, plan, mode)
    # The needed skills are taken care of above; a sync leaves the hooks to `hooks install`.
    hooks = load_project_manifest(scope.root, state_dir=scope.state_dir)["hooks"]
    supports = source_hook_support(config, source, sources)
    warn_missing(scope, find_missing(scope, config, result.skills, hooks, supports))
    print(f"source: {_source_description(source)}", file=sys.stderr)
    if not args.dry_run:
        warn_missing_setup(source, scope=scope, skills=missing)
    return 0


def _warn_missing_kept(scope: InstallScope, kept: Sequence[dict]) -> None:
    """`skills sync` without the update stage leaves listed skills alone; say which are gone."""

    for entry in kept:
        try:
            gone = installation_missing(scope.root, entry)
        except InstallError:
            continue
        if gone:
            print(
                f"warning: managed skill {entry['canonicalId']} is missing at "
                f"{scope.display(install_path_of(scope.root, entry))}; {_missing_hint(entry)}",
                file=sys.stderr,
            )


def _print_needed(result: WantedSkills, managed_ids: set[str]) -> None:
    """Why a skill that install_skills does not list is installed or not removed."""

    for canonical_id, names in result.needed_by.items():
        verb = "keeping" if canonical_id in managed_ids else "adding"
        print(f"note: {verb} {canonical_id} (needed by {', '.join(names)})", file=sys.stderr)


def _check_locked(
    scope: InstallScope, config, source, locked, result: WantedSkills, kept, missing
) -> None:
    """`skills sync --locked`: stop before any change unless skill-tools.lock agrees."""

    # Only the destinations; `_plan_install` validates and prints the plan later.
    planned: dict[str, list[str]] = {}
    for bundle in missing:
        target = resolve_install_target(scope.root, bundle, config)
        planned.setdefault(bundle.canonical_id, []).append(
            target.relative_to(scope.root.resolve()).as_posix()
        )
    differences = check_sync_against_lock(
        locked,
        source,
        result.bundles,
        kept,
        planned,
        lambda entry: link_entry_files(scope.root, entry),
    )
    for line in differences.notes:
        print(f"{line}\t(not checked)", file=sys.stderr)
    if differences.problems:
        for line in differences.problems:
            print(line)
        locked_ids = {item["canonicalId"] for item in locked["skills"]}
        unlocked = [key for key in result.needed_by if key not in locked_ids]
        hint = (
            f"; {', '.join(unlocked)} is needed by a listed skill but not locked: run "
            "`skill-tools skills sync` without --locked, then `skill-tools lock`"
            if unlocked
            else ""
        )
        raise InstallError(
            f"{lockfile_path(scope.root)} does not match; nothing was changed "
            f"(`skill-tools lock` rewrites it from what is installed){hint}"
        )
