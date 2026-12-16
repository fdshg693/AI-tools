"""Skill list-skills, install-skills, installed-skills, update-skills, remove-skills, sync-skills commands."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ..catalog import discover_catalog, select_records
from ..config import INSTALL_MODES, create_source
from ..install.installer import execute_install, execute_remove, record_entry_versions
from ..install.plan import build_plan, InstallPlan, resolve_install_target
from ..install.state import load_project_manifest, _project_install_lock
from ..install.transaction import recover_transaction
from ..install.manifest_entries import bundle_file_hashes
from ..install.manifest_verify import (
    install_path_of,
    installation_missing,
    link_store_root,
    unmanaged_paths,
    verify_entry,
    verify_link_entry,
    verify_managed_entry,
)
from ..install.lockfile import check_sync_against_lock, load_lockfile, lockfile_path
from ..install.policy import load_bundle_policy
from ..install.unmanaged import (
    DEFAULT_TARGET,
    IDENTICAL,
    STORE_LINK,
    UNKNOWN,
    AdoptPlan,
    FoundDirectory,
    UnmanagedSkill,
    adopt_targets,
    choose_target,
    classify,
    execute_adopt,
    find_unmanaged,
    has_unmanaged_skill,
)
from ..install.store import Store
from ..install.store_keys import Referrer, entry_relative_path
from ..install.store_links import install_links, link_entry_files
from ..models import (
    ConfigError,
    EmptyInstallListError,
    InstallError,
    SkillBundle,
    SkillToolsError,
)
from ..source import display_skill_path
from ..install.scope import (
    InstallScope,
    ensure_not_store_state,
    ensure_outside_store,
    ensure_project_root_allowed,
)
from ..projects.fleet import (
    SCOPE_OK,
    FleetScope,
    SourceCache,
    exit_code_for,
    ledger_scopes,
    refuse_global_overrides,
)
from ..projects.report import count_current
from .lock_cmd import check_lock, ensure_project_scope
from .recording import SkillChange, record_skill_changes
from .arguments import (
    _manifest_source_label,
    _add_runtime_arguments,
    _add_scope_arguments,
    _add_update_argument,
    _entry_matches_source,
    _load_runtime_config,
    _source_description,
    resolve_sync_update,
)

SELF_SELECTOR = "self"
NO_VERSION = "(none)"


def _version_column(version: str | None) -> str:
    """A trailing TSV column with the skill's version; nothing when it has none."""

    return f"\t{version}" if version is not None else ""


def _version_change(old: str | None, new: str | None) -> str:
    """The version column of a changed skill: ``old -> new``, or "not bumped"."""

    if old is None and new is None:
        return ""
    if old == new:
        return f"\t{new} (content changed, version not bumped)"
    return f"\t{old or NO_VERSION} -> {new or NO_VERSION}"


def _add_list_command(commands) -> None:
    parser = commands.add_parser(
        "list-skills", help="list deployable skills as source path, name, and file count"
    )
    _add_runtime_arguments(parser)
    parser.add_argument(
        "--with-counts",
        action="store_true",
        help="add a column with the number of ledger scopes that manage each skill now "
        "(see `skill-tools report`)",
    )


def _add_install_command(commands) -> None:
    parser = commands.add_parser(
        "install-skills", help="install skills selected by source path, unique name, or `self`"
    )
    _add_runtime_arguments(parser)
    _add_scope_arguments(parser, global_option=True)
    parser.add_argument(
        "skills",
        nargs="+",
        help=(
            "absolute path, GitHub blob URL, canonical ID, unique name, "
            "or `self` (the configured skill-tools companion skill)"
        ),
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="show destinations without copying files"
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="replace an existing destination skill directory",
    )
    parser.add_argument(
        "--target",
        help="install to configured target name(s), comma-separated",
    )
    parser.add_argument(
        "--mode",
        choices=INSTALL_MODES,
        default=None,
        help=(
            "copy the skill into the project, or link it to one shared copy in the skill "
            "store (default: install_mode from the config, else copy)"
        ),
    )


def _add_managed_commands(commands) -> None:
    installed = commands.add_parser(
        "installed-skills", help="list skills recorded in this project's managed manifest"
    )
    _add_runtime_arguments(installed, index_path=False)
    _add_scope_arguments(installed, global_option=True, all_projects=True)
    installed.add_argument("--json", action="store_true", help="write managed entries as JSON")
    installed.add_argument(
        "--check-lock",
        action="store_true",
        help="compare the manifest with skill-tools.lock; list differences and exit 4 if any",
    )
    installed.add_argument(
        "--unmanaged",
        action="store_true",
        help="list skill directories in the destinations that the manifest does not record, "
        "and whether each is identical to, a modified copy of, or absent from the catalog "
        "(reads the config and the source, so --config / --source ... apply)",
    )
    installed.add_argument(
        "--offline",
        action="store_true",
        help="with --unmanaged: do not read the source; show only names and places",
    )

    update = commands.add_parser("update-skills", help="update skills managed in this project")
    _add_runtime_arguments(update)
    _add_scope_arguments(update, global_option=True, all_projects=True)
    update.add_argument("skills", nargs="*", help="canonical skill IDs or unique bundle names")
    update.add_argument(
        "--dry-run", action="store_true", help="show update targets without copying"
    )
    update.add_argument("--force", action="store_true", help="replace drifted managed directories")

    sync = commands.add_parser(
        "sync-skills",
        help="make the managed skills match install_skills in the config: install the listed "
        "skills that are missing and remove managed skills that are no longer listed",
    )
    _add_runtime_arguments(sync)
    _add_scope_arguments(sync, global_option=True, all_projects=True)
    sync.add_argument("--dry-run", action="store_true", help="show changes without applying")
    sync.add_argument(
        "--overwrite",
        action="store_true",
        help="replace unmanaged directories that already exist at a new skill's destination",
    )
    sync.add_argument(
        "--force",
        action="store_true",
        help="delete drifted managed directories of unlisted skills (with --update, also "
        "replace drifted directories of the skills being updated)",
    )
    _add_update_argument(sync, "skills")
    sync.add_argument(
        "--locked",
        action="store_true",
        help="stop without changes (exit 4) unless skill-tools.lock matches install_skills, "
        "the source's bundles, and the skills already installed",
    )

    remove = commands.add_parser(
        "remove-skills", help="remove skills recorded in this project's manifest"
    )
    _add_scope_arguments(remove, global_option=True)
    remove.add_argument("skills", nargs="*", help="canonical skill IDs or bundle names")
    remove.add_argument("--dry-run", action="store_true", help="show directories without removing")
    remove.add_argument(
        "--force",
        action="store_true",
        help="delete drifted managed directories, including unrecorded files",
    )
    remove.add_argument(
        "--keep-files",
        action="store_true",
        help="stop managing the named copy-mode skills but leave their files in place "
        "(e.g. before modifying or renaming one); skills must be named",
    )

    adopt = commands.add_parser(
        "adopt",
        help="record unmanaged skill directories that are identical to a catalog skill in the "
        "manifest, without moving files (see `installed-skills --unmanaged`)",
    )
    _add_runtime_arguments(adopt, index_path=False)
    _add_scope_arguments(adopt, global_option=True)
    adopt.add_argument(
        "skills",
        nargs="*",
        help="directory path (root-relative, or a path from the current directory) or "
        "skill name of an unmanaged skill",
    )
    adopt.add_argument(
        "--all", action="store_true", help="adopt every identical unmanaged skill in the scope"
    )
    adopt.add_argument(
        "--target",
        help=f"target to record when several place the skill in the same directory "
        f"(`{DEFAULT_TARGET}` = no target)",
    )
    adopt.add_argument("--dry-run", action="store_true", help="show what would be adopted")


def _command_list(args: argparse.Namespace, cwd: Path) -> int:
    config = _load_runtime_config(args, cwd)
    source = create_source(config)
    records = discover_catalog(source)
    counts = count_current("skill") if args.with_counts else None
    for record in records:
        path = display_skill_path(record.canonical_id, source.descriptor)
        column = "" if counts is None else f"\t{counts.total(record.canonical_id)}"
        print(f"{path}\t{record.bundle.name}\t{len(record.files)}{column}")
    print(f"source: {_source_description(source)}", file=sys.stderr)
    message = None if counts is None else counts.skipped_message()
    if message:
        print(message, file=sys.stderr)
    return 0


def _command_install(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    ensure_project_root_allowed(scope, "install-skills")
    root, state_dir = scope.root, scope.state_dir
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
    config = _load_runtime_config(args, cwd, scope=scope)
    mode = _resolve_install_mode(args.mode, config.install_mode, scope)
    ensure_outside_store(scope, config.store.path)
    source = create_source(config)
    selected = _select_bundles(source, config, args.skills)
    targets = tuple(args.target.split(",")) if args.target is not None else None
    plan = _plan_install(
        scope, config, source, selected, mode, args.overwrite, args.dry_run, targets=targets
    )
    if not args.dry_run:
        _apply_install(scope, config, source, plan, mode, args.overwrite)
    return 0


def _select_bundles(source, config, tokens: Sequence[str], records=None) -> tuple[SkillBundle, ...]:
    """Resolve selectors (``self`` expands to ``self_skill``) to catalog bundles."""

    selectors = [config.self_skill if token == SELF_SELECTOR else token for token in tokens]
    if records is None:
        records = discover_catalog(source)
    return tuple(
        record.bundle
        for record in select_records(
            records, selectors, source_descriptor=source.descriptor, source=source
        )
    )


def _source_and_catalog(config, sources: SourceCache | None):
    """The configured source and its skill catalog; ``sources`` shares them across scopes."""

    if sources is None:
        source = create_source(config)
        return source, discover_catalog(source)
    return sources.source(config), sources.catalog(config, "skills", discover_catalog)


def _plan_install(
    scope: InstallScope,
    config,
    source,
    selected: Sequence[SkillBundle],
    mode: str,
    overwrite: bool,
    dry_run: bool,
    *,
    targets: tuple[str, ...] | None = None,
) -> tuple[InstallPlan, ...]:
    """Validate and print the install plan; nothing is written."""

    root = scope.root
    plan = build_plan(
        root,
        tuple(selected),
        config,
        overwrite,
        targets=targets,
        state_dir=scope.state_dir,
        global_scope=scope.is_global,
    )
    store = Store.from_config(config)
    for item in plan:
        action = "would install" if dry_run else "install"
        path = display_skill_path(item.bundle.canonical_id, source.descriptor)
        # Copies keep the historical columns; a link adds the store copy it points at.
        suffix = ""
        if mode == "link":
            store_path = entry_relative_path(source.descriptor, item.bundle)
            suffix = f"\t(link -> {store.root.joinpath(*store_path.split('/'))})"
        version = _version_column(item.bundle.version)
        if dry_run:
            # The key that decided the destination (`config explain` shows the layer too).
            resolution = config.resolve_destination(
                item.bundle.canonical_id, item.target_name, global_scope=scope.is_global
            )
            suffix += f"	(from {resolution.key_label})"
        if item.target_name is None:
            shown = scope.display(item.target) if scope.is_global else item.target
            print(f"{action}\t{path}\t{shown}{version}{suffix}")
        else:
            relative_target = scope.display(item.target)
            print(
                f"{action}\t{path}\t{item.bundle.canonical_id}"
                f"\t{item.target_name}\t{relative_target}{version}{suffix}"
            )
    if not scope.is_global:
        _warn_about_global_duplicates(config, plan)
    if mode == "link":
        for item in plan:
            store.ensure_outside(item.target.parent, "skill destination")
    return plan


def _apply_install(
    scope: InstallScope,
    config,
    source,
    plan: tuple[InstallPlan, ...],
    mode: str,
    overwrite: bool,
) -> None:
    root, state_dir = scope.root, scope.state_dir
    store = Store.from_config(config)
    managed = _managed_entries(scope)
    previous = {entry["installPath"].casefold(): entry for entry in managed}
    if mode == "link":
        install_links(store, source, plan, root, overwrite=overwrite, state_dir=state_dir)
    else:
        execute_install(source, plan, root, overwrite=overwrite, state_dir=state_dir)
    # A skill this scope already manages (another target, --overwrite, copy <-> link)
    # is a reinstall, so the install count is not inflated by placing it again.
    managed_ids = {entry["canonicalId"] for entry in managed}
    record_skill_changes(
        scope,
        (
            SkillChange(
                "reinstall" if item.bundle.canonical_id in managed_ids else "install",
                item.bundle.canonical_id,
                mode,
                source.descriptor,
            )
            for item in plan
        ),
    )
    if mode == "link":
        return
    # Copies replaced links: their store entries lose these referrers.
    unlinked = [
        entry["installPath"]
        for item in plan
        if (entry := previous.get(item.target.relative_to(root).as_posix().casefold()))
        and entry["mode"] == "link"
    ]
    if unlinked:
        _forget_referrers(store, root, unlinked)


def _warn_about_global_duplicates(config, plan: Sequence[InstallPlan]) -> None:
    """Warn when a skill going into a project also exists user-wide.

    Copies recorded in the global manifest are reported first. Then each target's
    user-wide destination (``config.global_destination_for``) is checked for a
    same-named directory holding ``SKILL.md`` that skill-tools does not manage
    (placed by hand or by an older version). Plugin-provided skills are not checked.
    """

    names = {item.bundle.name for item in plan}
    if not names:
        return
    scope = InstallScope.global_()
    try:
        entries = load_project_manifest(scope.root, state_dir=scope.state_dir)["entries"]
    except (InstallError, OSError):
        entries = []
    managed: set[str] = set()
    for entry in entries:
        managed.add(entry["installPath"].casefold())
        if entry["bundleName"] in names:
            print(
                f"warning: {entry['bundleName']} is also installed user-wide "
                f"(~/{entry['installPath']}); agents may load both copies",
                file=sys.stderr,
            )
    reported: set[str] = set()
    for item in plan:
        relative = f"{config.global_destination_for(item.target_name)}/{item.bundle.name}"
        relative = Path(relative).as_posix()
        key = relative.casefold()
        if key in reported:
            continue
        if has_unmanaged_skill(scope.root, relative, managed):
            reported.add(key)
            print(
                f"warning: {item.bundle.name} also exists user-wide, not managed by "
                f"skill-tools (~/{relative}); agents may load both copies",
                file=sys.stderr,
            )


def _resolve_install_mode(requested: str | None, configured: str, scope: InstallScope) -> str:
    """`--mode` wins over `install_mode`; --global always copies.

    An explicit `--mode link --global` is refused. A configured `install_mode:
    link` falls back to copy there with a note, so a global config that prefers
    links still allows `install-skills --global`.
    """

    if scope.is_global and (requested or configured) == "link":
        if requested == "link":
            raise ConfigError(
                "--mode link cannot be used with --global (the user-wide location is a single "
                "place, so linking it to the store gains nothing)"
            )
        print("note: install_mode link does not apply to --global; copying", file=sys.stderr)
        return "copy"
    return requested or configured


def _forget_referrers(store: Store, root: Path, install_paths: Sequence[str]) -> None:
    """Best effort: a record left behind is dropped by `store gc` once no link exists."""

    try:
        store.remove_referrers(root, install_paths)
    except (InstallError, OSError) as exc:
        print(
            f"warning: could not update the skill store's referrer records: {exc}",
            file=sys.stderr,
        )


def _selector_matches(entries: Sequence[dict], selector: str) -> list[dict]:
    for key in ("canonicalId", "installPath", "bundleName"):
        matches = [entry for entry in entries if entry[key] == selector]
        if matches:
            return matches
    return []


def managed_skill_selectors(scope: InstallScope, selectors: Sequence[str]) -> list[str]:
    """The selectors that match a skill managed in ``scope`` (``--all-projects`` targeting)."""

    entries = _managed_entries(scope)
    return [selector for selector in selectors if _selector_matches(entries, selector)]


def _select_managed_entries(entries: Sequence[dict], selectors: Sequence[str]) -> tuple[dict, ...]:
    if not selectors:
        return tuple(entries)
    selected: list[dict] = []
    for selector in selectors:
        matches = _selector_matches(entries, selector)
        if not matches:
            raise InstallError(f"no managed installation matches {selector!r}")
        if len({entry["canonicalId"] for entry in matches}) > 1:
            raise InstallError(f"managed installation selector is ambiguous: {selector!r}")
        selected.extend(entry for entry in matches if entry not in selected)
    return tuple(selected)


def _managed_entries(scope: InstallScope) -> list[dict]:
    with _project_install_lock(scope.root, state_dir=scope.state_dir):
        recover_transaction(scope.root, state_dir=scope.state_dir)
        return load_project_manifest(scope.root, state_dir=scope.state_dir)["entries"]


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
    """Without --unmanaged, `installed-skills` reads only the manifest; refuse its options."""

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
    """`installed-skills --unmanaged --all-projects`: every ledger scope, one table."""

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
                "reinstall them with `install-skills --mode copy --overwrite` first"
            )
    plan = _plan_remove(scope, selected, args.force, args.dry_run, keep_files=args.keep_files)
    if not args.dry_run:
        _apply_remove(scope, selected, plan, args.force)
    return 0


_UNMANAGED_PREVIEW = 5


def _print_unmanaged_notice(target: Path, entry: dict, verb: str) -> None:
    """Announce files outside the manifest (e.g. .venv/) that go away with the directory."""

    extra = unmanaged_paths(target, entry)
    if not extra:
        return
    shown = ", ".join(extra[:_UNMANAGED_PREVIEW])
    more = (
        f", ... (+{len(extra) - _UNMANAGED_PREVIEW} more)"
        if len(extra) > _UNMANAGED_PREVIEW
        else ""
    )
    print(f"  note: unmanaged files will be {verb}: {shown}{more}")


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
            _print_unmanaged_notice(path, entry, "deleted")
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
            SkillChange("remove", entry["canonicalId"], entry["mode"], entry["source"])
            for entry in selected
            if entry["canonicalId"] not in remaining
        ),
    )


def _command_sync(
    args: argparse.Namespace,
    cwd: Path,
    scope: InstallScope,
    *,
    sources: SourceCache | None = None,
) -> int:
    """Converge the managed skills on ``install_skills``.

    Managed skills are kept as is unless the update stage is on (``--update`` or
    ``sync.update``), which refreshes them like ``update-skills``. Every check
    (drift of the skills to remove and update, conflicts of the skills to install)
    runs before anything changes; the stages then run as remove, update, install.
    """

    ensure_project_root_allowed(scope, "sync-skills")
    if args.locked:
        ensure_project_scope(scope, "sync-skills --locked")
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
    wanted = _select_bundles(source, config, config.install_skills, records)
    wanted_ids = {bundle.canonical_id for bundle in wanted}
    managed = _managed_entries(scope)
    managed_ids = {entry["canonicalId"] for entry in managed}
    removals = [entry for entry in managed if entry["canonicalId"] not in wanted_ids]
    missing = [bundle for bundle in wanted if bundle.canonical_id not in managed_ids]
    kept = [entry for entry in managed if entry["canonicalId"] in wanted_ids]
    if args.locked:
        _check_locked(scope, config, source, wanted, kept, missing)
    # Every check (drift and conflicts of all stages) runs before anything changes.
    removal = _plan_remove(scope, removals, args.force, args.dry_run)
    updates = _UpdatePlan()
    if update:
        matching = _entries_matching_source(kept, source, scope.root, explicit=False)
        updates = _plan_update(scope, config, source, records, matching, args.force, args.dry_run)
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
            _apply_install(scope, config, source, plan, mode, args.overwrite)
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return 0


def _missing_hint(entry: dict) -> str:
    """How to put a vanished installation back, or stop managing it."""

    name = entry["canonicalId"]
    if entry["mode"] == "link":
        restore = f"`skill-tools install-skills --overwrite {name}` re-creates the link"
    else:
        restore = f"`skill-tools update-skills --force {name}` reinstalls it"
    return f"{restore}; `skill-tools remove-skills {name}` stops managing it"


def _warn_missing_kept(scope: InstallScope, kept: Sequence[dict]) -> None:
    """`sync-skills` without the update stage leaves listed skills alone; say which are gone."""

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


def _check_locked(scope: InstallScope, config, source, wanted, kept, missing) -> None:
    """`sync-skills --locked`: stop before any change unless skill-tools.lock agrees."""

    locked = load_lockfile(lockfile_path(scope.root))
    # Only the destinations; `_plan_install` validates and prints the plan later.
    planned: dict[str, list[str]] = {}
    for bundle in missing:
        target = resolve_install_target(scope.root, bundle, config)
        planned.setdefault(bundle.canonical_id, []).append(
            target.relative_to(scope.root.resolve()).as_posix()
        )
    result = check_sync_against_lock(
        locked, source, wanted, kept, planned, lambda entry: link_entry_files(scope.root, entry)
    )
    for line in result.notes:
        print(f"{line}\t(not checked)", file=sys.stderr)
    if result.problems:
        for line in result.problems:
            print(line)
        raise InstallError(
            f"{lockfile_path(scope.root)} does not match; nothing was changed "
            "(`skill-tools lock` rewrites it from what is installed)"
        )


@dataclass
class _UpdatePlan:
    """What an update would change; built (and printed) before anything is written."""

    plans: list[InstallPlan] = field(default_factory=list)
    copied: list[dict] = field(default_factory=list)
    link_bundles: dict[str, SkillBundle] = field(default_factory=dict)
    link_referrers: list[Referrer] = field(default_factory=list)
    shown_links: list[tuple[dict, Path, str | None]] = field(default_factory=list)
    # Unchanged skills whose recorded version differs (recorded before versions
    # existed): only the manifests are rewritten, never the files.
    project_versions: dict[str, str | None] = field(default_factory=dict)
    store_versions: dict[str, str | None] = field(default_factory=dict)

    @property
    def changes(self) -> bool:
        return bool(self.plans or self.link_bundles)


def _entries_matching_source(
    selected: Sequence[dict], source, root: Path, *, explicit: bool
) -> tuple[dict, ...]:
    """Entries recorded from the configured source; the rest warn (or stop when named)."""

    matching = tuple(entry for entry in selected if _entry_matches_source(entry, source, root))
    for entry in selected:
        if entry not in matching:
            if explicit:
                raise InstallError(
                    f"configured source does not match managed entry {entry['canonicalId']}; "
                    "refusing an implicit source switch"
                )
            print(
                f"warning: source changed for {entry['canonicalId']}; not updating it",
                file=sys.stderr,
            )
    return matching


def _command_update(
    args: argparse.Namespace,
    cwd: Path,
    scope: InstallScope,
    *,
    sources: SourceCache | None = None,
) -> int:
    ensure_project_root_allowed(scope, "update-skills")
    selected = _select_managed_entries(_managed_entries(scope), args.skills)
    if not selected:
        print("(no managed skills)")
        return 0
    config = _load_runtime_config(args, cwd, scope=scope)
    ensure_outside_store(scope, config.store.path)
    source = create_source(config) if sources is None else sources.source(config)
    matching = _entries_matching_source(selected, source, scope.root, explicit=bool(args.skills))
    if not matching:
        return 0
    catalog = (
        discover_catalog(source)
        if sources is None
        else sources.catalog(config, "skills", discover_catalog)
    )
    plan = _plan_update(scope, config, source, catalog, matching, args.force, args.dry_run)
    if not args.dry_run:
        _apply_update(scope, config, source, plan, args.force)
    return 0


def _plan_update(
    scope: InstallScope,
    config,
    source,
    catalog,
    matching: Sequence[dict],
    force: bool,
    dry_run: bool,
) -> _UpdatePlan:
    """Check drift and print the updates of ``matching``; nothing is written."""

    root = scope.root
    records = {record.canonical_id: record for record in catalog}
    plan = _UpdatePlan()
    store = Store.from_config(config)
    store_entries = (
        {item.store_path.casefold(): item for item in store.list_entries()}
        if any(entry["mode"] == "link" for entry in matching)
        else {}
    )
    action = "would update" if dry_run else "update"
    for entry in matching:
        record = records.get(entry["canonicalId"])
        if record is None:
            print(
                f"warning: {entry['canonicalId']} is no longer in the catalog; keeping installed files",
                file=sys.stderr,
            )
            continue
        gone = installation_missing(root, entry)
        if gone and (entry["mode"] == "link" or not force):
            what = "link" if entry["mode"] == "link" else "directory"
            raise InstallError(
                f"managed skill {what} is missing: {scope.display(install_path_of(root, entry))}; "
                f"{_missing_hint(entry)}"
            )
        if entry["mode"] == "link":
            link = verify_link_entry(root, entry, store_root=store.root, force=force)
            expected = entry_relative_path(source.descriptor, record.bundle)
            if expected.casefold() != entry["store"].casefold():
                raise InstallError(
                    f"managed link {entry['installPath']} points at store entry {entry['store']}, "
                    f"but the configured source maps it to {expected}; reinstall it with "
                    "`install-skills --overwrite`"
                )
            store_entry = store_entries.get(entry["store"].casefold())
            if store_entry is not None and _unchanged(
                source, record.bundle, store.root, store_entry.entry
            ):
                version = record.version
                print(
                    f"unchanged\t{entry['canonicalId']}\t{scope.display(link)}"
                    f"{_version_column(version)}"
                )
                if store_entry.entry.get("version") != version:
                    plan.store_versions[store_entry.store_path] = version
                if entry.get("version") != version:
                    plan.project_versions[entry["installPath"]] = version
                continue
            # One refresh per store entry, however many links select it.
            plan.link_bundles.setdefault(entry["store"].casefold(), record.bundle)
            plan.link_referrers.append(
                Referrer(root, entry["installPath"], entry["canonicalId"], entry["store"])
            )
            plan.shown_links.append((entry, link, record.version))
            continue
        target = install_path_of(root, entry) if gone else verify_entry(root, entry, force=force)
        if not gone and _unchanged(source, record.bundle, root, entry):
            print(
                f"unchanged\t{entry['canonicalId']}\t{scope.display(target)}"
                f"{_version_column(record.version)}"
            )
            if entry.get("version") != record.version:
                plan.project_versions[entry["installPath"]] = record.version
            continue
        plan.plans.append(
            InstallPlan(
                bundle=record.bundle,
                target=target,
                target_name=entry["target"],
                overwrite=True,
            )
        )
        plan.copied.append(entry)
        if gone:
            suffix = " (force: the missing directory will be reinstalled)"
        else:
            suffix = " (force: modified managed files will be replaced)" if force else ""
        print(
            f"{action}\t{entry['canonicalId']}\t{scope.display(target)}"
            f"{_version_change(entry.get('version'), record.version)}{suffix}"
        )
        if not gone:
            _print_unmanaged_notice(target, entry, "deleted with the old directory")
    for entry, link, version in plan.shown_links:
        store_entry = store_entries.get(entry["store"].casefold())
        shared = len(store_entry.referrers) if store_entry is not None else 0
        suffix = " (force: store entry contents may be replaced)" if force else ""
        print(
            f"{action}\t{entry['canonicalId']}\t{scope.display(link)}"
            f"{_version_change(entry.get('version'), version)}"
            f"\t(shared: store entry {entry['store']} has {shared} link(s)){suffix}"
        )
    return plan


def _apply_update(scope: InstallScope, config, source, plan: _UpdatePlan, force: bool) -> None:
    root = scope.root
    store = Store.from_config(config)
    if plan.plans:
        execute_install(
            source,
            tuple(plan.plans),
            root,
            overwrite=True,
            managed_entries=tuple(plan.copied),
            force_managed=force,
            state_dir=scope.state_dir,
        )
    if plan.link_bundles:
        # Refreshing the store entry updates every project that links to it; the
        # project links stay as they are. The referrers are re-recorded so a store
        # entry re-created under --force is not garbage collected.
        store.ensure(
            source,
            tuple(plan.link_bundles.values()),
            referrers=plan.link_referrers,
            refresh=True,
            force=force,
        )
        # The links now point at the refreshed contents: record their version too.
        plan.project_versions.update(
            {entry["installPath"]: version for entry, _, version in plan.shown_links}
        )
    if plan.store_versions:
        record_entry_versions(store.root, plan.store_versions, state_dir=store.state_dir)
    if plan.project_versions:
        record_entry_versions(root, plan.project_versions, state_dir=scope.state_dir)
    # A changed link entry is this project's update too; the store refresh itself
    # is not recorded as a store event (that would count the same change twice).
    record_skill_changes(
        scope,
        (
            SkillChange("update", entry["canonicalId"], entry["mode"], source.descriptor)
            for entry in [*plan.copied, *(entry for entry, _, _ in plan.shown_links)]
        ),
    )


def _unchanged(source, bundle: SkillBundle, root: Path, entry: dict) -> bool:
    """True when the source bundle equals the recorded copy and the copy has not drifted.

    ``bundle.files`` is the policy-filtered set, so it is compared with the
    manifest record rather than the raw source directory. A drifted copy (only
    reachable here under --force) is never unchanged: --force must restore it.
    """

    if bundle_file_hashes(source, bundle) != entry["files"]:
        return False
    try:
        verify_entry(root, entry)
    except InstallError:
        return False
    return True


# -- installed-skills --unmanaged ---------------------------------------------


@dataclass
class _UnmanagedReport:
    label: str
    kind: str
    root: Path | None
    status: str = SCOPE_OK
    detail: str = ""
    error_code: int = 0
    source: str | None = None
    skills: list[UnmanagedSkill] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "scope": self.kind,
            "root": None if self.root is None else str(self.root),
            "status": self.status,
            "detail": self.detail or None,
            "source": self.source,
            "skills": [item.to_json() for item in self.skills],
        }


class _UnmanagedScanner:
    """Finds and matches unmanaged skills; sources, policies and hashes are shared."""

    def __init__(self, args: argparse.Namespace, cwd: Path) -> None:
        self.args = args
        self.cwd = cwd
        self.sources = SourceCache()
        self.policies: dict[str, object] = {}
        self.hashes: dict[tuple[str, str], dict[str, str]] = {}

    def scope(self, scope: InstallScope, label: str) -> _UnmanagedReport:
        report = _UnmanagedReport(label, scope.kind, None if scope.is_global else scope.root)
        entries = _managed_entries(scope)
        config = _load_runtime_config(self.args, self.cwd, scope=scope)
        found = find_unmanaged(
            scope.root,
            config,
            entries,
            global_scope=scope.is_global,
            store_root=config.store.path,
        )
        records = policy = hashes = None
        needs_source = any(item.name is not None for item in found)
        if needs_source and not self.args.offline:
            source = self.sources.source(config)
            records = self.sources.catalog(config, "skills", discover_catalog)
            key = SourceCache.key(config)
            if key not in self.policies:
                self.policies[key] = load_bundle_policy(source)
            policy = self.policies[key]

            def hashes(record, key=key, source=source):
                cache_key = (key, record.canonical_id)
                if cache_key not in self.hashes:
                    self.hashes[cache_key] = bundle_file_hashes(source, record.bundle)
                return self.hashes[cache_key]

            report.source = _source_description(source)
        report.skills = [classify(item, records, policy, hashes) for item in found]
        return report

    def fleet_item(self, item: FleetScope) -> _UnmanagedReport:
        """One ledger scope; a failure becomes an ``error`` row instead of stopping the walk."""

        kind = "global" if item.entry.root is None else "project"
        if item.scope is None:
            return _UnmanagedReport(item.label, kind, item.entry.root, status=item.status)
        try:
            return self.scope(item.scope, item.label)
        except (SkillToolsError, OSError) as exc:
            report = _UnmanagedReport(item.label, kind, item.entry.root, status="error")
            report.detail = str(exc)
            report.error_code = exit_code_for(exc)
            return report


def _print_unmanaged(
    args: argparse.Namespace, reports: Sequence[_UnmanagedReport], *, fleet: bool
) -> int:
    if args.json:
        print(json.dumps({"scopes": [r.to_json() for r in reports]}, ensure_ascii=False, indent=2))
    else:
        rows: list[list[str]] = []
        for report in reports:
            prefix = [report.label] if fleet else []
            if report.status != SCOPE_OK:
                rows.append([*prefix, "-", "-", report.status, "-", report.detail])
                continue
            for item in report.skills:
                shown = (
                    f"~/{item.found.install_path}"
                    if report.kind == "global"
                    else item.found.install_path
                )
                rows.append(
                    [
                        *prefix,
                        shown,
                        item.found.name or "-",
                        item.status,
                        ",".join(item.candidates) or "-",
                        item.detail,
                    ]
                )
        if not rows:
            print("(no unmanaged skills)")
        else:
            header = ["install_path", "name", "status", "canonical_id", "detail"]
            print("\t".join((["scope"] if fleet else []) + header))
            for row in rows:
                print("\t".join(row))
        for source in dict.fromkeys(r.source for r in reports if r.source):
            print(f"source: {source}", file=sys.stderr)
        counts: dict[str, int] = {}
        for report in reports:
            for item in report.skills:
                counts[item.status] = counts.get(item.status, 0) + 1
        summary = ", ".join(f"{n} {state}" for state, n in sorted(counts.items()))
        print(f"summary: {summary or 'no unmanaged skills'}", file=sys.stderr)
    for report in reports:
        if report.status == "error":
            print(f"error: {report.label}: {report.detail}", file=sys.stderr)
    return max((report.error_code for report in reports), default=0)


# -- adopt --------------------------------------------------------------------


def _select_found(
    found: Sequence[FoundDirectory], tokens: Sequence[str], cwd: Path, scope: InstallScope
) -> list[FoundDirectory]:
    """Found directories named by a path (root-relative or from the CWD) or a skill name."""

    selected: list[FoundDirectory] = []
    for token in tokens:
        paths = {
            os.path.normcase(str(base / Path(token).expanduser())) for base in (scope.root, cwd)
        }
        paths = {os.path.normcase(str(Path(p).resolve())) for p in paths}
        matches = [item for item in found if os.path.normcase(str(item.path)) in paths]
        if not matches:
            matches = [item for item in found if token in (item.name, item.path.name)]
        if not matches:
            raise InstallError(
                f"no unmanaged skill matches {token!r} "
                "(see `installed-skills --unmanaged`; managed skills are not adopted again)"
            )
        selected.extend(item for item in matches if item not in selected)
    return selected


def _adopt_problem(item: UnmanagedSkill) -> tuple[int, str]:
    """Exit code and message for a directory `adopt` will not record."""

    where = item.found.install_path
    if item.status == UNKNOWN:
        reason = item.detail or "not in the catalog"
        return 2, f"{where}: not a catalog skill ({reason})"
    if item.status == STORE_LINK:
        return 4, (
            f"{where}: a link into the skill store, not a copy; record it with "
            f"`skill-tools install-skills --mode link --overwrite <skill>`"
        )
    ids = " / ".join(item.candidates) or "<skill>"
    detail = f" ({item.detail})" if item.detail else ""
    return 4, (
        f"{where}: a modified copy of {ids}{detail}; replace it with "
        f"`skill-tools install-skills --overwrite {item.candidates[0] if len(item.candidates) == 1 else '<canonical ID>'}`"
    )


def _command_adopt(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    if args.all == bool(args.skills):
        raise ConfigError("adopt needs skill paths/names or --all (not both)")
    ensure_project_root_allowed(scope, "adopt")
    root, state_dir = scope.root, scope.state_dir
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
    config = _load_runtime_config(args, cwd, scope=scope)
    ensure_outside_store(scope, config.store.path)
    entries = _managed_entries(scope)
    found = find_unmanaged(
        root, config, entries, global_scope=scope.is_global, store_root=config.store.path
    )
    selected = list(found) if args.all else _select_found(found, args.skills, cwd, scope)
    if not selected:
        print("(no unmanaged skills)")
        return 0
    source = create_source(config)
    records = discover_catalog(source)
    by_id = {record.canonical_id: record for record in records}
    policy = load_bundle_policy(source)
    hashes: dict[str, dict[str, str]] = {}

    def catalog_hashes(record):
        if record.canonical_id not in hashes:
            hashes[record.canonical_id] = bundle_file_hashes(source, record.bundle)
        return hashes[record.canonical_id]

    plans: list[AdoptPlan] = []
    problems: list[tuple[int, str]] = []
    for item in (classify(entry, records, policy, catalog_hashes) for entry in selected):
        if item.status != IDENTICAL:
            problems.append(_adopt_problem(item))
            continue
        record = by_id[item.canonical_id]
        candidates = adopt_targets(root, config, record, item.found, global_scope=scope.is_global)
        try:
            target_name = choose_target(item.found, candidates, args.target)
        except ConfigError as exc:
            problems.append((2, str(exc)))
            continue
        plans.append(AdoptPlan(item.found, record, target_name, catalog_hashes(record)))
    for plan in plans:
        action = "would adopt" if args.dry_run else "adopt"
        shown = scope.display(plan.found.path)
        target = f"\t{plan.target_name}" if plan.target_name is not None else ""
        print(
            f"{action}\t{plan.record.canonical_id}\t{shown}{target}"
            f"{_version_column(plan.record.bundle.version)}"
        )
    if problems:
        label = "skip" if args.all else "error"
        for _, message in problems:
            print(f"{label}: {message}", file=sys.stderr)
        if not args.all:
            print("nothing was adopted", file=sys.stderr)
            return max(code for code, _ in problems)
    if not plans:
        if args.all:
            print("(no identical unmanaged skills to adopt)")
        return 0
    print(f"source: {_source_description(source)}", file=sys.stderr)
    if args.dry_run:
        return 0
    execute_adopt(
        root,
        plans,
        source.descriptor,
        policy,
        state_dir=state_dir,
        relativize_source=not scope.is_global,
    )
    record_skill_changes(
        scope,
        (
            SkillChange("adopt", plan.record.canonical_id, "copy", source.descriptor)
            for plan in plans
        ),
    )
    return 0
