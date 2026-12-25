"""Agent hook commands."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from ..config import HooksConfig, create_source
from ..hooks.catalog import AGENTS, filter_hooks, hook_payload, load_hook_catalog
from ..hooks.changes import PASSIVE_VERBS
from ..hooks.install import (
    HookChangeSet,
    HookTarget,
    apply_hook_changes,
    ensure_installable,
    global_agents,
    parse_agents,
    select_install_targets,
    select_managed_hooks,
)
from ..install.state import load_project_manifest, _project_install_lock
from ..install.transaction import recover_transaction
from ..models import EmptyInstallListError, InstallError
from ..needs.bundle import BundleRoot
from ..needs.check import installed_skills, needed_hooks
from ..install.scope import InstallScope, ensure_outside_store, ensure_project_root_allowed
from ..projects.fleet import SourceCache
from .bundle_notice import bundles_to_keep
from .doctor_cmd import warn_missing_setup
from .needs_notice import note_skills_using_hooks, warn_missing_after_update, warn_still_needed
from .recording import record_hook_changes
from .arguments import (
    _manifest_source_label,
    _add_runtime_arguments,
    _examples,
    _add_scope_arguments,
    _add_update_argument,
    _entry_matches_source,
    _load_runtime_config,
    _source_description,
    resolve_sync_update,
)


def _add_hooks_command(commands) -> None:
    hooks = commands.add_parser(
        "hooks",
        help="list, install, update, sync, remove, and upstream the agent hooks in repo-hooks.yaml",
        description=(
            "Agent hooks from the hook catalog that the source's repo-hooks.yaml points to, "
            "for claude, codex, cursor, antigravity, copilot, and kilo. install copies the "
            "hook files and adds the agent's registration (.claude/settings.json, "
            ".codex/hooks.json, ...); the same manifest as skills records them, and the verbs "
            "mean what they mean for `skills`. Install paths, registration files, the runner, "
            "and --global locations: docs/hooks.md."
        ),
    )
    subcommands = hooks.add_subparsers(
        dest="hooks_command", required=True, metavar="<hooks command>"
    )
    list_command = subcommands.add_parser(
        "list",
        help="list hooks as hook id, supported agents, and summary",
        epilog=_examples(
            "skill-tools hooks list",
            "skill-tools hooks list --agent codex --json",
            "skill-tools hooks list --all",
        ),
    )
    _add_runtime_arguments(list_command)
    list_command.add_argument(
        "--agent", choices=AGENTS, help="only show hooks available for this agent"
    )
    list_command.add_argument(
        "--all",
        action="store_true",
        help="also show hooks marked distributable: false (repository-only)",
    )
    list_command.add_argument("--json", action="store_true", help="write hooks as JSON")

    agent_help = "agent name(s), comma-separated: " + ", ".join(AGENTS)
    install = subcommands.add_parser(
        "install",
        help="copy hooks into this project (or with --global the user-wide location) "
        "and register them for the chosen agents",
        epilog=_examples(
            "skill-tools hooks install --agent claude nested_agents_md",
            "skill-tools hooks install --agent claude,codex nested_agents_md agent_sessions "
            "--dry-run",
            "skill-tools hooks install --project-dir ../other-project --agent claude "
            "nested_agents_md",
            "skill-tools hooks install --global --agent claude,codex nested_agents_md --dry-run",
        ),
        description=(
            "Copy the hooks and add their registrations as one transaction. When a hook is made "
            "for a skill (the skill names it in meta.needs_hooks) that is not installed, the "
            "skill and the command that installs it are shown (local source only)."
        ),
    )
    _add_runtime_arguments(install)
    _add_scope_arguments(install, global_option=True)
    install.add_argument("hooks", nargs="+", help="hook ids from `skill-tools hooks list`")
    install.add_argument(
        "--agent", help=f"{agent_help} (default: hooks.default_agents from the config)"
    )
    install.add_argument(
        "--dry-run", action="store_true", help="show files and registrations without changes"
    )
    install.add_argument(
        "--overwrite",
        action="store_true",
        help="replace unmanaged files that already exist at the hook's install path",
    )

    installed = subcommands.add_parser(
        "installed",
        help="list hooks recorded in this project's managed manifest",
        epilog=_examples("skill-tools hooks installed", "skill-tools hooks installed --global"),
    )
    _add_scope_arguments(installed, global_option=True)
    installed.add_argument("--json", action="store_true", help="write managed hooks as JSON")

    update = subcommands.add_parser(
        "update",
        help="update hooks managed in this project (or with --global, user-wide)",
        epilog=_examples(
            "skill-tools hooks update --dry-run", "skill-tools hooks update --all-projects"
        ),
    )
    _add_runtime_arguments(update)
    _add_scope_arguments(update, global_option=True, all_projects=True)
    update.add_argument("hooks", nargs="*", help="managed hook ids (default: every managed hook)")
    update.add_argument("--agent", help=f"only update these agents ({agent_help})")
    update.add_argument("--dry-run", action="store_true", help="show changes without applying")
    update.add_argument(
        "--force",
        action="store_true",
        help="replace modified hook files and skip registrations edited by hand",
    )

    sync = subcommands.add_parser(
        "sync",
        help="make the managed hooks match hooks.install in the config: install the listed "
        "hooks that are missing and remove managed hooks that are no longer listed "
        "(except those an installed skill needs or an installed template comes with)",
        epilog=_examples("skill-tools hooks sync --dry-run", "skill-tools hooks sync --update"),
    )
    _add_runtime_arguments(sync)
    _add_scope_arguments(sync, global_option=True, all_projects=True)
    sync.add_argument("--dry-run", action="store_true", help="show changes without applying")
    sync.add_argument(
        "--overwrite",
        action="store_true",
        help="replace unmanaged files that already exist at a new hook's install path",
    )
    sync.add_argument(
        "--force",
        action="store_true",
        help="delete modified hook files of unlisted hooks and skip registrations edited by hand "
        "(with --update, also replace modified files of the hooks being updated)",
    )
    _add_update_argument(sync, "hooks")

    upstream = subcommands.add_parser(
        "upstream",
        help="carry fixes made to installed hook files back to the hook sources in the local "
        "source clone, and rebuild",
        description=(
            "For hook files edited where they are installed, write the change back into the "
            "modules the hook is built from (scenarios, adapters, common code) in the "
            "configured local source, rebuild the distributed files with the source's build "
            "command, and record the new hashes so the next `hooks update` does not stop on "
            "drift. Nothing is committed: commit the sources and generated/ in the source "
            "repository yourself.\n\n"
            "A distributed hook file is a build output. Its diff from the source's generated "
            "file is moved line by line onto the source modules through sourcemap.json (next "
            "to the hook catalog). The run counts only when the rebuilt file equals the "
            "installed one; otherwise the source modules are put back, generated/ is rebuilt "
            "again, and it exits 4.\n\n"
            "- Each installed file is compared with the hash recorded at install and the "
            "source's generated file. A file changed here only is written back; one already "
            "equal to the source is only re-recorded; one whose generated file changed in the "
            "source since install is a conflict (exit 4, nothing written; --force maps the "
            "change onto the current sources anyway).\n"
            "- A change in lines the builder wrote itself (merged imports, markers, the "
            "Copilot guard), or a catalog without sourcemap.json, cannot be written back "
            "(exit 4): pass --patch. So can two copies that change the same lines differently.\n"
            "- The rebuild runs the source's own command (sourcemap.json `build`, then "
            "`check`) in the source root, so the tools it needs (just, uv) must be on PATH. "
            "It stops first when generated/ has uncommitted changes.\n"
            "- Registration entries edited by hand (.claude/settings.json etc.) are not written "
            "back: change the hook's hook.yaml in the source. Seed files and files deleted "
            "here are left alone. Hooks marked distributable: false are skipped.\n"
            "- Only hooks installed from the configured local source are written (another "
            "source, or a GitHub source: exit 3). The rebuild changes the files of the same "
            "hook for the other agents too: they and other projects pick them up with "
            "`hooks update`.\n\n"
            "--patch [FILE] writes nothing: it prints (or saves to FILE) a git-style diff of the "
            "source modules, paths relative to the source root, for `git apply` or a "
            "`feedback add` body. A change it cannot map stays a diff of the generated file, "
            "marked with a `# skill-tools:` line. A file whose original is no longer in the "
            "source is left out as `base unavailable`."
        ),
        epilog=_examples(
            "skill-tools hooks upstream --dry-run nested_agents_md",
            "skill-tools hooks upstream nested_agents_md --agent claude",
            "skill-tools hooks upstream --global",
            "skill-tools hooks upstream nested_agents_md --patch > hook.patch",
        ),
    )
    _add_runtime_arguments(upstream, index_path=False)
    _add_scope_arguments(upstream, global_option=True)
    upstream.add_argument("hooks", nargs="*", help="managed hook ids (default: every managed hook)")
    upstream.add_argument("--agent", help=f"only these agents ({agent_help})")
    upstream.add_argument(
        "--dry-run", action="store_true", help="show what would be written without writing"
    )
    upstream.add_argument(
        "--force",
        action="store_true",
        help="when the source's generated file changed too, map the change onto the current "
        "sources anyway",
    )
    upstream.add_argument(
        "--patch",
        nargs="?",
        const="-",
        metavar="FILE",
        help="write nothing; print the changes as a diff for `git apply`, or save it to FILE "
        "(without FILE, put --patch after the hook ids)",
    )

    remove = subcommands.add_parser(
        "remove",
        help="remove hooks managed in this project (or with --global, user-wide)",
        epilog=_examples("skill-tools hooks remove nested_agents_md --agent codex"),
    )
    _add_scope_arguments(remove, global_option=True)
    remove.add_argument("hooks", nargs="*", help="managed hook ids (default: every managed hook)")
    remove.add_argument("--agent", help=f"only remove these agents ({agent_help})")
    remove.add_argument("--dry-run", action="store_true", help="show changes without applying")
    remove.add_argument(
        "--force",
        action="store_true",
        help="delete modified hook files and skip registrations edited by hand",
    )


def _command_hooks_list(args: argparse.Namespace, cwd: Path) -> int:
    config = _load_runtime_config(args, cwd)
    source = create_source(config)
    hooks = filter_hooks(load_hook_catalog(source), agent=args.agent, include_private=args.all)
    agents = None if args.agent is None else (args.agent,)
    if args.json:
        print(
            json.dumps([hook_payload(hook, agents) for hook in hooks], ensure_ascii=False, indent=2)
        )
    elif not hooks:
        print("(no hooks)")
    else:
        for hook in hooks:
            summary = hook.description
            if not hook.distributable:
                summary += " (not distributable)"
            print(f"{hook.id}	{','.join(item.agent for item in hook.agents)}	{summary}")
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return 0


def _print_hook_changes(result: HookChangeSet, dry_run: bool, scope: InstallScope) -> None:
    for warning in dict.fromkeys(result.warnings):
        print(f"warning: {warning}", file=sys.stderr)
    if not result.actions:
        print("(no changes)")
    for verb, *fields in result.actions:
        passive = verb in PASSIVE_VERBS
        if scope.is_global and fields:
            # The last field is a root-relative path (or "<file> <event> [matcher]").
            fields[-1] = f"~/{fields[-1]}"
        print("\t".join([f"would {verb}" if dry_run and not passive else verb, *fields]))


def _record(
    scope: InstallScope,
    result: HookChangeSet,
    dry_run: bool,
    *,
    source=None,
    install: list[HookTarget] | tuple[HookTarget, ...] = (),
    remove: list[dict] | tuple[dict, ...] = (),
) -> None:
    """Record what a hooks command changed (nothing for --dry-run)."""

    if dry_run:
        return
    sources = {(entry["hookId"], entry["agent"]): entry["source"] for entry in remove}
    descriptor = None if source is None else source.descriptor
    sources.update({target.key: descriptor for target in install})
    record_hook_changes(scope, result.actions, sources)


def _command_hooks_install(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    ensure_project_root_allowed(scope, "hooks install")
    with _project_install_lock(scope.root, state_dir=scope.state_dir):
        recover_transaction(scope.root, state_dir=scope.state_dir)
    config = _load_runtime_config(args, cwd, scope=scope)
    ensure_outside_store(scope, config.store.path)
    agents = parse_agents(args.agent, config.hooks)
    scope_warnings: list[str] = []
    if scope.is_global:
        agents, scope_warnings = global_agents(agents, explicit=args.agent is not None)
    source = create_source(config)
    targets, warnings_ = select_install_targets(
        load_hook_catalog(source),
        args.hooks,
        agents,
        config.hooks,
        source,
        scope.root,
        global_scope=scope.is_global,
    )
    warnings_[:0] = scope_warnings
    result = apply_hook_changes(
        scope.root,
        source=source,
        hooks_config=config.hooks,
        install=targets,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
        state_dir=scope.state_dir,
        global_scope=scope.is_global,
    )
    result.warnings[:0] = warnings_
    _print_hook_changes(result, args.dry_run, scope)
    _record(scope, result, args.dry_run, source=source, install=targets)
    print(f"source: {_source_description(source)}", file=sys.stderr)
    if not args.dry_run:
        note_skills_using_hooks(scope, config, source, [target.hook.id for target in targets])
        warn_missing_setup(source, scope=scope, hooks=[target.key for target in targets])
    return 0


def _managed_hooks(scope: InstallScope) -> list[dict]:
    with _project_install_lock(scope.root, state_dir=scope.state_dir):
        recover_transaction(scope.root, state_dir=scope.state_dir)
        return load_project_manifest(scope.root, state_dir=scope.state_dir)["hooks"]


def _selected_managed_hooks(args: argparse.Namespace, scope: InstallScope) -> tuple[dict, ...]:
    agents = None if args.agent is None else parse_agents(args.agent, HooksConfig())
    return select_managed_hooks(_managed_hooks(scope), args.hooks, agents)


def managed_hook_selectors(args: argparse.Namespace, scope: InstallScope) -> list[str]:
    """The hook ids in ``args.hooks`` managed in ``scope`` for ``--agent`` (all agents if unset)."""

    agents = None if args.agent is None else parse_agents(args.agent, HooksConfig())
    managed = {
        entry["hookId"]
        for entry in _managed_hooks(scope)
        if agents is None or entry["agent"] in agents
    }
    return [hook_id for hook_id in args.hooks if hook_id in managed]


def _source_and_catalog(config, sources: SourceCache | None, *, read_catalog: bool = True):
    """The configured source and (when asked) its hook catalog, shared across scopes."""

    if sources is None:
        source = create_source(config)
        return source, (load_hook_catalog(source) if read_catalog else ())
    source = sources.source(config)
    if not read_catalog:
        return source, ()
    return source, sources.catalog(config, "hooks", load_hook_catalog)


def _command_hooks_installed(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    entries = _managed_hooks(scope)
    if args.json:
        print(json.dumps(entries, ensure_ascii=False, indent=2))
    elif not entries:
        print("(no managed hooks)")
    else:
        print("hook_id\tagent\tinstall_dir\tregistered_in\tsource")
        for entry in entries:
            source = entry["source"]
            source_label = _manifest_source_label(source, scope.root)
            files = sorted({item["file"] for item in entry["registrations"]}) or [
                "(placement only)"
            ]
            print(
                f"{entry['hookId']}\t{entry['agent']}\t{entry['installDir']}\t"
                f"{','.join(files)}\t{source_label}"
            )
    return 0


def _hooks_matching_source(
    selected, source, scope: InstallScope, warnings_: list[str], *, explicit: bool
) -> list[dict]:
    """Managed hooks recorded from the configured source; the rest warn (or stop when named)."""

    matching: list[dict] = []
    for entry in selected:
        if _entry_matches_source(entry, source, scope.root):
            matching.append(entry)
        elif explicit:
            raise InstallError(
                f"configured source does not match managed hook {entry['hookId']} "
                f"({entry['agent']}); refusing an implicit source switch"
            )
        else:
            warnings_.append(
                f"source changed for {entry['hookId']} ({entry['agent']}); not updating it"
            )
    return matching


def _hook_update_targets(
    matching, catalog, source, scope: InstallScope, warnings_: list[str]
) -> tuple[list[dict], list[HookTarget]]:
    """An update is remove + reinstall of the same hook/agent at its install dir."""

    hooks = {hook.id: hook for hook in catalog}
    removals: list[dict] = []
    targets: list[HookTarget] = []
    for entry in matching:
        hook = hooks.get(entry["hookId"])
        spec = hook.agent(entry["agent"]) if hook is not None else None
        if hook is None or spec is None:
            warnings_.append(
                f"{entry['hookId']} ({entry['agent']}) is no longer in the catalog; "
                "keeping the installed files"
            )
            continue
        ensure_installable(hook, source, scope.root, global_scope=scope.is_global)
        removals.append(entry)
        targets.append(HookTarget(hook, spec, entry["installDir"]))
    return removals, targets


def _command_hooks_update(
    args: argparse.Namespace,
    cwd: Path,
    scope: InstallScope,
    *,
    sources: SourceCache | None = None,
) -> int:
    ensure_project_root_allowed(scope, "hooks update")
    selected = _selected_managed_hooks(args, scope)
    if not selected:
        print("(no managed hooks)")
        return 0
    config = _load_runtime_config(args, cwd, scope=scope)
    ensure_outside_store(scope, config.store.path)
    source, _ = _source_and_catalog(config, sources, read_catalog=False)
    warnings_: list[str] = []
    matching = _hooks_matching_source(selected, source, scope, warnings_, explicit=bool(args.hooks))
    catalog = _source_and_catalog(config, sources)[1] if matching else ()
    removals, targets = _hook_update_targets(matching, catalog, source, scope, warnings_)
    result = HookChangeSet()
    if targets:
        result = apply_hook_changes(
            scope.root,
            source=source,
            hooks_config=config.hooks,
            remove=removals,
            install=targets,
            force=args.force,
            dry_run=args.dry_run,
            state_dir=scope.state_dir,
            global_scope=scope.is_global,
        )
    result.warnings[:0] = warnings_
    _print_hook_changes(result, args.dry_run, scope)
    _record(scope, result, args.dry_run, source=source, install=targets, remove=removals)
    warn_missing_after_update(scope, config, source, sources)
    return 0


def _needed_managed_hooks(scope: InstallScope, config) -> dict[tuple[str, str], tuple[str, ...]]:
    """``(hook id, agent)`` that installed skills need -> the names of those skills."""

    entries = load_project_manifest(scope.root, state_dir=scope.state_dir)["entries"]
    return needed_hooks(
        installed_skills(scope, entries), config.hooks.default_agents, config.needs_skip
    )


def _bundled_managed_hooks(
    keys: Iterable[tuple[str, str]], templates: Sequence[BundleRoot], config
) -> dict[tuple[str, str], list[str]]:
    """The ``keys`` that a template comes with, for whichever agent they were installed."""

    names = {
        (hook_id, agent): [
            root.skill.name for root in templates if hook_id in root.template.bundle.hooks
        ]
        for hook_id, agent in sorted(keys)
        if hook_id not in config.needs_skip
    }
    return {key: templates_ for key, templates_ in names.items() if templates_}


def _command_hooks_sync(
    args: argparse.Namespace,
    cwd: Path,
    scope: InstallScope,
    *,
    sources: SourceCache | None = None,
) -> int:
    """Converge the managed hooks on ``hooks.install``.

    A managed hook that an installed skill needs, or that an installed template comes
    with, stays even when it is not listed.
    Hooks already installed are kept as is unless the update stage is on
    (``--update`` or ``sync.update``), which reinstalls them like ``hooks update``.
    Removals, updates, and installs are one transaction, checked before any write.
    """

    ensure_project_root_allowed(scope, "hooks sync")
    config = _load_runtime_config(args, cwd, scope=scope)
    desired = config.hooks.install
    if not desired:
        where = config.config_path or "skill-tools.yaml"
        raise EmptyInstallListError(
            f"hooks.install is empty in {where}; list the hook ids per agent"
        )
    ensure_outside_store(scope, config.store.path)
    update = resolve_sync_update(args, config)
    agents = tuple(desired)
    warnings_: list[str] = []
    if scope.is_global:
        agents, warnings_ = global_agents(agents, explicit=False)
    wanted = {(hook_id, agent) for agent in agents for hook_id in desired[agent]}
    managed = _managed_hooks(scope)
    managed_keys = {(entry["hookId"], entry["agent"]) for entry in managed}
    source, catalog = _source_and_catalog(config, sources)

    def keep(needed: Mapping[tuple[str, str], Sequence[str]]) -> None:
        for key, names in needed.items():
            if key in managed_keys and key not in wanted:
                wanted.add(key)
                print(
                    f"note: keeping {key[0]} ({key[1]}) (needed by {', '.join(names)})",
                    file=sys.stderr,
                )

    keep(_needed_managed_hooks(scope, config))
    if managed_keys - wanted:
        templates = bundles_to_keep(scope, config, source, sources)
        keep(_bundled_managed_hooks(managed_keys - wanted, templates, config))
    removals = [entry for entry in managed if (entry["hookId"], entry["agent"]) not in wanted]
    targets: list[HookTarget] = []
    for agent in agents:
        missing = [hook_id for hook_id in desired[agent] if (hook_id, agent) not in managed_keys]
        if not missing:
            continue
        selected, selection_warnings = select_install_targets(
            catalog,
            missing,
            (agent,),
            config.hooks,
            source,
            scope.root,
            global_scope=scope.is_global,
        )
        targets.extend(selected)
        warnings_.extend(selection_warnings)
    added = [target.key for target in targets]
    if update:
        kept = [entry for entry in managed if (entry["hookId"], entry["agent"]) in wanted]
        matching = _hooks_matching_source(kept, source, scope, warnings_, explicit=False)
        updated, reinstalled = _hook_update_targets(matching, catalog, source, scope, warnings_)
        removals.extend(updated)
        targets[:0] = reinstalled
    result = HookChangeSet()
    if removals or targets:
        result = apply_hook_changes(
            scope.root,
            source=source,
            hooks_config=config.hooks,
            remove=removals,
            install=targets,
            overwrite=args.overwrite,
            force=args.force,
            dry_run=args.dry_run,
            state_dir=scope.state_dir,
            global_scope=scope.is_global,
        )
    result.warnings[:0] = warnings_
    _print_hook_changes(result, args.dry_run, scope)
    _record(scope, result, args.dry_run, source=source, install=targets, remove=removals)
    print(f"source: {_source_description(source)}", file=sys.stderr)
    if not args.dry_run:
        warn_missing_setup(source, scope=scope, hooks=added)
    return 0


def _command_hooks_remove(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    selected = _selected_managed_hooks(args, scope)
    if not selected:
        print("(no managed hooks)")
        return 0
    # Removal needs no source or config: every path it touches is in the manifest.
    # (The config only tells which needs to leave out of the warning.)
    result = apply_hook_changes(
        scope.root,
        remove=selected,
        force=args.force,
        dry_run=args.dry_run,
        state_dir=scope.state_dir,
        global_scope=scope.is_global,
    )
    _print_hook_changes(result, args.dry_run, scope)
    _record(scope, result, args.dry_run, remove=selected)
    warn_still_needed(args, cwd, scope, hooks=selected)
    return 0
