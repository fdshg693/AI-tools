"""`skill-tools lock`, the automatic lockfile rewrite, and the lockfile checks."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..config import load_config
from ..install.state import load_project_manifest, _project_install_lock
from ..install.transaction import recover_transaction
from ..install.lockfile import (
    build_lockfile,
    compare_lockfiles,
    load_lockfile,
    lockfile_path,
    write_lockfile,
)
from ..install.scope import InstallScope
from ..install.store_links import link_entry_files
from ..models import ConfigError, SkillToolsError
from .arguments import _add_scope_arguments


def _add_lock_command(commands) -> None:
    parser = commands.add_parser(
        "lock",
        help="write skill-tools.lock (the skills and hooks this project manages, with versions "
        "and hashes) from the managed manifest",
    )
    _add_scope_arguments(parser)


def ensure_project_scope(scope: InstallScope, what: str) -> None:
    if scope.is_global:
        raise ConfigError(f"{what} cannot be used with --global (skill-tools.lock is per project)")


def _manifest_lockfile(scope: InstallScope, *, write: bool) -> tuple[dict, bool]:
    """Build the lockfile from the manifest under the project lock (and write it)."""

    root = scope.root
    with _project_install_lock(root, state_dir=scope.state_dir):
        recover_transaction(root, state_dir=scope.state_dir)
        manifest = load_project_manifest(root, state_dir=scope.state_dir)
        built = build_lockfile(manifest, lambda entry: link_entry_files(root, entry))
        for warning in built.warnings:
            print(f"warning: {warning}", file=sys.stderr)
        written = write_lockfile(lockfile_path(root), built.data) if write else False
    return built.data, written


def _command_lock(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    ensure_project_scope(scope, "lock")
    data, written = _manifest_lockfile(scope, write=True)
    path = lockfile_path(scope.root)
    state = "wrote" if written else "unchanged"
    print(f"{state}\t{path}\t{len(data['skills'])} skill(s), {len(data['hooks'])} hook(s)")
    return 0


def check_lock(scope: InstallScope) -> int:
    """`installed-skills --check-lock`: compare the manifest with skill-tools.lock only."""

    ensure_project_scope(scope, "--check-lock")
    locked = load_lockfile(lockfile_path(scope.root))
    actual, _ = _manifest_lockfile(scope, write=False)
    differences = compare_lockfiles(locked, actual)
    for line in differences.notes:
        print(line)
    if not differences.problems:
        print(f"ok\t{lockfile_path(scope.root)}")
        return 0
    for line in differences.problems:
        print(line)
    print(
        f"skill-tools: the managed skills and hooks do not match {lockfile_path(scope.root)} "
        "(run `skill-tools sync-skills --locked`, or `skill-tools lock` to accept them)",
        file=sys.stderr,
    )
    return 4


MUTATING_COMMANDS = {
    ("install-skills", None),
    ("update-skills", None),
    ("remove-skills", None),
    ("sync-skills", None),
    ("adopt", None),
    ("hooks", "install"),
    ("hooks", "update"),
    ("hooks", "remove"),
    ("hooks", "sync"),
}


def auto_write_lockfile(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> None:
    """After a successful managed change, rewrite skill-tools.lock when `lockfile: true`.

    Never for --dry-run, --global or `sync-skills --locked`. A failure only warns:
    the manifest is already written, and `skill-tools lock` rebuilds the lockfile.
    """

    command = (args.command, getattr(args, "hooks_command", None))
    if (
        command not in MUTATING_COMMANDS
        or scope.is_global
        or getattr(args, "dry_run", False)
        or getattr(args, "locked", False)
    ):
        return
    try:
        config = load_config(
            config_path=getattr(args, "config", None), cwd=cwd, config_dir=scope.config_dir
        )
        if not config.lockfile:
            return
        _manifest_lockfile(scope, write=True)
    except (SkillToolsError, OSError) as exc:
        print(
            f"warning: could not rewrite {lockfile_path(scope.root)}: {exc}; "
            "run `skill-tools lock` to write it",
            file=sys.stderr,
        )
