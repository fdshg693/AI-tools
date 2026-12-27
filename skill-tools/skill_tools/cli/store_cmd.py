"""`store list|update|gc`: the shared skill store that link installs point at.

The store belongs to no project, so these commands take no `--project-dir` or
`--global`; they read `store.path` from the config (global config, then the
current directory's skill-tools.yaml, or `--config`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..catalog import discover_catalog
from ..config import create_source
from ..install.manifest_entries import bundle_file_hashes
from ..install.note_guard import PASS_FORCE, refuse_unsaved_notes
from ..install.store import Store
from ..install.store_keys import entry_relative_path
from ..models import InstallError
from ..source import display_skill_path
from .arguments import (
    _examples,
    _add_runtime_arguments,
    _entry_matches_source,
    _load_runtime_config,
    describe_source,
)
from .recording import record_store_updates
from .skills_common import _select_managed_entries
from .skills_update import print_skill_changes
from .templates_cmd import _tolerate_any_text


def _add_store_command(commands) -> None:
    store = commands.add_parser(
        "store",
        help="inspect and maintain the shared skill store used by --mode link",
        description=(
            "The store holds one shared copy of each skill installed with --mode link and "
            "records which project paths link to it (referrers). Store commands choose the "
            "config with --config / --source ...; they take no --project-dir or --global, as "
            "the store belongs to no project. How link mode works: docs/link-mode-and-store.md."
        ),
    )
    subcommands = store.add_subparsers(
        dest="store_command", required=True, metavar="<store command>"
    )

    list_command = subcommands.add_parser(
        "list",
        help="list store entries with the number of recorded links",
        description=(
            "Print `store_path<TAB>canonical_id<TAB>links<TAB>source`; links is the number of "
            "recorded referrers (not checked against the disk). The store location goes to "
            "stderr."
        ),
        epilog=_examples("skill-tools store list", "skill-tools store list --json"),
    )
    _add_runtime_arguments(list_command, index_path=False)
    list_command.add_argument("--json", action="store_true", help="write store entries as JSON")

    update = subcommands.add_parser(
        "update",
        help="refresh store entries from the configured source (every linked project follows)",
        description=(
            "Update store entries from the configured source without going through a project; "
            "every project linked to an entry sees the change. Select by canonical ID, skill "
            "name, or store path; none means every entry. An entry from another source exits "
            "4 when selected and is skipped with a warning otherwise. An entry edited by hand "
            "stops as drift, and so does a file in its repo-notes/ that is only there; --force "
            "replaces it. Below each entry come the files that changed "
            "and the CHANGELOG in between, as in `skills update`."
        ),
        epilog=_examples("skill-tools store update --dry-run"),
    )
    _add_runtime_arguments(update, index_path=False)
    update.add_argument(
        "skills", nargs="*", help="canonical skill IDs, bundle names, or store paths"
    )
    update.add_argument("--dry-run", action="store_true", help="show entries without copying")
    update.add_argument(
        "--force", action="store_true", help="replace store entries whose files were edited"
    )

    gc = subcommands.add_parser(
        "gc",
        help="remove store entries that no project links to",
        description=(
            "Drop referrer records whose project path no longer links to the entry, then "
            "delete entries with no referrer left. Records younger than one hour whose path "
            "does not exist yet are kept (the link may be about to be created). A drifted "
            "entry, or one whose repo-notes/ holds a file that is only there, stops the run instead "
            "of being deleted."
        ),
        epilog=_examples("skill-tools store gc --dry-run"),
    )
    _add_runtime_arguments(gc, index_path=False)
    gc.add_argument("--dry-run", action="store_true", help="show entries without removing")


def _store(args: argparse.Namespace, cwd: Path) -> tuple[Store, object]:
    config = _load_runtime_config(args, cwd)
    print(f"store: {config.store.path}", file=sys.stderr)
    return Store.from_config(config), config


def _command_store_list(args: argparse.Namespace, cwd: Path) -> int:
    store, _ = _store(args, cwd)
    entries = store.list_entries()
    if args.json:
        payload = [
            {
                "storePath": item.store_path,
                "path": str(item.path),
                "canonicalId": item.canonical_id,
                "bundleName": item.entry["bundleName"],
                "source": item.entry["source"],
                "referrers": [
                    {"projectRoot": str(ref.project_root), "installPath": ref.install_path}
                    for ref in item.referrers
                ],
            }
            for item in entries
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif not entries:
        print("(no store entries)")
    else:
        print("store_path\tcanonical_id\tlinks\tsource")
        for item in entries:
            print(
                f"{item.store_path}\t{item.canonical_id}\t{len(item.referrers)}"
                f"\t{describe_source(item.entry['source'])}"
            )
    return 0


def _command_store_update(args: argparse.Namespace, cwd: Path) -> int:
    store, config = _store(args, cwd)
    entries = [item.entry for item in store.list_entries()]
    selected = _select_managed_entries(entries, args.skills)
    if not selected:
        print("(no store entries)")
        return 0
    source = create_source(config)
    matching = [entry for entry in selected if _entry_matches_source(entry, source, store.root)]
    for entry in selected:
        if entry in matching:
            continue
        if args.skills:
            raise InstallError(
                f"configured source does not match store entry {entry['installPath']}; "
                "refusing an implicit source switch"
            )
        print(
            f"warning: {entry['installPath']} comes from another source; not updating it",
            file=sys.stderr,
        )
    if not matching:
        return 0
    records = {record.canonical_id: record for record in discover_catalog(source)}
    counts = {item.store_path.casefold(): len(item.referrers) for item in store.list_entries()}
    bundles = []
    shown_releases: set[tuple] = set()
    _tolerate_any_text()
    for entry in matching:
        record = records.get(entry["canonicalId"])
        if record is None:
            print(
                f"warning: {entry['canonicalId']} is no longer in the catalog; keeping "
                f"store entry {entry['installPath']}",
                file=sys.stderr,
            )
            continue
        if entry_relative_path(source.descriptor, record.bundle).casefold() != (
            entry["installPath"].casefold()
        ):
            print(
                f"warning: {entry['installPath']} no longer matches the source's bundle; "
                "not updating it",
                file=sys.stderr,
            )
            continue
        hashes = bundle_file_hashes(source, record.bundle)
        if not args.force:
            directory = store.root.joinpath(*entry["installPath"].split("/"))
            refuse_unsaved_notes(directory, entry["files"], hashes, discard=PASS_FORCE)
        bundles.append(record.bundle)
        action = "would update" if args.dry_run else "update"
        shared = counts.get(entry["installPath"].casefold(), 0)
        suffix = " (force: store entry contents may be replaced)" if args.force else ""
        path = display_skill_path(entry["canonicalId"], source.descriptor)
        print(f"{action}\t{entry['installPath']}\t{path}\t({shared} link(s)){suffix}")
        print_skill_changes(
            source, record.bundle, entry["files"], hashes, entry.get("version"), shown_releases
        )
    if bundles and not args.dry_run:
        before = {entry["canonicalId"]: entry.get("files") for entry in matching}
        refreshed = store.ensure(source, tuple(bundles), refresh=True, force=args.force)
        # Every selected entry is re-copied; only those whose files changed are updates.
        versions = {bundle.canonical_id: bundle.version for bundle in bundles}
        record_store_updates(
            {
                item.canonical_id: versions.get(item.canonical_id)
                for item in refreshed
                if item.entry.get("files") != before.get(item.canonical_id)
            },
            source.descriptor,
        )
    return 0


def _command_store_gc(args: argparse.Namespace, cwd: Path) -> int:
    store, _ = _store(args, cwd)
    result = store.collect_garbage(dry_run=args.dry_run)
    prefix = "would " if args.dry_run else ""
    for referrer in result.pruned_referrers:
        print(f"{prefix}forget\t{referrer.link}\t(no link to {referrer.store_path})")
    for item in result.removed:
        print(f"{prefix}remove\t{item.store_path}\t{item.canonical_id}")
    if not result.removed and not result.pruned_referrers:
        print("(nothing to collect)")
    return 0


STORE_COMMANDS = {
    "list": _command_store_list,
    "update": _command_store_update,
    "gc": _command_store_gc,
}
