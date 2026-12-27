"""`skills list` and `skills install`, and the install plan shared with `skills sync`."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from ..catalog import discover_catalog, select_records
from ..config import create_source
from ..install.installer import execute_install
from ..hooks.install import parse_agents
from ..install.manifest_entries import bundle_file_hashes
from ..install.note_guard import refuse_unsaved_notes, unsaved_notes
from ..install.plan import InstallPlan, build_plan, check_plan, check_targets, plan_items
from ..install.scope import (
    InstallScope,
    ensure_outside_store,
    ensure_project_root_allowed,
)
from ..install.state import _project_install_lock, load_project_manifest
from ..install.store import Store
from ..install.store_keys import entry_relative_path
from ..install.store_links import install_links
from ..install.transaction import recover_transaction
from ..install.unmanaged import (
    has_unmanaged_skill,
)
from ..models import (
    ConfigError,
    InstallError,
    SkillBundle,
)
from ..needs.check import InstalledSkill, installed_skills
from ..needs.closure import new_placement
from ..projects.report import count_current
from ..repo_notes import project_records
from ..source import display_skill_path
from .arguments import (
    _load_runtime_config,
    _source_description,
)
from .doctor_cmd import warn_missing_setup
from .needs_install import (
    Additions,
    finish_hook_stage,
    plan_additions,
    print_additions,
    print_related,
    run_hook_stage,
    warn_left_out,
)
from .recording import SkillChange, record_skill_changes
from .skills_common import (
    SELF_SELECTOR,
    _forget_referrers,
    _managed_entries,
    _version_column,
    note_omitted_repo_notes,
    warn_unknown_note_repositories,
)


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
    """Install the named skills and, unless ``--no-deps``, what they need and lack.

    Everything is resolved and checked first. Then the skills are written, then the
    hooks: two transactions, so a failure between them leaves the hooks out, and the
    same command adds them later.
    """

    ensure_project_root_allowed(scope, "skills install")
    root, state_dir = scope.root, scope.state_dir
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
    config = _load_runtime_config(args, cwd, scope=scope)
    mode = _resolve_install_mode(args.mode, config.install_mode, scope)
    ensure_outside_store(scope, config.store.path)
    agents = None if args.agent is None else parse_agents(args.agent, config.hooks)
    source = create_source(config)
    records = discover_catalog(source)
    warn_unknown_note_repositories(records, config, scope)
    if mode == "copy":
        records = project_records(records, config, scope)
    selected = _select_bundles(source, config, args.skills, records)
    targets = tuple(args.target.split(",")) if args.target is not None else None
    check_targets(config, targets)
    named = plan_items(
        root, selected, config, args.overwrite, targets, global_scope=scope.is_global
    )
    manifest = load_project_manifest(root, state_dir=state_dir)
    by_id = {record.canonical_id: record for record in records}

    def additions_for(skills: list[InstalledSkill]) -> Additions:
        return plan_additions(scope, config, source, records, skills, manifest, agents)

    # A named skill that is there already stops the command, unless something it needs is
    # missing: then it stays as it is and only the missing parts are added.
    kept: dict[Path, InstalledSkill] = {}
    if not args.no_deps and not args.overwrite:
        kept = _already_installed(scope, named, manifest["entries"], by_id)
        if kept and not additions_for(list(kept.values())):
            kept = {}
    new = [item for item in named if item.target not in kept]
    check_plan(root, new, state_dir=state_dir)
    roots = [
        kept.get(item.target)
        or new_placement(scope, config, by_id[item.bundle.canonical_id], item.target_name)
        for item in named
    ]
    additions = Additions() if args.no_deps else additions_for(roots)
    plan = (*new, *additions.skills)
    check_plan(root, plan, state_dir=state_dir)
    hooks = None
    if additions.hooks:
        hooks = run_hook_stage(scope, config, source, additions, dry_run=True)
    for skill in kept.values():
        print(
            f"note: {skill.canonical_id} is already installed; adding only what is missing",
            file=sys.stderr,
        )
    print_additions(additions)
    _show_plan(scope, config, source, plan, mode, args.dry_run)
    if not args.dry_run:
        if plan:
            _apply_install(scope, config, source, plan, mode)
        if additions.hooks:
            hooks = run_hook_stage(scope, config, source, additions, dry_run=False)
    if hooks is not None:
        finish_hook_stage(scope, source, additions, hooks, dry_run=args.dry_run)
    if args.no_deps:
        warn_left_out(scope, config, source, roots, manifest, agents)
    print_related(scope, config, records, roots, additions.skills, manifest)
    if not args.dry_run:
        warn_missing_setup(
            source,
            scope=scope,
            skills=list({item.bundle.canonical_id: item.bundle for item in plan}.values()),
            hooks=[target.key for target in additions.hooks],
        )
    return 0


def _already_installed(
    scope: InstallScope, named: Sequence[InstallPlan], entries: Sequence[dict], by_id
) -> dict[Path, InstalledSkill]:
    """The named placements that this scope already manages and that are still on disk."""

    managed = {(entry["installPath"].casefold(), entry["canonicalId"]): entry for entry in entries}
    found: dict[Path, InstalledSkill] = {}
    for item in named:
        path = item.target.relative_to(scope.root).as_posix().casefold()
        entry = managed.get((path, item.bundle.canonical_id))
        if entry is not None and os.path.lexists(item.target):
            (found[item.target],) = installed_skills(scope, [entry], fallback=by_id)
    return found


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


def _plan_install(
    scope: InstallScope,
    config,
    source,
    selected: Sequence[SkillBundle],
    mode: str,
    overwrite: bool,
    dry_run: bool,
) -> tuple[InstallPlan, ...]:
    """Validate and print the install plan; nothing is written."""

    plan = build_plan(
        scope.root,
        tuple(selected),
        config,
        overwrite,
        state_dir=scope.state_dir,
        global_scope=scope.is_global,
    )
    _show_plan(scope, config, source, plan, mode, dry_run)
    return plan


def _show_plan(
    scope: InstallScope, config, source, plan: Sequence[InstallPlan], mode: str, dry_run: bool
) -> None:
    """Print a validated plan; refuse a destination inside the link store or one with unsaved notes."""

    store = Store.from_config(config)
    _refuse_replacing_notes(scope, source, plan, mode)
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
    note_omitted_repo_notes([item.bundle for item in plan], config, scope, link=mode == "link")
    if not scope.is_global:
        _warn_about_global_duplicates(config, plan)
    if mode == "link":
        for item in plan:
            store.ensure_outside(item.target.parent, "skill destination")


def _refuse_replacing_notes(
    scope: InstallScope, source, plan: Sequence[InstallPlan], mode: str
) -> None:
    replaced = [item for item in plan if os.path.lexists(item.target)]
    if not replaced:
        return
    entries = load_project_manifest(scope.root, state_dir=scope.state_dir)["entries"]
    recorded = {entry["installPath"].casefold(): entry["files"] for entry in entries}
    for item in replaced:
        files = recorded.get(item.target.relative_to(scope.root).as_posix().casefold(), {})
        if unsaved_notes(item.target, files, {}):
            incoming = {} if mode == "link" else bundle_file_hashes(source, item.bundle)
            # `skills upstream` works on managed skills only.
            managed = files and not scope.is_global
            skill = item.bundle.canonical_id if managed else None
            refuse_unsaved_notes(item.target, files, incoming, skill=skill)


def _apply_install(
    scope: InstallScope,
    config,
    source,
    plan: tuple[InstallPlan, ...],
    mode: str,
) -> None:
    """Write a validated plan; each item's own ``overwrite`` decides about its target."""

    root, state_dir = scope.root, scope.state_dir
    store = Store.from_config(config)
    managed = _managed_entries(scope)
    previous = {entry["installPath"].casefold(): entry for entry in managed}
    if mode == "link":
        install_links(store, source, plan, root, state_dir=state_dir)
    else:
        execute_install(source, plan, root, state_dir=state_dir)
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
                item.bundle.version,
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
    links still allows `skills install --global`.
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
