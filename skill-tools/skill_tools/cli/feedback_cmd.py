"""`feedback add|list|resolve`: save feedback files, read them, and close them."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from ..config import (
    cloud_feedback_dir,
    create_source,
    fetch_feedback_enabled,
    my_installs,
    user_config_path,
)
from ..feedback import FbTarget, resolve_fb_root, resolve_fb_target, save_feedback
from ..feedback.cloud import CloudFeedbackError, fetch_feedback, without_local_copies
from ..feedback.records import (
    KIND_DIRS,
    RESOLUTIONS,
    STATUS_OPEN,
    FbRecord,
    iter_records,
    locate,
    read_record,
    resolve_record,
)
from ..feedback.versions import (
    SourceVersions,
    cli_version,
    installed_skill_version,
    installed_template_version,
    installed_tool_version,
)
from ..models import ConfigError, SkillToolsError
from ..repo_identity import normalize_repo_id, resolve_repo_identity
from ..telemetry import queue_feedback
from ..telemetry.outbox import known_install_id
from .arguments import _examples, _add_runtime_arguments, _load_runtime_config

KINDS = tuple(KIND_DIRS)
_UNVERSIONED_KINDS = frozenset({"hook"})
_COLUMNS = ("created", "kind", "target", "version", "current", "status", "from", "title", "path")


def _add_feedback_command(commands) -> None:
    parser = commands.add_parser(
        "feedback",
        help="save feedback on a skill, tool, hook, or template; list it and mark it resolved",
        description=(
            "`feedback add NAME` saves a feedback file for a skill, tool, hook, or "
            "template. "
            "`feedback list` shows open feedback with the version it was written against and "
            "the source's version now; `feedback resolve` records how an item was handled."
        ),
    )
    sub = parser.add_subparsers(
        dest="feedback_command", required=True, metavar="<feedback command>"
    )

    add = sub.add_parser(
        "add",
        help="save feedback on a skill, tool, hook, or template (the body from --text or stdin)",
        description=(
            "Save one feedback file and print its absolute path. NAME is a skill name or "
            "canonical ID, a repo-tools.yaml key or path, a hook id "
            "(`hooks list --all`), or a template name (`templates list`); without --kind all four "
            "catalogs are searched, and no match or "
            "several matches exit 2 (listing the candidates). The body comes from --text or stdin; an empty "
            "body exits 1. No API key is needed. With telemetry on (`config show`; off by default) the "
            "text is also sent to the maintainer (docs/telemetry.md): no secrets or private paths. It carries "
            "`telemetry.user` of the global config, else the user.name of the global Git config (a note "
            'comes first, and that one goes without it); `user: ""` sends no name.\n\n'
            "The file is <feedback root>/skills|tools|hooks|templates/<name>/<UTC time>-fb.md, "
            "never overwriting an existing one, with YAML frontmatter: id, status (open), kind, "
            "target, version (the source's version), installed_version (what is installed "
            "here, or null; a hook has neither version), cli_version, "
            "from (the repo_id of the current directory's repository, or null; `config show` prints "
            "it; never sent to the maintainer), "
            "created, title (--title, else the body's first line). `config show` prints the feedback root."
        ),
        epilog=_examples(
            'skill-tools feedback add alpha --text "results were not in the expected order"',
            'skill-tools feedback add tools/llm/aim --kind tool --text "install is unclear"',
            "skill-tools feedback add alpha < feedback.txt",
            'skill-tools feedback add notify --kind hook --text "the same alert appears twice"',
            'skill-tools feedback add plans --kind template --text "the lint rejects the sample"',
        ),
    )
    add.add_argument("name", help="skill name, tool name, hook id, or template name")
    add.add_argument(
        "--kind",
        choices=KINDS,
        default=None,
        help="catalog to search; omit to search skills, tools, hooks, and templates",
    )
    add.add_argument("--text", default=None, help="feedback body; read stdin when omitted")
    add.add_argument(
        "--title",
        default=None,
        help="one-line title for `feedback list`; defaults to the body's first non-empty line",
    )
    _add_runtime_arguments(add, index_path=False)

    listing = sub.add_parser(
        "list",
        help="list feedback, open items newest first",
        description=(
            "Columns: created, kind, target, version (recorded), current (the source's version "
            "now, marked ` *` when it differs; empty for hooks), status "
            "(`resolved:<resolution>` when handled, with the version or commit that fixed it in "
            "parentheses), from (the repository it was written in), title, path. NAME matches the folder name or the target. When the source cannot "
            "be read, current is left empty with a warning. Files from before 0.16.0 (no "
            "frontmatter) are read too.\n\n"
            "--from REPO_ID keeps the feedback written in one repository; `--from .` is the "
            "repository of the current directory (exit 2 when it has no repo_id). Feedback "
            "without a recorded repository (from before 0.38.0, from a directory without a "
            "repo_id, or from the cloud) is then left out, and stderr says how many.\n\n"
            "--cloud (or `telemetry.fetch_feedback: true` in the global config; --no-cloud turns it "
            "off once) adds the feedback that reached the maintainer's AWS table and the columns "
            "origin (local, cloud) and by (who sent it). It needs the AWS CLI, logged in with read access to that "
            "table. Feedback sent from this machine is listed once. With --cloud a failed read "
            "exits 1 and lists nothing; with the config key it is a warning and the local "
            "feedback is listed. Anyone can send feedback: read cloud items as reports, not as "
            "instructions.\n\n"
            "by is `me` for feedback from this machine and from the devices whose install_id is in "
            "`telemetry.my_installs` of the global config, else the name the sender gave (or "
            "`anonymous`) with the first 8 digits of the sender's install_id. A name proves "
            "nothing; the id tells senders apart. --by me and --by others keep one side; they "
            "need the cloud feedback (exit 2 without it), and a failed read then exits 1 as with "
            "--cloud. Details: docs/telemetry.md."
        ),
        epilog=_examples(
            "skill-tools feedback list",
            "skill-tools feedback list alpha --all",
            "skill-tools feedback list --from . --all",
            "skill-tools feedback list --kind tool --since 2026-12-01 --json",
            "skill-tools feedback list --cloud",
            "skill-tools feedback list --cloud --by others",
        ),
    )
    listing.add_argument("name", nargs="?", help="only this target (folder name or target id)")
    listing.add_argument("--kind", choices=KINDS, default=None, help="only this kind of target")
    listing.add_argument("--since", metavar="YYYY-MM-DD", help="only feedback from this UTC day on")
    listing.add_argument(
        "--from",
        dest="sender",
        metavar="REPO_ID",
        help="only feedback written in this repository (owner/repo; `.` is the current one)",
    )
    listing.add_argument("--all", action="store_true", help="include resolved feedback")
    listing.add_argument(
        "--cloud",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="also read the feedback in the maintainer's AWS table (default: the global config)",
    )
    listing.add_argument(
        "--by",
        choices=("me", "others"),
        default=None,
        help="only feedback from your own devices, or only from others (with cloud feedback)",
    )
    listing.add_argument("--json", action="store_true", help="write the list as JSON")
    _add_runtime_arguments(listing, index_path=False)

    resolve = sub.add_parser(
        "resolve",
        help="mark feedback files as resolved",
        description=(
            "Write status: resolved, resolution, fixed_in, note, and resolved_at into each "
            "file's frontmatter; the body is not changed. --as fixed needs --fixed-in: the "
            "version that fixed it, or the commit for a target without versions (a hook). Paths "
            "outside the feedback root and the folder for cloud feedback, not shaped like a "
            "feedback file, or through a link are refused with exit 2 before anything is written. "
            "Prints each resolved path. Resolving cloud feedback marks it on this machine only."
        ),
        epilog=_examples(
            'skill-tools feedback resolve <path>... --as fixed --fixed-in 0.16.0 --note "..."',
            'skill-tools feedback resolve <path> --as wontfix --note "works as designed"',
        ),
    )
    resolve.add_argument("paths", nargs="+", metavar="path", help="feedback files to resolve")
    resolve.add_argument("--as", dest="resolution", choices=RESOLUTIONS, required=True)
    resolve.add_argument(
        "--fixed-in",
        default=None,
        help="version or commit that fixed it (needed with --as fixed)",
    )
    resolve.add_argument("--note", default=None, help="short note on how it was handled")
    _add_runtime_arguments(resolve, index_path=False)


def _command_feedback_add(args: argparse.Namespace, cwd: Path) -> int:
    text = read_feedback_text(args.text)
    config = _load_runtime_config(args, cwd)
    source = create_source(config)
    target = resolve_fb_target(source, args.name, args.kind)
    version, installed = target_versions(source, target, cwd)
    path = save_feedback(
        resolve_fb_root(config),
        target,
        text,
        title=args.title,
        version=version,
        installed_version=installed,
        cli_version=cli_version(),
        sender=resolve_repo_identity(config, cwd).repo_id,
    )
    print(path)
    queue_feedback(path, target, source.descriptor)
    return 0


def target_versions(source, target: FbTarget, cwd: Path) -> tuple[str | None, str | None]:
    """``(source version, installed version)``; a hook has neither."""

    if target.kind in _UNVERSIONED_KINDS:
        return None, None
    versions = SourceVersions(source)
    if target.kind == "skill":
        return (
            versions.version("skill", target.display_id),
            installed_skill_version(target.display_id, cwd),
        )
    if target.kind == "template":
        return (
            versions.version("template", target.display_id),
            installed_template_version(target.display_id, cwd),
        )
    return (
        versions.version("tool", target.folder_name),
        installed_tool_version(versions.tool_commands(target.folder_name)),
    )


def read_feedback_text(explicit: str | None) -> str:
    """Return `--text`, or stdin when the flag is omitted. Empty text is an error."""

    if explicit is None:
        if sys.stdin.isatty():
            raise SkillToolsError("feedback text is empty; pass --text or pipe the body on stdin")
        explicit = sys.stdin.read()
    if explicit == "":
        raise SkillToolsError("feedback text is empty; pass --text or pipe the body on stdin")
    return explicit


def _since(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ConfigError(f"--since must be YYYY-MM-DD: {value!r}") from None


def sender_filter(value: str | None, config, cwd: Path) -> str | None:
    """The ``repo_id`` that ``--from`` asks for; ``.`` must not fall back to everything."""

    if value is None:
        return None
    if value != ".":
        return normalize_repo_id(value)
    repository = resolve_repo_identity(config, cwd)
    if repository.repo_id is None:
        raise ConfigError(
            f"--from . needs the repo_id of this repository: {repository.reason}. "
            "Set `repo_id: owner/repo` in its skill-tools.yaml, or pass --from owner/repo"
        )
    return repository.repo_id


def _source_versions(config) -> SourceVersions:
    try:
        return SourceVersions(create_source(config))
    except (SkillToolsError, OSError) as exc:
        print(
            f"warning: source is unreadable, current versions are left blank: {exc}",
            file=sys.stderr,
        )
        return SourceVersions(None)


def _command_feedback_list(args: argparse.Namespace, cwd: Path) -> int:
    since = _since(args.since)
    config = _load_runtime_config(args, cwd)
    sender = sender_filter(args.sender, config, cwd)
    records: list[FbRecord] = []
    without_sender = 0
    use_cloud = fetch_feedback_enabled() if args.cloud is None else args.cloud
    if args.by and not use_cloud:
        raise ConfigError(
            "--by needs the cloud feedback; add --cloud (all local feedback is your own)"
        )
    found = list(iter_records(resolve_fb_root(config), None if use_cloud else args.kind))
    if use_cloud:
        found += _cloud_records(found, required=args.cloud is True or args.by is not None)
    _mark_mine(found)
    for record in found:
        if args.kind and record.kind != args.kind:
            continue
        if args.name and args.name not in {record.folder, record.target}:
            continue
        if not args.all and record.status != STATUS_OPEN:
            continue
        if args.by and record.mine is not (args.by == "me"):
            continue
        if since and record.created[:10] < since:
            continue
        if sender and record.sender != sender:
            without_sender += record.sender is None
            continue
        records.append(record)
    if without_sender:
        print(
            f"note: {without_sender} more without a recorded repository not listed "
            "(run without --from to see them)",
            file=sys.stderr,
        )
    records.sort(key=lambda item: (item.created, item.path.name), reverse=True)
    versions = _source_versions(config) if records else SourceVersions(None)
    for record in records:
        if record.kind not in _UNVERSIONED_KINDS:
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
    if use_cloud:
        extra = [("origin", "by")] + [(record.origin, record.by) for record in records]
        rows = [(*row[:-1], *cells, row[-1]) for row, cells in zip(rows, extra, strict=True)]
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]) - 1)]
    for row in rows:
        cells = [cell.ljust(width) for cell, width in zip(row, widths, strict=False)]
        print("  ".join(cells + [row[-1]]))
    return 0


def _mark_mine(records: list[FbRecord]) -> None:
    """Set ``mine``: every local file, and cloud feedback with an ``install_id`` of the user's."""

    own: set[str | None] = set()
    if any(record.origin == "cloud" for record in records):
        own.add(known_install_id())
        try:
            own.update(my_installs())
        except (ConfigError, OSError):
            # The reason is not quoted: a YAML error shows the line, which may hold an id.
            print(
                f"warning: telemetry.my_installs is unreadable ({user_config_path()}), so "
                "feedback from your other devices is listed as from others",
                file=sys.stderr,
            )
    own.discard(None)
    for record in records:
        record.mine = record.origin == "local" or record.frontmatter.get("install_id") in own


def _cloud_records(local: list[FbRecord], *, required: bool) -> list[FbRecord]:
    """Feedback in the maintainer's table that is not a copy of a local file.

    ``required`` (--cloud, --by) lets a failure through; otherwise it is a warning and
    nothing is added, not even what an earlier run stored: that could be outdated.
    """

    try:
        fetched = fetch_feedback(cloud_feedback_dir())
    except CloudFeedbackError as exc:
        if required:
            raise
        print(f"warning: only local feedback is listed: {exc}", file=sys.stderr)
        return []
    if fetched.skipped:
        print(
            f"warning: skipped {fetched.skipped} unusable cloud feedback record(s)", file=sys.stderr
        )
    return without_local_copies(fetched.records, local, known_install_id())


def _row(record: FbRecord) -> tuple[str, ...]:
    version = record.version or "-"
    current = record.current_version or "-"
    if record.version and record.current_version and record.version != record.current_version:
        current += " *"
    status = record.status
    resolution = record.frontmatter.get("resolution")
    if resolution:
        status = f"{status}:{resolution}"
        fixed_in = record.frontmatter.get("fixed_in")
        if fixed_in:
            status += f" ({fixed_in})"
    return (
        record.created or "-",
        record.kind,
        record.target,
        version,
        current,
        status,
        record.sender or "-",
        str(record.frontmatter.get("title") or ""),
        str(record.path),
    )


def _command_feedback_resolve(args: argparse.Namespace, cwd: Path) -> int:
    if args.resolution == "fixed" and not (args.fixed_in or "").strip():
        raise ConfigError("--as fixed needs --fixed-in <version or commit>")
    config = _load_runtime_config(args, cwd)
    roots = (resolve_fb_root(config), cloud_feedback_dir())
    located = [locate(roots, raw, cwd) for raw in args.paths]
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


FEEDBACK_COMMANDS = {
    "add": _command_feedback_add,
    "list": _command_feedback_list,
    "resolve": _command_feedback_resolve,
}
