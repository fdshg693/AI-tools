"""`projects list|scan|prune|forget|report`: the per-machine ledger of managed scopes.

``report`` lives in ``report_cmd``.

The ledger (``projects.json``) only knows where skill-tools has worked. What a
scope holds is read from its own manifest every time, without journal recovery,
so listing never writes into another project. ``prune`` / ``forget`` change the
ledger only; project files, manifests, and ``events.jsonl`` stay untouched.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..config import global_state_dir, projects_recording_enabled
from ..fs_links import is_link_like
from ..install.state import load_project_manifest, manifest_path
from ..install.manifest import MANIFEST_RELATIVE_PATH
from ..install.policy import DEFAULT_EXCLUDED_DIRECTORIES
from ..install.scope import is_home_or_ancestor
from ..install.store import Store
from ..models import ConfigError, InstallError
from ..projects import LedgerEntry, forget_scopes, load_ledger, normalize_root, touch_scopes
from ..templates.lock import has_template_lock, load_template_lock
from .arguments import _load_runtime_config
from .arguments import _examples
from .report_cmd import _add_report_command, _command_report

DEFAULT_SCAN_DEPTH = 3
STATUS_OK = "ok"
STATUS_MISSING = "missing"
STATUS_NO_MANIFEST = "no-manifest"
STATUS_UNREADABLE = "unreadable"
PRUNABLE_STATUSES = frozenset({STATUS_MISSING, STATUS_NO_MANIFEST})
_STATE_DIR_NAME = MANIFEST_RELATIVE_PATH.parent.name


def _add_projects_command(commands) -> None:
    projects = commands.add_parser(
        "projects",
        help="show and maintain the ledger of projects skill-tools manages",
        description=(
            "The ledger (projects.json) records every scope where skill-tools manages skills, "
            "hooks, or templates; --all-projects commands walk it. These commands change only the "
            "ledger, never the projects. What is recorded and how to turn it off: "
            "docs/projects.md."
        ),
    )
    subcommands = projects.add_subparsers(
        dest="projects_command", required=True, metavar="<projects command>"
    )

    list_command = subcommands.add_parser(
        "list",
        help="list recorded scopes with their skill/hook/template counts and status",
        epilog=_examples("skill-tools projects list", "skill-tools projects list --json"),
    )
    list_command.add_argument("--json", action="store_true", help="write scopes as JSON")

    scan = subcommands.add_parser(
        "scan",
        help="register projects found under DIR (or linked from the store) in the ledger",
        epilog=_examples(
            "skill-tools projects scan ~/src --dry-run", "skill-tools projects scan --from-store"
        ),
    )
    scan.add_argument("dirs", nargs="*", metavar="DIR", help="directories to search")
    scan.add_argument(
        "--from-store",
        action="store_true",
        help="also register the projects recorded in the store's referrers.json",
    )
    scan.add_argument(
        "--depth",
        type=int,
        default=DEFAULT_SCAN_DEPTH,
        help=f"how many directory levels below DIR to search (default: {DEFAULT_SCAN_DEPTH})",
    )
    scan.add_argument("--dry-run", action="store_true", help="show projects without registering")
    scan.add_argument("--config", type=Path, help="path to skill-tools.yaml (for store.path)")

    prune = subcommands.add_parser(
        "prune",
        help="drop scopes whose directory or manifest is gone (ledger only)",
        epilog=_examples("skill-tools projects prune --dry-run"),
    )
    prune.add_argument("--dry-run", action="store_true", help="show scopes without dropping")

    forget = subcommands.add_parser(
        "forget",
        help="drop one scope from the ledger (ledger only)",
        epilog=_examples(
            "skill-tools projects forget ../old-project", "skill-tools projects forget --global"
        ),
    )
    target = forget.add_mutually_exclusive_group(required=True)
    target.add_argument("path", nargs="?", help="project root to forget")
    target.add_argument(
        "--global", dest="global_scope", action="store_true", help="forget the global scope"
    )

    _add_report_command(subcommands)


# -- list --------------------------------------------------------------------


@dataclass(frozen=True)
class ScopeStatus:
    entry: LedgerEntry
    status: str
    skills: int | None = None
    hooks: int | None = None
    templates: int | None = None
    detail: str | None = None


def inspect_scope(entry: LedgerEntry) -> ScopeStatus:
    """Read a scope's manifest and templates lock as they are (no journal recovery, no source, no network)."""

    if entry.root is None:
        root, state_dir = Path.home(), global_state_dir()
    else:
        root, state_dir = entry.root, None
        try:
            if not root.is_dir():
                return ScopeStatus(entry, STATUS_MISSING)
        except OSError as exc:
            return ScopeStatus(entry, STATUS_UNREADABLE, detail=str(exc))
    try:
        has_templates = entry.root is not None and has_template_lock(root)
        if not has_templates and not manifest_path(root, state_dir=state_dir).is_file():
            return ScopeStatus(entry, STATUS_NO_MANIFEST)
        manifest = load_project_manifest(root, state_dir=state_dir)
    except (InstallError, OSError) as exc:
        return ScopeStatus(entry, STATUS_UNREADABLE, detail=str(exc))
    counts = len(manifest["entries"]), len(manifest["hooks"])
    try:
        templates = len(load_template_lock(root)) if has_templates else 0
    except InstallError as exc:  # skills and hooks still work
        return ScopeStatus(entry, STATUS_OK, *counts, detail=str(exc))
    return ScopeStatus(entry, STATUS_OK, *counts, templates)


def _sorted(entries: tuple[LedgerEntry, ...]) -> list[LedgerEntry]:
    return sorted(entries, key=lambda e: (e.root is not None, str(e.root or "").casefold()))


def _time(value: float) -> str:
    return datetime.fromtimestamp(value).astimezone().isoformat(timespec="seconds")


def _root_label(entry: LedgerEntry) -> str:
    return "~" if entry.root is None else str(entry.root)


def _count(value: int | None) -> str:
    return "-" if value is None else str(value)


def _command_projects_list(args: argparse.Namespace, cwd: Path) -> int:
    statuses = [inspect_scope(entry) for entry in _sorted(load_ledger())]
    enabled, reason = projects_recording_enabled()
    if not enabled:
        print(f"note: automatic recording is off ({reason})", file=sys.stderr)
    if args.json:
        payload = [
            {
                **item.entry.to_json(),
                "status": item.status,
                "skills": item.skills,
                "hooks": item.hooks,
                "templates": item.templates,
                **({"detail": item.detail} if item.detail else {}),
            }
            for item in statuses
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if not statuses:
        print("(no recorded projects; run `skill-tools projects scan <dir>` to add existing ones)")
        return 0
    print("scope\troot\tlast_seen\tskills\thooks\ttemplates\tstatus")
    for item in statuses:
        print(
            f"{item.entry.scope}\t{_root_label(item.entry)}\t{_time(item.entry.last_seen_at)}"
            f"\t{_count(item.skills)}\t{_count(item.hooks)}\t{_count(item.templates)}"
            f"\t{item.status}"
        )
    for item in statuses:
        if item.detail:
            print(f"warning: {_root_label(item.entry)}: {item.detail}", file=sys.stderr)
    return 0


# -- scan --------------------------------------------------------------------


def _has_manifest(directory: Path) -> bool:
    state = directory / _STATE_DIR_NAME
    manifest = state / MANIFEST_RELATIVE_PATH.name
    try:
        return (
            not is_link_like(state)
            and state.is_dir()
            and not is_link_like(manifest)
            and manifest.is_file()
        )
    except OSError:
        return False


def _is_managed(directory: Path) -> bool:
    return _has_manifest(directory) or has_template_lock(directory)


def find_projects(base: Path, depth: int, store: Store | None = None) -> list[Path]:
    """Directories under ``base`` (within ``depth`` levels) that skill-tools manages.

    That is one with a manifest or a templates lock.

    Links (symlinks and junctions) are never followed; dependency/cache
    directories and the store are pruned.
    """

    found: list[Path] = []
    stack: list[tuple[Path, int]] = [(base, 0)]
    while stack:
        directory, level = stack.pop()
        if _is_managed(directory):
            found.append(directory)
        if level >= depth:
            continue
        try:
            with os.scandir(directory) as iterator:
                children = [Path(item.path) for item in iterator if item.is_dir()]
        except OSError as exc:
            print(f"warning: cannot read {directory}: {exc}", file=sys.stderr)
            continue
        for child in sorted(children, key=lambda p: p.name.casefold(), reverse=True):
            if child.name in DEFAULT_EXCLUDED_DIRECTORIES or child.name == _STATE_DIR_NAME:
                continue
            if is_link_like(child) or (store is not None and store.contains(child)):
                continue
            stack.append((child, level + 1))
    return sorted(found, key=lambda p: str(p).casefold())


def _skip_reason(root: Path, store: Store | None) -> str | None:
    try:
        if not root.is_dir():
            return "missing"
        if not _is_managed(root):
            return "no manifest"
        if is_home_or_ancestor(root):
            return "home or its ancestor; use --global"
    except OSError as exc:
        return str(exc)
    if store is not None and store.contains(root):
        return "inside the skill store"
    return None


def _command_projects_scan(args: argparse.Namespace, cwd: Path) -> int:
    if not args.dirs and not args.from_store:
        raise ConfigError("projects scan needs at least one DIR or --from-store")
    if args.depth < 0:
        raise ConfigError("--depth must be 0 or greater")
    bases: list[Path] = []
    for raw in args.dirs:
        path = Path(raw).expanduser()
        path = (path if path.is_absolute() else cwd / path).resolve()
        if not path.is_dir():
            raise ConfigError(f"projects scan: not a directory: {path}")
        bases.append(path)
    config = _load_runtime_config(args, cwd)
    store = Store.from_config(config)

    candidates: dict[str, Path] = {}
    for base in bases:
        for root in find_projects(base, args.depth, store):
            candidates.setdefault(os.path.normcase(str(root)), root)
    if args.from_store:
        for root in store.referrer_project_roots():
            candidates.setdefault(os.path.normcase(os.path.normpath(str(root))), root)

    selected: list[Path] = []
    for root in candidates.values():
        reason = _skip_reason(root, store)
        if reason is None:
            selected.append(normalize_root(root))
        else:
            print(f"skip\t{root}\t({reason})")
    selected = list({os.path.normcase(str(root)): root for root in selected}.values())

    known = load_ledger()
    prefix = "would " if args.dry_run else ""
    for root in selected:
        verb = "refresh" if any(entry.matches(root) for entry in known) else "register"
        print(f"{prefix}{verb}\t{root}")
    if not selected:
        print("(no projects found)")
    elif not args.dry_run:
        touch_scopes(selected)
    return 0


# -- prune / forget ------------------------------------------------------------


def _command_projects_prune(args: argparse.Namespace, cwd: Path) -> int:
    stale = [
        item
        for item in (inspect_scope(entry) for entry in _sorted(load_ledger()))
        if item.status in PRUNABLE_STATUSES
    ]
    prefix = "would " if args.dry_run else ""
    for item in stale:
        print(f"{prefix}forget\t{item.entry.scope}\t{_root_label(item.entry)}\t({item.status})")
    if not stale:
        print("(nothing to prune)")
    elif not args.dry_run:
        forget_scopes([item.entry.root for item in stale])
    return 0


def _command_projects_forget(args: argparse.Namespace, cwd: Path) -> int:
    if args.global_scope:
        root: Path | None = None
    else:
        path = Path(args.path).expanduser()
        root = path if path.is_absolute() else cwd / path
    removed = forget_scopes([root])
    if not removed:
        label = "the global scope" if root is None else str(normalize_root(root))
        raise ConfigError(f"{label} is not in the projects ledger")
    for entry in removed:
        print(f"forget\t{entry.scope}\t{_root_label(entry)}")
    return 0


PROJECTS_COMMANDS = {
    "list": _command_projects_list,
    "scan": _command_projects_scan,
    "prune": _command_projects_prune,
    "forget": _command_projects_forget,
    "report": _command_report,
}
