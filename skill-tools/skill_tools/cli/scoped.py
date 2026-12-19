"""Run a managed command on one scope or, with ``--all-projects``, on every ledger scope."""

from __future__ import annotations

import argparse
import copy
import sys
from collections.abc import Callable
from pathlib import Path

from ..install.scope import InstallScope, resolve_scope
from ..models import ConfigError, EmptyInstallListError
from ..projects.fleet import (
    FleetScope,
    ScopeSkipped,
    SourceCache,
    ledger_scopes,
    refuse_global_overrides,
    run_each,
)
from .hooks import managed_hook_selectors
from .lock_cmd import auto_write_lockfile
from .recording import touch_scope
from .skills_common import managed_skill_selectors

ScopedHandler = Callable[..., int]
"""``handler(args, cwd, scope, *, sources=None) -> exit code``."""


def run_scoped(args: argparse.Namespace, cwd: Path, handler: ScopedHandler) -> int:
    """Resolve the scope (or walk the ledger) and run ``handler`` with the follow-ups."""

    if getattr(args, "all_projects", False):
        return _run_all_projects(args, cwd, handler)
    scope = resolve_scope(args, cwd)
    code = handler(args, cwd, scope)
    _after_scoped_command(args, cwd, scope, code)
    return code


def _after_scoped_command(
    args: argparse.Namespace, cwd: Path, scope: InstallScope, code: int
) -> None:
    """Ledger touch and, with `lockfile: true`, the skill-tools.lock rewrite.

    Read-only commands (``skills installed``, ``hooks installed``) mark the scope
    as seen too; a ``--dry-run`` does not.
    """

    if code == 0:
        auto_write_lockfile(args, cwd, scope)
    if code == 0 and not getattr(args, "dry_run", False):
        touch_scope(scope)


def _fleet_selectors(args: argparse.Namespace) -> tuple[str | None, list[str]]:
    """The selector attribute of a fleet command (skills / hooks) and its values."""

    for attribute in ("skills", "hooks"):
        values = getattr(args, attribute, None)
        if isinstance(values, list):
            return attribute, values
    return None, []


def _run_all_projects(args: argparse.Namespace, cwd: Path, handler: ScopedHandler) -> int:
    """Run one managed command on every ledger scope, each with its own config.

    Sources (and catalogs) are shared per source identity. A failing scope does
    not stop the walk; the exit code is the largest failing scope's code.
    """

    refuse_global_overrides(args)
    if getattr(args, "locked", False):
        raise ConfigError(
            "--locked cannot be used with --all-projects; run `skills sync --locked` in "
            "each project that commits skill-tools.lock"
        )
    if getattr(args, "force", False):
        print(
            "warning: --force applies to every scope in the projects ledger; "
            "check the changes with --dry-run first",
            file=sys.stderr,
        )
    items = ledger_scopes()
    if not items:
        print("(no recorded projects; run `skill-tools projects scan <dir>` to add them)")
        return 0
    sources = SourceCache()
    attribute, selectors = _fleet_selectors(args)
    matched: set[str] = set()

    def one(item: FleetScope) -> int:
        scope = item.scope
        scoped_args = args
        if selectors:
            hits = (
                managed_skill_selectors(scope, selectors)
                if attribute == "skills"
                else managed_hook_selectors(args, scope)
            )
            if not hits:
                raise ScopeSkipped(f"manages none of {', '.join(selectors)}")
            matched.update(hits)
            scoped_args = copy.copy(args)
            setattr(scoped_args, attribute, hits)
        try:
            code = handler(scoped_args, cwd, scope, sources=sources)
        except EmptyInstallListError as exc:
            raise ScopeSkipped(str(exc)) from exc
        _after_scoped_command(scoped_args, cwd, scope, code)
        return code

    tally = run_each(items, one)
    unmatched = [selector for selector in selectors if selector not in matched]
    if unmatched:
        print(
            f"error: no scope manages {', '.join(repr(s) for s in unmatched)}",
            file=sys.stderr,
        )
        tally.exit_code = max(tally.exit_code, 4)
    print(tally.summary(), file=sys.stderr)
    return tally.exit_code
