"""`notes list|show`: read the repo notes in the source, whether or not they are installed."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ..catalog import discover_catalog, select_records
from ..config import create_source
from ..models import ConfigError, SkillRecord
from ..repo_identity import normalize_repo_id
from ..repo_notes import NOTES_DIRECTORY, note_owner, note_selection
from ..source import display_skill_path
from .arguments import _add_runtime_arguments, _examples, _load_runtime_config, _source_description
from .templates_cmd import _tolerate_any_text

_COLUMNS = ("skill", "from", "files", "bytes", "path")


@dataclass(frozen=True)
class NoteFolder:
    """The notes of one repository about one skill."""

    record: SkillRecord
    owner: str
    files: tuple[PurePosixPath, ...]
    """Relative to the skill's directory, ``README.md`` first."""

    @property
    def directory(self) -> PurePosixPath:
        return self.record.directory / NOTES_DIRECTORY / self.owner


def _add_notes_command(commands) -> None:
    parser = commands.add_parser(
        "notes",
        help="list and read what single repositories noted about a skill",
        description=(
            "Repo notes are Markdown files in a skill's repo-notes/<repo_id>/ in the source: what "
            "one repository found out while using the skill. These commands read the source, so "
            "they work for every repository's notes, whatever is installed here and however "
            "(--mode link, --global). They write nothing: a note is written in the installed "
            "skill's repo-notes/<repo_id>/ and handed back with `skills upstream`. When a note is "
            "worth writing: docs/repo-notes.md. Experimental."
        ),
    )
    sub = parser.add_subparsers(dest="notes_command", required=True, metavar="<notes command>")

    listing = sub.add_parser(
        "list",
        help="list the repo notes in the source",
        description=(
            "One row per skill and repository. Columns: skill, from (the repo_id), files, bytes, "
            "path (the folder in the source). SKILL is a skill name, canonical ID, or source "
            "path. --from keeps the notes of one repository; `--from .` is the repository of the "
            "current directory (exit 2 when it has no repo_id)."
        ),
        epilog=_examples(
            "skill-tools notes list",
            "skill-tools notes list alpha",
            "skill-tools notes list --from . --json",
        ),
    )
    listing.add_argument("skill", nargs="?", help="only the notes about this skill")
    _add_from_argument(listing, "only the notes of this repository")
    listing.add_argument("--json", action="store_true", help="write the list as JSON")
    _add_runtime_arguments(listing, index_path=False)

    show = sub.add_parser(
        "show",
        help="print one repository's notes about a skill",
        description=(
            "Print every note of one repository about SKILL, README.md first, each below a line "
            "`==> <its place in the source> <==`. Without --from it is the repository of the "
            "current directory (exit 2 when it has no repo_id). Having no notes is not an error: "
            "stdout stays empty, and stderr says so and names the repositories that have some. "
            "Notes of another repository are an example, not a rule: its versions and limits may "
            "differ from yours."
        ),
        epilog=_examples(
            "skill-tools notes show alpha", "skill-tools notes show alpha --from owner/repo"
        ),
    )
    show.add_argument("skill", help="skill name, canonical ID, or source path")
    _add_from_argument(show, "the repository whose notes to print (default: `.`)")
    _add_runtime_arguments(show, index_path=False)


def _add_from_argument(parser: argparse.ArgumentParser, text: str) -> None:
    parser.add_argument(
        "--from",
        dest="owner",
        metavar="REPO_ID",
        help=f"{text} (owner/repo; `.` is the current one)",
    )


def _owner(value: str, config, cwd: Path) -> str:
    """The ``repo_id`` that ``--from`` names, by the rule that decides which notes are installed."""

    if value != ".":
        return normalize_repo_id(value)
    selection = note_selection(config, cwd)
    if selection.own is None:
        raise ConfigError(
            f"the repo_id of this repository is not known: {selection.reason}. "
            "Pass --from owner/repo (`skill-tools notes list` shows whose notes there are)"
        )
    return selection.own


def _folders(records: Iterable[SkillRecord]) -> list[NoteFolder]:
    found: list[NoteFolder] = []
    for record in records:
        by_owner: dict[str, list[PurePosixPath]] = {}
        for path in record.bundle.notes:
            owner = note_owner(path)
            if owner is not None:
                by_owner.setdefault(owner, []).append(path)
        for owner, paths in sorted(by_owner.items()):
            files = sorted(paths, key=lambda path: (path.name.lower() != "readme.md", path.name))
            found.append(NoteFolder(record, owner, tuple(files)))
    return found


def _records(source, selectors: Sequence[str]) -> tuple[SkillRecord, ...]:
    records = discover_catalog(source)
    if not selectors:
        return records
    return select_records(records, selectors, source_descriptor=source.descriptor, source=source)


def _command_notes_list(args: argparse.Namespace, cwd: Path) -> int:
    config = _load_runtime_config(args, cwd)
    owner = None if args.owner is None else _owner(args.owner, config, cwd)
    source = create_source(config)
    items = []
    for folder in _folders(_records(source, [] if args.skill is None else [args.skill])):
        if owner is not None and folder.owner != owner:
            continue
        files = [
            {
                "name": path.name,
                "bytes": len(source.read_file(folder.record.directory / path)),
            }
            for path in folder.files
        ]
        items.append(
            {
                "skill": folder.record.name,
                "canonicalId": folder.record.canonical_id,
                "from": folder.owner,
                "bytes": sum(item["bytes"] for item in files),
                "path": display_skill_path(folder.directory.as_posix(), source.descriptor),
                "files": files,
            }
        )
    print(f"source: {_source_description(source)}", file=sys.stderr)
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return 0
    if not items:
        print("(no repo notes)")
        return 0
    rows = [_COLUMNS] + [
        (item["skill"], item["from"], str(len(item["files"])), str(item["bytes"]), item["path"])
        for item in items
    ]
    widths = [max(len(row[index]) for row in rows) for index in range(len(_COLUMNS) - 1)]
    for row in rows:
        cells = [cell.ljust(width) for cell, width in zip(row, widths, strict=False)]
        print("  ".join([*cells, row[-1]]))
    return 0


def _command_notes_show(args: argparse.Namespace, cwd: Path) -> int:
    config = _load_runtime_config(args, cwd)
    owner = _owner("." if args.owner is None else args.owner, config, cwd)
    source = create_source(config)
    [record] = _records(source, [args.skill])
    folders = _folders([record])
    folder = next((item for item in folders if item.owner == owner), None)
    if folder is None:
        others = ", ".join(item.owner for item in folders) or "none"
        print(
            f"note: {record.name} has no repo notes of {owner} (repositories with notes: {others})",
            file=sys.stderr,
        )
        return 0
    _tolerate_any_text()
    for index, relative in enumerate(folder.files):
        path = record.directory / relative
        text = source.read_file(path).decode("utf-8-sig", errors="replace")
        separator = "\n" if index else ""
        print(f"{separator}==> {display_skill_path(path.as_posix(), source.descriptor)} <==")
        print(text.rstrip("\n"))
    return 0


NOTES_COMMANDS = {"list": _command_notes_list, "show": _command_notes_show}
