"""`projects report`: install counts per skill, hook, or template on this machine.

How many scopes manage each ID now, how many hold an unmanaged copy of it, and
how often it was installed / removed / updated, from the projects ledger, the
manifests and ``events.jsonl``. It is an install count, not a usage count:
whether a skill is invoked is never tracked. The definitions live in
``skill_tools.projects.report``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..catalog import discover_catalog
from ..config import create_source
from ..hooks.catalog import filter_hooks, load_hook_catalog
from ..models import ConfigError
from ..projects.events import read_events_lenient
from ..projects.report import (
    KINDS,
    SORT_KEYS,
    CurrentCounts,
    build_report,
    count_current,
    parse_since,
    report_payload,
    sort_rows,
    unmanaged_ids,
)
from ..templates.catalog import load_template_catalog
from .arguments import _examples, _add_runtime_arguments, _load_runtime_config, _source_description
from .skills_adopt import _UnmanagedScanner


def _add_report_command(subcommands) -> None:
    parser = subcommands.add_parser(
        "report",
        help="count installs per skill, hook, or template on this machine: a rough popularity indicator",
        description=(
            "Count, per skill, hook, or template, the scopes that manage it now, the scopes "
            "holding an unmanaged copy (skills only), and the install/remove/update events, "
            "from the projects ledger. "
            "This counts installs, not invocations, and covers this machine only. Changes "
            "nothing.\n\n"
            "TSV columns: id, current, project, global, unmanaged, installs, removes, updates, "
            "catalog; --json has no paths. --offline reads no source, so the catalog and "
            "unmanaged columns are `-`. --config / --source ... only choose the catalog used "
            "to list items that are not installed anywhere. Definitions: docs/projects.md."
        ),
        epilog=_examples(
            "skill-tools projects report",
            "skill-tools projects report --kind hook --since 2026-01-01 --json",
            "skill-tools projects report --kind template",
        ),
    )
    _add_runtime_arguments(parser, index_path=False)
    parser.add_argument("--json", action="store_true", help="write the counts as JSON (no paths)")
    parser.add_argument(
        "--kind", choices=KINDS, default="skill", help="count skills (default), hooks, or templates"
    )
    parser.add_argument(
        "--since",
        metavar="YYYY-MM-DD",
        help="count only events from this day on (current counts are always now)",
    )
    parser.add_argument(
        "--sort",
        choices=SORT_KEYS,
        default="current",
        help="current: installed now (default); total: install events; name: by ID",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="read only the ledger, manifests and events: no catalog, no unmanaged copies",
    )


def _catalog_ids(args: argparse.Namespace, cwd: Path, kind: str) -> list[str]:
    """The IDs the source publishes; ``--config`` / ``--source`` only choose this catalog."""

    config = _load_runtime_config(args, cwd)
    source = create_source(config)
    print(f"source: {_source_description(source)}", file=sys.stderr)
    if kind == "hook":
        return [hook.id for hook in filter_hooks(load_hook_catalog(source))]
    if kind == "template":
        return [template.name for template in load_template_catalog(source)]
    return [record.canonical_id for record in discover_catalog(source)]


def _unmanaged_counts(cwd: Path, current: CurrentCounts) -> dict[str, int]:
    """Scopes per canonical ID holding an unmanaged copy; each scope reads its own config."""

    scanner = _UnmanagedScanner(argparse.Namespace(offline=False), cwd)
    counts: dict[str, int] = {}
    failed: list[str] = []
    for item in current.usable:
        report = scanner.fleet_item(item)
        if report.status != "ok":
            failed.append(f"{item.label}: {report.detail or report.status}")
            continue
        for identifier in unmanaged_ids(report.skills):
            counts[identifier] = counts.get(identifier, 0) + 1
    if failed:
        print(
            f"warning: unmanaged copies were not counted in {len(failed)} scope(s)",
            file=sys.stderr,
        )
        for line in failed:
            print(f"  {line}", file=sys.stderr)
    return counts


def _command_report(args: argparse.Namespace, cwd: Path) -> int:
    try:
        since = None if args.since is None else parse_since(args.since)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc
    current = count_current(args.kind)
    events, skipped_events = read_events_lenient()
    catalog = unmanaged = None
    if not args.offline:
        catalog = _catalog_ids(args, cwd, args.kind)
        if args.kind == "skill":
            unmanaged = _unmanaged_counts(cwd, current)
    rows = sort_rows(
        build_report(args.kind, current, events, since=since, unmanaged=unmanaged, catalog=catalog),
        args.sort,
    )
    message = current.skipped_message()
    if message:
        print(message, file=sys.stderr)
    if skipped_events:
        print(
            f"warning: {skipped_events} unreadable line(s) in events.jsonl were skipped",
            file=sys.stderr,
        )
    if args.json:
        payload = report_payload(
            args.kind,
            rows,
            since=args.since,
            offline=args.offline,
            skipped_scopes=sum(current.skipped.values()),
            skipped_events=skipped_events,
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print(f"(no {args.kind}s recorded)")
        return 0
    print("id\tcurrent\tproject\tglobal\tunmanaged\tinstalls\tremoves\tupdates\tcatalog")
    for row in rows:
        unmanaged_cell = "-" if row.unmanaged is None else str(row.unmanaged)
        catalog_cell = "-" if row.in_catalog is None else ("yes" if row.in_catalog else "no")
        print(
            f"{row.id}\t{row.current}\t{row.project}\t{row.global_}\t{unmanaged_cell}\t"
            f"{row.installs}\t{row.removes}\t{row.updates}\t{catalog_cell}"
        )
    return 0
