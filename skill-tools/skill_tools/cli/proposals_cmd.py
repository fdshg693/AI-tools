"""`proposals add`: offer a skill made in this repository for registration in the source."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from ..catalog import discover_catalog
from ..config import create_source
from ..feedback import resolve_fb_root
from ..feedback.records import STATUS_OPEN
from ..feedback.versions import cli_version
from ..install.policy import SKILL_CHANGELOG, load_bundle_policy
from ..models import CatalogError, ConfigError
from ..proposals import (
    MAX_BYTES,
    MAX_FILES,
    inspect_skill,
    iter_proposals,
    registered_as,
    save_proposal,
)
from ..repo_identity import repository_root, resolve_repo_identity
from .arguments import _add_runtime_arguments, _examples, _load_runtime_config


def _add_proposals_command(commands) -> None:
    parser = commands.add_parser(
        "proposals",
        help="propose a new skill for registration in the source",
        description=(
            "Propose a skill made in this repository for registration in the source. A proposal "
            "is a copy for a person to read: it is not in the catalog, and no command registers "
            "it. To change a skill that is already registered, use `skills upstream` or "
            "`feedback add` instead. How to review and register one: docs/proposals.md."
        ),
    )
    sub = parser.add_subparsers(
        dest="proposals_command", required=True, metavar="<proposals command>"
    )

    add = sub.add_parser(
        "add",
        help="copy a skill folder as a proposal",
        description=(
            "Copy the skill in FOLDER to <feedback root>/proposals/<skill name>/<UTC time>/ "
            "(proposal.md, and the copy below files/) and print every copied file with its size, "
            "then the new folder. Nothing is sent anywhere: the proposal reaches the source only "
            "when the feedback root (`config show`) is inside the source's clone on this machine; "
            "otherwise stderr says so.\n\n"
            "Files left out of an install (.venv/, .env, the skill's own CHANGELOG.md ...) are "
            "not copied. Secrets in other files are not detected: read the list, with --dry-run "
            "first. Exit 2, with nothing written, when the folder has no valid SKILL.md or holds "
            f"a link, more than {MAX_FILES} files, or more than {MAX_BYTES // 1_000_000} MB, or "
            "when the catalog already has a skill of that name. An open proposal of the same name "
            "is a warning; both are kept.\n\n"
            "proposal.md records from (the repo_id of the current directory's repository), "
            "origin_path (FOLDER relative to that repository, or null when it is outside), the "
            "SHA-256 of each file, and the reason."
        ),
        epilog=_examples(
            'skill-tools proposals add .claude/skills/my-skill --reason "..." --dry-run',
            'skill-tools proposals add .claude/skills/my-skill --reason "useful with any uv repo"',
        ),
    )
    add.add_argument("folder", type=Path, help="the skill's folder (holds SKILL.md)")
    add.add_argument(
        "--reason",
        required=True,
        help="why other repositories would use it; the first line is the title",
    )
    add.add_argument(
        "--dry-run", action="store_true", help="run every check and list the files; write nothing"
    )
    _add_runtime_arguments(add, index_path=False)


def _command_proposals_add(args: argparse.Namespace, cwd: Path) -> int:
    if not args.reason.strip():
        raise ConfigError("--reason is empty; say why other repositories would use the skill")
    config = _load_runtime_config(args, cwd)
    source = create_source(config)
    directory = Path(os.path.abspath(cwd / args.folder.expanduser()))
    skill = inspect_skill(directory, load_bundle_policy(source))
    registered = registered_as(skill, discover_catalog(source))
    if registered:
        raise CatalogError(
            f"{skill.name} is already in the catalog ({', '.join(registered)}); send your changes "
            "with `skill-tools skills upstream`, or describe them with `skill-tools feedback add`"
        )
    root = resolve_fb_root(config)
    if (directory / SKILL_CHANGELOG).is_file():
        print(f"note: {SKILL_CHANGELOG} is not copied", file=sys.stderr)
    for other in iter_proposals(root):
        if other.status == STATUS_OPEN and other.name.casefold() == skill.name.casefold():
            print(
                f"warning: {skill.name} already has an open proposal: {other.path}", file=sys.stderr
            )
    path = None
    if not args.dry_run:
        path = save_proposal(
            root,
            skill,
            args.reason,
            sender=resolve_repo_identity(config, cwd).repo_id,
            origin_path=_origin_path(directory, cwd),
            cli_version=cli_version(),
        )
    for relative, size in skill.files:
        print(f"{'would copy' if args.dry_run else 'copy'}\t{relative}\t{size}")
    if path is not None:
        print(path)
    if not _inside_source(root, config):
        print(
            f"note: the feedback root {root} is not inside a local source, so the proposal stays "
            "on this machine; to reach the source, open a pull request there or ask with "
            "agent-mailbox",
            file=sys.stderr,
        )
    return 0


def _origin_path(directory: Path, cwd: Path) -> str | None:
    """``directory`` relative to the current repository; an absolute path is never recorded."""

    base = repository_root(cwd) or cwd
    resolved = directory.resolve()
    return resolved.relative_to(base).as_posix() if resolved.is_relative_to(base) else None


def _inside_source(root: Path, config) -> bool:
    path = config.source.path if config.source.type == "local" else None
    return path is not None and root.resolve().is_relative_to(path.resolve())


PROPOSALS_COMMANDS = {
    "add": _command_proposals_add,
}
