"""`templates list|install|installed|update|diff|remove`: templates of repo-templates.yaml.

Each command works on one project. The record is ``skill-tools.templates.lock``
(see ``templates.lock``), not the manifest, so these commands do not go through
``run_scoped``, which follows up on the manifest.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

from ..config import create_source
from ..hooks.catalog import AGENTS
from ..install.manifest import _safe_relative
from ..install.scope import (
    InstallScope,
    ensure_outside_store,
    is_home_or_ancestor,
    resolve_scope,
)
from ..install.state import _project_install_lock, load_project_manifest, manifest_path
from ..install.transaction import recover_transaction
from ..models import CatalogError, ConfigError, InstallError
from ..needs.bundle import bundle_roots, with_includes
from ..source import display_skill_path
from ..templates.catalog import load_template_catalog, template_payload
from ..templates.install import (
    PASSIVE_VERBS,
    FileDifference,
    Resolutions,
    TemplateChangeSet,
    apply_template_changes,
    select_entries,
    template_differences,
)
from ..templates.lock import TEMPLATE_LOCK_NAME, load_template_lock, parent_key
from .arguments import (
    _add_runtime_arguments,
    _add_scope_arguments,
    _examples,
    _load_runtime_config,
    _source_description,
)
from .recording import record_template_changes, touch_scope
from .templates_bundle import note_missing_bundle, plan_bundle

CONFLICT_EXIT_CODE = 4


def _add_templates_command(commands) -> None:
    templates = commands.add_parser(
        "templates",
        help="list, install, update, and remove the templates in repo-templates.yaml",
        description=(
            "Folders to copy into a repository and keep there (plans, decision records, ...), "
            "from the folder that the source's repo-templates.yaml points to. Each template has "
            "its own version, declared in its template.toml. What a project holds is recorded in "
            f"{TEMPLATE_LOCK_NAME}, which is committed with the files. An update takes over "
            "everything that does not conflict with your changes."
        ),
    )
    sub = templates.add_subparsers(
        dest="templates_command", required=True, metavar="<templates command>"
    )
    _add_list_command(sub)
    _add_install_command(sub)
    _add_installed_command(sub)
    _add_update_command(sub)
    _add_diff_command(sub)
    _add_remove_command(sub)


def _add_list_command(sub) -> None:
    parser = sub.add_parser(
        "list",
        help="list templates as name, version, default destination, and summary",
        description=(
            "Print `name<TAB>version<TAB>default destination<TAB>summary`; the resolved source "
            "goes to stderr. The destination is relative to the adopting repository's root "
            "(`.` is the root itself). --json adds the template's location, the templates, skills, "
            "hooks, and tools that come with it, and what to do after installing. The files of a "
            "GitHub source are downloaded as one archive per repository; set GITHUB_TOKEN when the "
            "API rate limit is hit."
        ),
        epilog=_examples("skill-tools templates list", "skill-tools templates list --json"),
    )
    _add_runtime_arguments(parser)
    parser.add_argument("--json", action="store_true", help="write the templates as JSON")


def _add_resolution_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group(
        "settling files", "PATH is relative to the project root; the options are repeatable"
    )
    group.add_argument(
        "--theirs",
        action="append",
        default=[],
        metavar="PATH",
        help="discard your changes to this file and take the source's (the diff is shown)",
    )
    group.add_argument(
        "--theirs-all", action="store_true", help="like --theirs for every file in conflict"
    )
    group.add_argument(
        "--ours",
        action="append",
        default=[],
        metavar="PATH",
        help="keep your file this time; it conflicts again when the source's next changes. Also "
        "marks a file you have merged by hand",
    )
    group.add_argument(
        "--local",
        action="append",
        default=[],
        metavar="PATH",
        help="from now on the file is yours (also one you deleted): updates only mention changes. "
        "--theirs or --ours undoes it",
    )


_CONFLICT_HELP = (
    "A file changed both here and in the source is a conflict: it is left as it is, "
    "everything else is taken over, the differences are printed, and the exit code is 4. "
    "Settle it with the options below."
)


def _add_install_command(sub) -> None:
    parser = sub.add_parser(
        "install",
        help="copy a template into the project and record it, with the skills and hooks it "
        "comes with",
        description=(
            "Copy a template (and those it includes) into the project, record it in "
            f"{TEMPLATE_LOCK_NAME}, and print what to do next. Commit the lock with the files.\n\n"
            "It also takes over a template copied by hand: identical files are recorded, missing "
            "ones are added, and different ones are conflicts. Files meant to be rewritten "
            "(seeds) are kept when they exist. After moving an installed template's folder, "
            "install it with --to at the new place to move its record.\n\n"
            "The skills and hooks the template comes with, and what those skills need, are "
            "installed first (`needed by the template ...`); hooks are registered and run by "
            "themselves from then on. Parts already there stay as they are. For a tool, only the "
            "command that installs it is shown. When the template is installed but such a part "
            "is missing (a fresh clone, say), the same command adds the part and leaves the "
            "template's files alone.\n\n" + _CONFLICT_HELP
        ),
        epilog=_examples(
            "skill-tools templates install plans --dry-run",
            "skill-tools templates install plans --to docs/plans",
            "skill-tools templates install plans --theirs-all",
            "skill-tools templates install plans --no-deps",
        ),
    )
    _add_runtime_arguments(parser)
    _add_scope_arguments(parser)
    parser.add_argument("name", help="template name (see `templates list`)")
    parser.add_argument(
        "--to",
        metavar="DIR",
        help="destination relative to the project root (default: the template's own)",
    )
    parser.add_argument(
        "--no-deps",
        action="store_true",
        help="do not install the skills and hooks that come with the template; name them",
    )
    parser.add_argument(
        "--agent",
        help="register the hooks for these agents, comma-separated: "
        + ", ".join(AGENTS)
        + " (default: claude, which reads .claude/skills)",
    )
    _add_resolution_arguments(parser)
    parser.add_argument("--dry-run", action="store_true", help="show the changes without writing")


def _add_installed_command(sub) -> None:
    parser = sub.add_parser(
        "installed",
        help="list the templates recorded in the project",
        description=(
            f"Print `name<TAB>version<TAB>destination<TAB>notes` from {TEMPLATE_LOCK_NAME}, "
            "without reading the source; notes are unsettled conflicts and the template it was "
            "installed with. `skill-tools status` compares them with the source."
        ),
        epilog=_examples("skill-tools templates installed --json"),
    )
    _add_scope_arguments(parser)
    parser.add_argument("--json", action="store_true", help="write the records as JSON")


def _add_update_command(sub) -> None:
    parser = sub.add_parser(
        "update",
        help="take over the source's current version of installed templates",
        description=(
            "Update one template, or all of them, together with those they include, and print "
            "the CHANGELOG entries in between. Files you changed stay when the source did not "
            "change them; files the template does not know are never touched. A major version "
            "is held back, and only its migration steps are shown, unless --major is given. "
            "Skills and hooks that come with a template and are missing are named, not "
            "installed.\n\n" + _CONFLICT_HELP
        ),
        epilog=_examples(
            "skill-tools templates update --dry-run",
            "skill-tools templates update plans --major",
            "skill-tools templates update plans --theirs plans/guides/progress.md",
        ),
    )
    _add_runtime_arguments(parser)
    _add_scope_arguments(parser)
    parser.add_argument("name", nargs="?", help="template name (default: every template)")
    parser.add_argument("--to", metavar="DIR", help="which one, when installed at several places")
    parser.add_argument("--major", action="store_true", help="apply major versions too")
    _add_resolution_arguments(parser)
    parser.add_argument("--dry-run", action="store_true", help="show the changes without writing")


def _add_diff_command(sub) -> None:
    parser = sub.add_parser(
        "diff",
        help="show how the project's files differ from the source's current version",
        description=(
            "Unified diff from your files to the source's (changes nothing). Files that are "
            "yours (seeds and --local) are compared only when a PATH names them."
        ),
        epilog=_examples(
            "skill-tools templates diff plans",
            "skill-tools templates diff plans plans/guides plans/AGENTS.md",
        ),
    )
    _add_runtime_arguments(parser)
    _add_scope_arguments(parser)
    parser.add_argument("name", help="template name")
    parser.add_argument(
        "paths", nargs="*", metavar="PATH", help="only this file or folder, from the project root"
    )
    parser.add_argument("--to", metavar="DIR", help="which one, when installed at several places")


def _add_remove_command(sub) -> None:
    parser = sub.add_parser(
        "remove",
        help="delete a template's unchanged files and its record",
        description=(
            "Delete the files that are still as the template delivered them, and drop the record, "
            "together with the templates it includes. AGENTS.md, seeds, files you changed, and "
            "everything you wrote stay (`release` lines). So do the skills and hooks that came "
            "with it. The source is not read."
        ),
        epilog=_examples("skill-tools templates remove plans --dry-run"),
    )
    _add_scope_arguments(parser)
    parser.add_argument("name", help="template name")
    parser.add_argument("--to", metavar="DIR", help="which one, when installed at several places")
    parser.add_argument("--dry-run", action="store_true", help="show the changes without writing")


# -- arguments ----------------------------------------------------------------


def _project_path(value: str, option: str) -> str:
    """A path from the project root as the lock spells it (``\\`` and ``./`` are accepted)."""

    text = re.sub(r"^(\./)+", "", value.replace("\\", "/")).rstrip("/")
    if text in ("", "."):
        return "."
    try:
        return _safe_relative(text, option).as_posix()
    except InstallError as exc:
        raise ConfigError(f"{option} must be a path below the project root: {value!r}") from exc


def _destination(args: argparse.Namespace) -> str | None:
    return None if args.to is None else _project_path(args.to, "--to")


def _resolutions(args: argparse.Namespace) -> Resolutions:
    chosen = {
        name: frozenset(_project_path(path, f"--{name}") for path in getattr(args, name))
        for name in ("theirs", "ours", "local")
    }
    twice = (
        (chosen["theirs"] & chosen["ours"])
        | (chosen["theirs"] & chosen["local"])
        | (chosen["ours"] & chosen["local"])
    )
    if twice:
        raise ConfigError(
            f"give only one of --theirs, --ours, --local for {', '.join(sorted(twice))}"
        )
    return Resolutions(**chosen, theirs_all=args.theirs_all)


def _writable_scope(args: argparse.Namespace, cwd: Path) -> InstallScope:
    scope = resolve_scope(args, cwd)
    if is_home_or_ancestor(scope.root):
        raise ConfigError(
            f"templates are installed into a repository; {scope.root} is the home directory or "
            "one of its ancestors"
        )
    return scope


# -- output -------------------------------------------------------------------


def _tolerate_any_text() -> None:
    """Diffs and CHANGELOGs may hold characters that a piped Windows code page lacks.

    Without this, printing would fail after the files have been written.
    """

    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="replace")


def _print_difference(item: FileDifference) -> None:
    if item.note:
        print(f"({item.note})")
    print("\n".join(item.diff))


def _print_conflicts(conflicts: Iterable[FileDifference]) -> None:
    keys = []
    for item in conflicts:
        print(f"\nconflict: {item.path}")
        _print_difference(item)
        if item.key not in keys:
            keys.append(item.key)
    print(
        "\nThe files in conflict were left as they are. To settle one, run "
        "`skill-tools templates update <name>` with\n"
        "  --theirs PATH   discard your changes and take the source's file (--theirs-all: every "
        "conflict)\n"
        "  --ours PATH     keep yours this time, or mark it as merged by hand\n"
        "  --local PATH    keep it as your own file from now on\n"
        "Settle them before running a template's own checks: old and new files may not fit "
        "together."
    )
    for to, name in keys:
        print(f"  e.g. skill-tools templates update {name} --to {to} --theirs-all")


def _print_changes(result: TemplateChangeSet, *, dry_run: bool) -> int:
    _tolerate_any_text()
    for warning in dict.fromkeys(result.warnings):
        print(f"warning: {warning}", file=sys.stderr)
    if not result.actions:
        print("(no changes)")
    for verb, name, detail in result.actions:
        shown = f"would {verb}" if dry_run and verb not in PASSIVE_VERBS else verb
        print("\t".join((shown, name, detail)))
    for name, text in result.releases:
        print(f"\nchanges in {name}:\n\n{text}")
    for name, steps in result.held:
        print(f"\n{name} has a new major version; read these steps, then update with --major:\n")
        print(steps or "(its CHANGELOG has no migration steps)")
    for item in result.discarded:
        print(f"\n{'would discard' if dry_run else 'discarded'} your changes: {item.path}")
        _print_difference(item)
    if result.conflicts:
        _print_conflicts(result.conflicts)
    seeds = [detail for verb, _, detail in result.actions if verb in ("keep-seed", "seed-changed")]
    if seeds:
        print(
            "\nThese files are yours and were kept; take over what you need by hand "
            "(`skill-tools templates diff <name> PATH` shows the source's):"
        )
        print("\n".join(f"  {path}" for path in seeds))
    if any(verb == "new-seed" for verb, _, _ in result.actions):
        print(
            "\n`new-seed` files are new samples in the source that were not added; "
            "`--theirs PATH` adds one."
        )
    if result.changed and not dry_run:
        print(f"\nCommit {TEMPLATE_LOCK_NAME} together with the files.")
        if result.created_state:
            print("Add .skill-tools/ to .gitignore: it is this machine's working state.")
    return CONFLICT_EXIT_CODE if result.conflicts else 0


# -- commands -----------------------------------------------------------------


def _command_list_templates(args: argparse.Namespace, cwd: Path) -> int:
    source = create_source(_load_runtime_config(args, cwd))
    templates = load_template_catalog(source)
    if args.json:
        rows = [
            {
                **template_payload(item),
                "path": display_skill_path(item.directory.as_posix(), source.descriptor),
            }
            for item in templates
        ]
        print(json.dumps(rows, indent=2))
    elif not templates:
        print("(no templates)")
    else:
        for item in templates:
            print(
                "\t".join((item.name, item.version, item.install_to.as_posix(), item.description))
            )
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return 0


def _source_for(args: argparse.Namespace, cwd: Path, scope: InstallScope):
    """The scope's config and the source it names."""

    config = _load_runtime_config(args, cwd, scope=scope)
    ensure_outside_store(scope, config.store.path)
    return config, create_source(config)


def _finish(scope: InstallScope, result: TemplateChangeSet, *, dry_run: bool) -> int:
    code = _print_changes(result, dry_run=dry_run)
    if not dry_run:
        touch_scope(scope)
        record_template_changes(scope, result.operations)
    return code


def _command_install_template(args: argparse.Namespace, cwd: Path) -> int:
    """Install the template with the skills and hooks it comes with.

    Everything is planned and checked first. Then the skills, the hooks, and the template
    are written, each as its own transaction: a failure in between leaves the rest out, and
    the same command adds it later.
    """

    scope = _writable_scope(args, cwd)
    to, resolutions = _destination(args), _resolutions(args)
    config, source = _source_for(args, cwd, scope)
    with _project_install_lock(scope.root):
        recover_transaction(scope.root)
    catalog = load_template_catalog(source)
    by_name = {item.name: item for item in catalog}
    template = by_name.get(args.name)
    if template is None:
        raise CatalogError(f"no template in the catalog matches {args.name!r}")
    key = (template.install_to.as_posix() if to is None else to, template.name)
    roots = bundle_roots(config, by_name, with_includes(by_name, key))
    settles = bool(resolutions.paths) or resolutions.theirs_all
    installed = key in load_template_lock(scope.root)
    if installed and settles:
        roots = []  # stops below: settling files is up to `templates update`
    parts = plan_bundle(args, scope, config, source, roots)
    code = 0
    if installed and parts:
        print(
            f"note: the template {template.name} is already installed at {key[0]}; adding only "
            "what is missing",
            file=sys.stderr,
        )
        parts.show(dry_run=args.dry_run)
        if not args.dry_run:
            parts.apply(args, cwd)
            touch_scope(scope)
    else:

        def apply(*, dry_run: bool, upcoming=None) -> TemplateChangeSet:
            return apply_template_changes(
                scope.root,
                lambda planner: planner.install(args.name, to),
                source=source,
                catalog=catalog,
                resolutions=resolutions,
                dry_run=dry_run,
                upcoming=upcoming,
            )

        created_state = not manifest_path(scope.root).exists()
        result = None
        if args.dry_run or installed or parts:
            result = apply(dry_run=True, upcoming=parts.upcoming())
        parts.show(dry_run=args.dry_run)
        if not args.dry_run:
            if parts:
                parts.apply(args, cwd)
            result = apply(dry_run=False)
            result.created_state = result.changed and created_state
        code = _finish(scope, result, dry_run=args.dry_run)
        if template.after_install and not args.dry_run:
            print(f"\nnext: {template.after_install}")
    if args.no_deps:
        note_missing_bundle(scope, config, source, roots)
    elif not args.dry_run:
        parts.warn_setup()
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return code


def _command_installed_templates(args: argparse.Namespace, cwd: Path) -> int:
    scope = resolve_scope(args, cwd)
    entries = load_template_lock(scope.root)
    rows = []
    for key, entry in entries.items():
        parent = parent_key(entries, key)
        rows.append(
            {
                "name": entry["name"],
                "version": entry["version"],
                "installTo": entry["installTo"],
                "source": entry["source"],
                "parent": None if parent is None else {"name": parent[1], "installTo": parent[0]},
                "local": entry["local"],
                "conflicts": entry["conflicts"],
            }
        )
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    elif not rows:
        print("(no managed templates)")
    else:
        for row in rows:
            notes = [f"conflict: {', '.join(row['conflicts'])}"] if row["conflicts"] else []
            if row["parent"]:
                notes.append(f"with {row['parent']['name']}")
            print("\t".join((row["name"], row["version"], row["installTo"], "; ".join(notes))))
    touch_scope(scope)
    return 0


def _command_update_templates(args: argparse.Namespace, cwd: Path) -> int:
    scope = _writable_scope(args, cwd)
    to, resolutions = _destination(args), _resolutions(args)
    if args.name is None and to is not None:
        raise ConfigError("--to needs a template name")
    entries = load_template_lock(scope.root)
    if args.name is not None:
        select_entries(entries, args.name, to)  # fail before reading the source
    elif not entries:
        print("(no managed templates)")
        return 0
    config, source = _source_for(args, cwd, scope)
    catalog = load_template_catalog(source)

    def plan(planner) -> None:
        if args.name is None:
            selected: Sequence = list(planner.entries)
        else:
            selected = [select_entries(planner.entries, args.name, to)]
        planner.update(selected, major=args.major)

    result = apply_template_changes(
        scope.root,
        plan,
        source=source,
        catalog=catalog,
        resolutions=resolutions,
        dry_run=args.dry_run,
    )
    code = _finish(scope, result, dry_run=args.dry_run)
    by_name = {item.name: item for item in catalog}
    if args.name is None:
        keys = list(load_template_lock(scope.root))
    else:
        keys = with_includes(by_name, select_entries(entries, args.name, to))
    note_missing_bundle(scope, config, source, bundle_roots(config, by_name, keys))
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return code


def _command_diff_template(args: argparse.Namespace, cwd: Path) -> int:
    scope = resolve_scope(args, cwd)
    paths = [_project_path(path, "PATH") for path in args.paths]
    entries = load_template_lock(scope.root)
    entry = entries[select_entries(entries, args.name, _destination(args))]
    source = create_source(_load_runtime_config(args, cwd, scope=scope))
    template = next(
        (item for item in load_template_catalog(source) if item.name == args.name), None
    )
    if template is None:
        raise CatalogError(f"template {args.name} is no longer in the source")
    shown, skipped = template_differences(scope.root, entry, template, source, paths)
    _tolerate_any_text()
    for item in shown:
        if not item.diff[0].startswith("---"):
            print(item.path)
        _print_difference(item)
    if not shown:
        print("(no differences)")
    if skipped:
        print(
            f"note: {len(skipped)} file(s) of your own differ too; name one to compare it: "
            f"{', '.join(skipped)}",
            file=sys.stderr,
        )
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return 0


def _command_remove_template(args: argparse.Namespace, cwd: Path) -> int:
    scope = resolve_scope(args, cwd)
    to = _destination(args)
    result = apply_template_changes(
        scope.root,
        lambda planner: planner.remove(select_entries(planner.entries, args.name, to)),
        dry_run=args.dry_run,
    )
    code = _finish(scope, result, dry_run=args.dry_run)
    manifest = load_project_manifest(scope.root)
    if manifest["entries"] or manifest["hooks"]:
        print(
            "note: skills and hooks that came with the template stay; remove them with "
            "`skill-tools skills remove` / `hooks remove`",
            file=sys.stderr,
        )
    return code


TEMPLATES_COMMANDS = {
    "list": _command_list_templates,
    "install": _command_install_template,
    "installed": _command_installed_templates,
    "update": _command_update_templates,
    "diff": _command_diff_template,
    "remove": _command_remove_template,
}
