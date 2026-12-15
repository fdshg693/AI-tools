"""`fb list` / `fb resolve`: read and close the feedback files `--fb` saved."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from ..config import create_source
from ..feedback import resolve_fb_root
from ..feedback.records import (
    RESOLUTIONS,
    STATUS_OPEN,
    FbRecord,
    iter_records,
    locate,
    read_record,
    resolve_record,
)
from ..feedback.versions import SourceVersions
from ..models import ConfigError, SkillToolsError
from .arguments import _add_runtime_arguments, _load_runtime_config

_COLUMNS = ("created", "kind", "target", "version", "current", "status", "title", "path")


def _add_fb_command(commands) -> None:
    parser = commands.add_parser(
        "fb",
        help="list saved feedback and mark it resolved (save it with `skill-tools --fb`)",
        description=(
            "Read the feedback files `skill-tools --fb NAME` saved. `fb list` shows open "
            "feedback with the version it was written against and the source's version now; "
            "`fb resolve` records how a feedback item was handled."
        ),
    )
    sub = parser.add_subparsers(dest="fb_command", required=True, metavar="<fb command>")

    listing = sub.add_parser("list", help="list feedback, open items newest first")
    listing.add_argument("name", nargs="?", help="only this target (folder name or target id)")
    listing.add_argument("--fb-kind", choices=("skill", "tool", "workflow"), default=None)
    listing.add_argument("--since", metavar="YYYY-MM-DD", help="only feedback from this UTC day on")
    listing.add_argument("--all", action="store_true", help="include resolved feedback")
    listing.add_argument("--json", action="store_true", help="write the list as JSON")
    _add_runtime_arguments(listing, index_path=False)

    resolve = sub.add_parser("resolve", help="mark feedback files as resolved")
    resolve.add_argument("paths", nargs="+", metavar="path", help="feedback files to resolve")
    resolve.add_argument("--as", dest="resolution", choices=RESOLUTIONS, required=True)
    resolve.add_argument(
        "--fixed-in", default=None, help="version that fixed it (needed with --as fixed)"
    )
    resolve.add_argument("--note", default=None, help="short note on how it was handled")
    _add_runtime_arguments(resolve, index_path=False)


def _command_fb(args: argparse.Namespace, cwd: Path) -> int:
    if args.fb_command == "list":
        return _command_fb_list(args, cwd)
    return _command_fb_resolve(args, cwd)


def _since(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ConfigError(f"--since must be YYYY-MM-DD: {value!r}") from None


def _source_versions(config) -> SourceVersions:
    try:
        return SourceVersions(create_source(config))
    except (SkillToolsError, OSError) as exc:
        print(
            f"warning: source is unreadable, current versions are left blank: {exc}",
            file=sys.stderr,
        )
        return SourceVersions(None)


def _command_fb_list(args: argparse.Namespace, cwd: Path) -> int:
    since = _since(args.since)
    config = _load_runtime_config(args, cwd)
    records: list[FbRecord] = []
    for record in iter_records(resolve_fb_root(config), args.fb_kind):
        if args.name and args.name not in {record.folder, record.target}:
            continue
        if not args.all and record.status != STATUS_OPEN:
            continue
        if since and record.created[:10] < since:
            continue
        records.append(record)
    records.sort(key=lambda item: (item.created, item.path.name), reverse=True)
    versions = _source_versions(config) if records else SourceVersions(None)
    for record in records:
        if record.kind != "workflow":
            record.current_version = versions.version(record.kind, record.target) or (
                versions.version(record.kind, record.folder)
            )
    if args.json:
        print(json.dumps([record.to_json() for record in records], ensure_ascii=False, indent=2))
        return 0
    if not records:
        print("(no feedback)")
        return 0
    rows = [_COLUMNS] + [_row(record) for record in records]
    widths = [max(len(row[index]) for row in rows) for index in range(len(_COLUMNS) - 1)]
    for row in rows:
        cells = [cell.ljust(width) for cell, width in zip(row, widths)]
        print("  ".join(cells + [row[-1]]))
    return 0


def _row(record: FbRecord) -> tuple[str, ...]:
    version = record.version or "-"
    current = record.current_version or "-"
    if record.version and record.current_version and record.version != record.current_version:
        current += " *"
    status = record.status
    resolution = record.frontmatter.get("resolution")
    if resolution:
        status = f"{status}:{resolution}"
    return (
        record.created or "-",
        record.kind,
        record.target,
        version,
        current,
        status,
        str(record.frontmatter.get("title") or ""),
        str(record.path),
    )


def _command_fb_resolve(args: argparse.Namespace, cwd: Path) -> int:
    if args.resolution == "fixed" and not (args.fixed_in or "").strip():
        raise ConfigError("--as fixed needs --fixed-in <version>")
    config = _load_runtime_config(args, cwd)
    root = resolve_fb_root(config)
    located = [locate(root, raw, cwd) for raw in args.paths]
    now = datetime.now(timezone.utc)
    for path, kind, folder in located:
        try:
            record = read_record(path, kind, folder)
        except (OSError, UnicodeDecodeError) as exc:
            raise SkillToolsError(f"could not read feedback file {path}: {exc}") from exc
        resolve_record(
            record,
            resolution=args.resolution,
            fixed_in=(args.fixed_in or "").strip() or None,
            note=args.note,
            now=now,
        )
        print(path)
    return 0
