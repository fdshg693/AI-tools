"""Shared plumbing for commands that walk every scope in the projects ledger.

``ledger_scopes`` turns the ledger into ``InstallScope`` values (projects in
path order, then the global scope) and says which ones cannot be worked on (the
directory or its manifest is gone). Nothing is recovered, locked, or written.

``SourceCache`` builds each source (and reads its skill/hook catalog) once per
source identity, so walking many projects on the same GitHub source does not
repeat the API calls. A source that failed is remembered as failed too, and so is a
catalog that needed a part of the source that could not be fetched.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import create_source, source_identity
from ..install.state import manifest_path
from ..install.scope import InstallScope, is_home_or_ancestor
from ..models import (
    CatalogError,
    ConfigError,
    IndexError,
    InstallError,
    SkillToolsError,
    SourceError,
    SourceUnavailableError,
)
from ..templates.lock import has_template_lock
from .ledger import LedgerEntry, load_ledger

SCOPE_OK = "ok"
SCOPE_MISSING = "missing"
SCOPE_NO_MANIFEST = "no-manifest"
SCOPE_HOME = "home"


@dataclass(frozen=True)
class FleetScope:
    """One ledger entry with the scope it stands for and whether it can be used."""

    entry: LedgerEntry
    scope: InstallScope | None
    status: str

    @property
    def label(self) -> str:
        return "~ (global)" if self.entry.root is None else str(self.entry.root)


def _ordered(entries: tuple[LedgerEntry, ...]) -> list[LedgerEntry]:
    return sorted(entries, key=lambda e: (e.root is None, str(e.root or "").casefold()))


def ledger_scopes(path: Path | None = None) -> list[FleetScope]:
    """Every ledger scope: projects by path, then the global scope.

    The order is fixed so the output is the same every time; the global scope
    comes last so problems in projects are shown first.

    A project whose directory is gone is ``missing``; a scope without a
    manifest is ``no-manifest``, unless it is a project with a templates lock
    (committed, so a fresh clone has it before any manifest). Cleaning the ledger is ``projects prune``'s job,
    so these are reported, not dropped. A project rooted at the home directory
    (or above it; recorded by an older skill-tools) is ``home`` and has no
    scope: it is the old per-home manifest, not a project, so every fleet
    command skips it and ``projects report`` does not count it. ``LedgerError`` propagates.
    """

    result: list[FleetScope] = []
    for entry in _ordered(load_ledger(path)):
        if entry.root is None:
            scope = InstallScope.global_()
        else:
            try:
                exists = entry.root.is_dir()
            except OSError:
                exists = False
            if not exists:
                result.append(FleetScope(entry, None, SCOPE_MISSING))
                continue
            if is_home_or_ancestor(entry.root):
                result.append(FleetScope(entry, None, SCOPE_HOME))
                continue
            scope = InstallScope.project(entry.root, explicit=True)
        try:
            has_manifest = manifest_path(scope.root, state_dir=scope.state_dir).is_file() or (
                not scope.is_global and has_template_lock(scope.root)
            )
        except OSError:
            has_manifest = False
        result.append(FleetScope(entry, scope, SCOPE_OK if has_manifest else SCOPE_NO_MANIFEST))
    return result


class SourceCache:
    """One source (and one catalog read of each kind) per source identity."""

    def __init__(self, factory: Callable[[Any], Any] = create_source) -> None:
        self._factory = factory
        self._sources: dict[str, Any] = {}
        self._catalogs: dict[tuple[str, str], Any] = {}
        self.shown_releases: set[tuple] = set()
        """CHANGELOG ranges already printed in this walk; the next scope only refers to them."""

    @staticmethod
    def key(config) -> str:
        return json.dumps(source_identity(config), sort_keys=True)

    def _cached(self, store: dict, key, build: Callable[[], Any]):
        if key not in store:
            try:
                store[key] = build()
            except SkillToolsError as exc:
                store[key] = exc
        value = store[key]
        if isinstance(value, SkillToolsError):
            raise value
        return value

    def source(self, config):
        """The source for ``config``; a source that failed to build raises the same error."""

        key = self.key(config)
        return self._cached(self._sources, key, lambda: self._factory(config))

    def catalog(self, config, kind: str, read: Callable[[Any], Any]):
        """``read(source)`` once per source identity and ``kind`` (e.g. skills, hooks)."""

        key = self.key(config)
        source = self.source(config)
        return self._cached(self._catalogs, (key, kind), lambda: read(source))


def exit_code_for(exc: BaseException) -> int:
    """The CLI exit code of an error (``2`` config/catalog/index, ``3`` source, ``4`` install)."""

    if isinstance(exc, (CatalogError, ConfigError, IndexError)):
        return 2
    if isinstance(exc, (SourceError, SourceUnavailableError)):
        return 3
    if isinstance(exc, InstallError):
        return 4
    return 1


_OVERRIDES = (
    ("config", "--config"),
    ("source", "--source"),
    ("repo", "--repo"),
    ("github_owner", "--github-owner"),
    ("github_repository", "--github-repo"),
    ("github_ref", "--github-ref"),
)


def refuse_global_overrides(args: argparse.Namespace) -> None:
    """With --all-projects each scope reads its own config; one override for all is refused.

    Applying ``--source`` (or ``--config``) to every project would silently
    switch the source of projects configured differently.
    """

    used = [flag for name, flag in _OVERRIDES if getattr(args, name, None) is not None]
    if used:
        raise ConfigError(
            f"{', '.join(used)} cannot be used with --all-projects; each project's own "
            "skill-tools.yaml (over the global config) decides its source"
        )


class ScopeSkipped(Exception):
    """Raised by a ``run_each`` handler: this scope has nothing to do for the command."""


@dataclass
class FleetTally:
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    exit_code: int = 0

    def summary(self) -> str:
        return f"summary: {self.succeeded} succeeded, {self.failed} failed, {self.skipped} skipped"


_SKIP_REASONS = {
    SCOPE_MISSING: "the directory is gone (`skill-tools projects prune` drops it)",
    SCOPE_NO_MANIFEST: "nothing is managed there (`skill-tools projects prune` drops it)",
    SCOPE_HOME: "the home directory (or an ancestor) is not a project; see --global",
}


def run_each(items: Iterable[FleetScope], handler: Callable[[FleetScope], int]) -> FleetTally:
    """Run ``handler`` on every usable scope in order; one failure never stops the walk.

    Each scope gets a ``== <label> ==`` heading on stdout before its own output.
    ``missing`` / ``no-manifest`` / ``home`` scopes, and scopes whose handler raises ``ScopeSkipped`` are skipped.
    A failing scope (an error, or a non-zero return) is reported on stderr; the
    tally's exit code is the largest failing code.
    """

    tally = FleetTally()
    for item in items:
        print(f"== {item.label} ==", flush=True)
        reason = _SKIP_REASONS.get(item.status)
        if reason is None and item.scope is None:
            reason = _SKIP_REASONS[SCOPE_MISSING]
        if reason is None:
            try:
                code = handler(item)
            except ScopeSkipped as exc:
                reason = str(exc)
            except (SkillToolsError, OSError) as exc:
                code = exit_code_for(exc)
                print(f"error: {item.label}: {exc}", file=sys.stderr, flush=True)
            if reason is None:
                if code == 0:
                    tally.succeeded += 1
                else:
                    tally.failed += 1
                    tally.exit_code = max(tally.exit_code, code)
                continue
        tally.skipped += 1
        print(f"(skipped: {reason})", flush=True)
    return tally
