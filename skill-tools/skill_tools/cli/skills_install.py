"""`skills list` and `skills install`, and the install plan shared with `skills sync`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from ..catalog import discover_catalog, select_records
from ..config import create_source
from ..install.installer import execute_install
from ..install.plan import InstallPlan, build_plan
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
from ..projects.report import count_current
from ..source import display_skill_path
from .arguments import (
    _load_runtime_config,
    _source_description,
)
from .doctor_cmd import warn_missing_setup
from .recording import SkillChange, record_skill_changes
from .skills_common import SELF_SELECTOR, _forget_referrers, _managed_entries, _version_column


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
    ensure_project_root_allowed(scope, "skills install")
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
        warn_missing_setup(source, scope=scope, skills=selected)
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
