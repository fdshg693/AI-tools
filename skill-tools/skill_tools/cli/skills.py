"""Skill list-skills, install-skills, installed-skills, update-skills, remove-skills, sync-skills commands."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from ..catalog import discover_catalog, select_records
from ..config import INSTALL_MODES, create_source
from ..install.installer import (
    InstallPlan,
    _project_install_lock,
    build_plan,
    execute_install,
    execute_remove,
    load_project_manifest,
    record_entry_versions,
    recover_transaction,
)
from ..install.manifest import (
    bundle_file_hashes,
    link_store_root,
    unmanaged_paths,
    verify_entry,
    verify_link_entry,
    verify_managed_entry,
)
from ..install.lockfile import check_sync_against_lock, load_lockfile, lockfile_path
from ..install.store import (
    Referrer,
    Store,
    entry_relative_path,
    install_links,
    link_entry_files,
)
from ..models import ConfigError, InstallError, SkillBundle
from ..source import display_skill_path
from ..install.scope import (
    InstallScope,
    ensure_not_store_state,
    ensure_outside_store,
    ensure_project_root_allowed,
)
from .lock_cmd import check_lock, ensure_project_scope
from .recording import SkillChange, record_skill_changes
from .arguments import (
    _manifest_source_label,
    _add_runtime_arguments,
    _add_scope_arguments,
    _entry_matches_source,
    _load_runtime_config,
    _source_description,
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
    _add_scope_arguments(installed, global_option=True)
    installed.add_argument("--json", action="store_true", help="write managed entries as JSON")
    installed.add_argument(
        "--check-lock",
        action="store_true",
        help="compare the manifest with skill-tools.lock; list differences and exit 4 if any",
    )

    update = commands.add_parser("update-skills", help="update skills managed in this project")
    _add_runtime_arguments(update)
    _add_scope_arguments(update, global_option=True)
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
    _add_scope_arguments(sync, global_option=True)
    sync.add_argument("--dry-run", action="store_true", help="show changes without applying")
    sync.add_argument(
        "--overwrite",
        action="store_true",
        help="replace unmanaged directories that already exist at a new skill's destination",
    )
    sync.add_argument(
        "--force",
        action="store_true",
        help="delete drifted managed directories of unlisted skills",
    )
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


def _command_list(args: argparse.Namespace, cwd: Path) -> int:
    config = _load_runtime_config(args, cwd)
    source = create_source(config)
    records = discover_catalog(source)
    for record in records:
        path = display_skill_path(record.canonical_id, source.descriptor)
        print(f"{path}\t{record.bundle.name}\t{len(record.files)}")
    print(f"source: {_source_description(source)}", file=sys.stderr)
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


def _select_bundles(source, config, tokens: Sequence[str]) -> tuple[SkillBundle, ...]:
    """Resolve selectors (``self`` expands to ``self_skill``) to catalog bundles."""

    selectors = [config.self_skill if token == SELF_SELECTOR else token for token in tokens]
    return tuple(
        record.bundle
        for record in select_records(
            discover_catalog(source), selectors, source_descriptor=source.descriptor, source=source
        )
    )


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
        if key in managed or key in reported:
            continue
        try:
            found = (scope.root / relative / "SKILL.md").is_file()
        except OSError:
            found = False
        if found:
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


def _select_managed_entries(entries: Sequence[dict], selectors: Sequence[str]) -> tuple[dict, ...]:
    if not selectors:
        return tuple(entries)
    selected: list[dict] = []
    for selector in selectors:
        matches = [entry for entry in entries if entry["canonicalId"] == selector]
        if not matches:
            matches = [entry for entry in entries if entry["installPath"] == selector]
        if not matches:
            matches = [entry for entry in entries if entry["bundleName"] == selector]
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


def _command_installed(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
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
    entries = _managed_entries(scope)
    selected = _select_managed_entries(entries, args.skills)
    if not selected:
        print("(no managed skills)")
        return 0
    stores = _plan_remove(scope, selected, args.force, args.dry_run)
    if not args.dry_run:
        _apply_remove(scope, selected, stores, args.force)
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


def _plan_remove(
    scope: InstallScope, selected: Sequence[dict], force: bool, dry_run: bool
) -> dict[Path, list[str]]:
    """Check drift and print the removals; returns the store referrers to forget."""

    stores: dict[Path, list[str]] = {}
    for entry in selected:
        path = verify_managed_entry(scope.root, entry, force=force)
        action = "would remove" if dry_run else "remove"
        if entry["mode"] == "link":
            suffix = " (link only; the shared store entry is kept)"
            store_root = link_store_root(path, entry)
            if store_root is not None:
                stores.setdefault(store_root, []).append(entry["installPath"])
        else:
            suffix = " (force: modified managed files will be deleted)" if force else ""
        print(f"{action}\t{entry['canonicalId']}\t{scope.display(path)}{suffix}")
        if entry["mode"] != "link":
            _print_unmanaged_notice(path, entry, "deleted")
    return stores


def _apply_remove(
    scope: InstallScope, selected: Sequence[dict], stores: dict[Path, list[str]], force: bool
) -> None:
    execute_remove(scope.root, tuple(selected), force=force, state_dir=scope.state_dir)
    for store_root, paths in stores.items():
        _forget_referrers(Store(store_root), scope.root, paths)
    record_skill_changes(
        scope,
        (
            SkillChange("remove", entry["canonicalId"], entry["mode"], entry["source"])
            for entry in selected
        ),
    )


def _command_sync(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    """Converge the managed skills on ``install_skills``; managed skills are kept as is.

    Every check (drift of the skills to remove, conflicts of the skills to
    install) runs before anything changes. Removals then run before installs.
    """

    ensure_project_root_allowed(scope, "sync-skills")
    if args.locked:
        ensure_project_scope(scope, "sync-skills --locked")
    with _project_install_lock(scope.root, state_dir=scope.state_dir):
        recover_transaction(scope.root, state_dir=scope.state_dir)
    config = _load_runtime_config(args, cwd, scope=scope)
    if not config.install_skills:
        where = config.config_path or "skill-tools.yaml"
        raise ConfigError(
            f"install_skills is empty in {where}; list the skills to install "
            "(canonical ID, unique name, or self)"
        )
    mode = _resolve_install_mode(None, config.install_mode, scope)
    ensure_outside_store(scope, config.store.path)
    source = create_source(config)
    wanted = _select_bundles(source, config, config.install_skills)
    wanted_ids = {bundle.canonical_id for bundle in wanted}
    managed = _managed_entries(scope)
    managed_ids = {entry["canonicalId"] for entry in managed}
    removals = [entry for entry in managed if entry["canonicalId"] not in wanted_ids]
    missing = [bundle for bundle in wanted if bundle.canonical_id not in managed_ids]
    if args.locked:
        _check_locked(scope, source, wanted, [e for e in managed if e["canonicalId"] in wanted_ids])
    if not removals and not missing:
        print("(no changes)")
        print(f"source: {_source_description(source)}", file=sys.stderr)
        return 0
    stores = _plan_remove(scope, removals, args.force, args.dry_run)
    plan: tuple[InstallPlan, ...] = ()
    if missing:
        plan = _plan_install(scope, config, source, missing, mode, args.overwrite, args.dry_run)
    if not args.dry_run:
        if removals:
            _apply_remove(scope, removals, stores, args.force)
        if plan:
            _apply_install(scope, config, source, plan, mode, args.overwrite)
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return 0


def _check_locked(scope: InstallScope, source, wanted, kept) -> None:
    """`sync-skills --locked`: stop before any change unless skill-tools.lock agrees."""

    locked = load_lockfile(lockfile_path(scope.root))
    problems = check_sync_against_lock(
        locked, source, wanted, kept, lambda entry: link_entry_files(scope.root, entry)
    )
    if problems:
        for line in problems:
            print(line)
        raise InstallError(
            f"{lockfile_path(scope.root)} does not match; nothing was changed "
            "(`skill-tools lock` rewrites it from what is installed)"
        )


def _command_update(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    ensure_project_root_allowed(scope, "update-skills")
    root = scope.root
    selected = _select_managed_entries(_managed_entries(scope), args.skills)
    if not selected:
        print("(no managed skills)")
        return 0
    config = _load_runtime_config(args, cwd, scope=scope)
    ensure_outside_store(scope, config.store.path)
    source = create_source(config)
    matching = tuple(entry for entry in selected if _entry_matches_source(entry, source, root))
    for entry in selected:
        if entry not in matching:
            if args.skills:
                raise InstallError(
                    f"configured source does not match managed entry {entry['canonicalId']}; "
                    "refusing an implicit source switch"
                )
            print(
                f"warning: source changed for {entry['canonicalId']}; not updating it",
                file=sys.stderr,
            )
    if not matching:
        return 0

    records = {record.canonical_id: record for record in discover_catalog(source)}
    plans: list[InstallPlan] = []
    copied: list[dict] = []
    store = Store.from_config(config)
    link_bundles: dict[str, SkillBundle] = {}
    link_referrers: list[Referrer] = []
    shown_links: list[tuple[dict, Path, str | None]] = []
    # Unchanged skills whose recorded version differs (recorded before versions
    # existed): only the manifests are rewritten, never the files.
    project_versions: dict[str, str | None] = {}
    store_versions: dict[str, str | None] = {}
    store_entries = (
        {item.store_path.casefold(): item for item in store.list_entries()}
        if any(entry["mode"] == "link" for entry in matching)
        else {}
    )
    action = "would update" if args.dry_run else "update"
    for entry in matching:
        record = records.get(entry["canonicalId"])
        if record is None:
            print(
                f"warning: {entry['canonicalId']} is no longer in the catalog; keeping installed files",
                file=sys.stderr,
            )
            continue
        if entry["mode"] == "link":
            link = verify_link_entry(root, entry, store_root=store.root, force=args.force)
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
                    store_versions[store_entry.store_path] = version
                if entry.get("version") != version:
                    project_versions[entry["installPath"]] = version
                continue
            # One refresh per store entry, however many links select it.
            link_bundles.setdefault(entry["store"].casefold(), record.bundle)
            link_referrers.append(
                Referrer(root, entry["installPath"], entry["canonicalId"], entry["store"])
            )
            shown_links.append((entry, link, record.version))
            continue
        target = verify_entry(root, entry, force=args.force)
        if _unchanged(source, record.bundle, root, entry):
            print(
                f"unchanged\t{entry['canonicalId']}\t{scope.display(target)}"
                f"{_version_column(record.version)}"
            )
            if entry.get("version") != record.version:
                project_versions[entry["installPath"]] = record.version
            continue
        plan = InstallPlan(
            bundle=record.bundle,
            target=target,
            target_name=entry["target"],
            overwrite=True,
        )
        plans.append(plan)
        copied.append(entry)
        suffix = " (force: modified managed files will be replaced)" if args.force else ""
        print(
            f"{action}\t{entry['canonicalId']}\t{scope.display(target)}"
            f"{_version_change(entry.get('version'), record.version)}{suffix}"
        )
        _print_unmanaged_notice(target, entry, "deleted with the old directory")
    for entry, link, version in shown_links:
        store_entry = store_entries.get(entry["store"].casefold())
        shared = len(store_entry.referrers) if store_entry is not None else 0
        suffix = " (force: store entry contents may be replaced)" if args.force else ""
        print(
            f"{action}\t{entry['canonicalId']}\t{scope.display(link)}"
            f"{_version_change(entry.get('version'), version)}"
            f"\t(shared: store entry {entry['store']} has {shared} link(s)){suffix}"
        )
    if plans and not args.dry_run:
        execute_install(
            source,
            tuple(plans),
            root,
            overwrite=True,
            managed_entries=tuple(copied),
            force_managed=args.force,
            state_dir=scope.state_dir,
        )
    if link_bundles and not args.dry_run:
        # Refreshing the store entry updates every project that links to it; the
        # project links stay as they are. The referrers are re-recorded so a store
        # entry re-created under --force is not garbage collected.
        store.ensure(
            source,
            tuple(link_bundles.values()),
            referrers=link_referrers,
            refresh=True,
            force=args.force,
        )
        # The links now point at the refreshed contents: record their version too.
        project_versions.update(
            {entry["installPath"]: version for entry, _, version in shown_links}
        )
    if not args.dry_run and store_versions:
        record_entry_versions(store.root, store_versions, state_dir=store.state_dir)
    if not args.dry_run and project_versions:
        record_entry_versions(root, project_versions, state_dir=scope.state_dir)
    if not args.dry_run:
        # A changed link entry is this project's update too; the store refresh itself
        # is not recorded as a store event (that would count the same change twice).
        record_skill_changes(
            scope,
            (
                SkillChange("update", entry["canonicalId"], entry["mode"], source.descriptor)
                for entry in [*copied, *(entry for entry, _, _ in shown_links)]
            ),
        )
    return 0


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
