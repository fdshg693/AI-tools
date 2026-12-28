"""`skills installed --unmanaged` (the scan and its report) and `skills adopt`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ..catalog import discover_catalog
from ..config import create_source
from ..install.manifest_entries import bundle_file_hashes
from ..install.policy import load_bundle_policy
from ..install.scope import (
    InstallScope,
    ensure_outside_store,
    ensure_project_root_allowed,
)
from ..install.state import _project_install_lock
from ..install.transaction import recover_transaction
from ..install.unmanaged import (
    IDENTICAL,
    STORE_LINK,
    UNKNOWN,
    AdoptPlan,
    FoundDirectory,
    UnmanagedSkill,
    adopt_targets,
    choose_target,
    classify,
    execute_adopt,
    find_unmanaged,
)
from ..models import (
    ConfigError,
    InstallError,
    SkillToolsError,
)
from ..projects.fleet import (
    SCOPE_OK,
    FleetScope,
    SourceCache,
    exit_code_for,
)
from ..repo_notes import project_records
from .arguments import (
    _load_runtime_config,
    _source_description,
)
from .recording import SkillChange, record_skill_changes
from .skills_common import _managed_entries, _version_column


@dataclass
class _UnmanagedReport:
    label: str
    kind: str
    root: Path | None
    status: str = SCOPE_OK
    detail: str = ""
    error_code: int = 0
    source: str | None = None
    skills: list[UnmanagedSkill] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "scope": self.kind,
            "root": None if self.root is None else str(self.root),
            "status": self.status,
            "detail": self.detail or None,
            "source": self.source,
            "skills": [item.to_json() for item in self.skills],
        }


class _UnmanagedScanner:
    """Finds and matches unmanaged skills; sources, policies and hashes are shared."""

    def __init__(self, args: argparse.Namespace, cwd: Path) -> None:
        self.args = args
        self.cwd = cwd
        self.sources = SourceCache()
        self.policies: dict[str, object] = {}
        # The files are part of the key: projects differ in the repo notes they get.
        self.hashes: dict[tuple, dict[str, str]] = {}

    def scope(self, scope: InstallScope, label: str) -> _UnmanagedReport:
        report = _UnmanagedReport(label, scope.kind, None if scope.is_global else scope.root)
        entries = _managed_entries(scope)
        config = _load_runtime_config(self.args, self.cwd, scope=scope)
        found = find_unmanaged(
            scope.root,
            config,
            entries,
            global_scope=scope.is_global,
            store_root=config.store.path,
        )
        records = policy = hashes = None
        needs_source = any(item.name is not None for item in found)
        if needs_source and not self.args.offline:
            source = self.sources.source(config)
            records = self.sources.catalog(config, "skills", discover_catalog)
            records = project_records(records, config, scope)
            key = SourceCache.key(config)
            if key not in self.policies:
                self.policies[key] = load_bundle_policy(source)
            policy = self.policies[key]

            def hashes(record, key=key, source=source):
                cache_key = (key, record.canonical_id, record.files)
                if cache_key not in self.hashes:
                    self.hashes[cache_key] = bundle_file_hashes(source, record.bundle)
                return self.hashes[cache_key]

            report.source = _source_description(source)
        report.skills = [classify(item, records, policy, hashes) for item in found]
        return report

    def fleet_item(self, item: FleetScope) -> _UnmanagedReport:
        """One ledger scope; a failure becomes an ``error`` row instead of stopping the walk."""

        kind = "global" if item.entry.root is None else "project"
        if item.scope is None:
            return _UnmanagedReport(item.label, kind, item.entry.root, status=item.status)
        try:
            return self.scope(item.scope, item.label)
        except (SkillToolsError, OSError) as exc:
            report = _UnmanagedReport(item.label, kind, item.entry.root, status="error")
            report.detail = str(exc)
            report.error_code = exit_code_for(exc)
            return report


def _print_unmanaged(
    args: argparse.Namespace, reports: Sequence[_UnmanagedReport], *, fleet: bool
) -> int:
    if args.json:
        print(json.dumps({"scopes": [r.to_json() for r in reports]}, ensure_ascii=False, indent=2))
    else:
        rows: list[list[str]] = []
        for report in reports:
            prefix = [report.label] if fleet else []
            if report.status != SCOPE_OK:
                rows.append([*prefix, "-", "-", report.status, "-", report.detail])
                continue
            for item in report.skills:
                shown = (
                    f"~/{item.found.install_path}"
                    if report.kind == "global"
                    else item.found.install_path
                )
                rows.append(
                    [
                        *prefix,
                        shown,
                        item.found.name or "-",
                        item.status,
                        ",".join(item.candidates) or "-",
                        item.detail,
                    ]
                )
        if not rows:
            print("(no unmanaged skills)")
        else:
            header = ["install_path", "name", "status", "canonical_id", "detail"]
            print("\t".join((["scope"] if fleet else []) + header))
            for row in rows:
                print("\t".join(row))
        for source in dict.fromkeys(r.source for r in reports if r.source):
            print(f"source: {source}", file=sys.stderr)
        counts: dict[str, int] = {}
        for report in reports:
            for item in report.skills:
                counts[item.status] = counts.get(item.status, 0) + 1
        summary = ", ".join(f"{n} {state}" for state, n in sorted(counts.items()))
        print(f"summary: {summary or 'no unmanaged skills'}", file=sys.stderr)
    for report in reports:
        if report.status == "error":
            print(f"error: {report.label}: {report.detail}", file=sys.stderr)
    return max((report.error_code for report in reports), default=0)


# -- adopt --------------------------------------------------------------------


def _select_found(
    found: Sequence[FoundDirectory], tokens: Sequence[str], cwd: Path, scope: InstallScope
) -> list[FoundDirectory]:
    """Found directories named by a path (root-relative or from the CWD) or a skill name."""

    selected: list[FoundDirectory] = []
    for token in tokens:
        paths = {
            os.path.normcase(str(base / Path(token).expanduser())) for base in (scope.root, cwd)
        }
        paths = {os.path.normcase(str(Path(p).resolve())) for p in paths}
        matches = [item for item in found if os.path.normcase(str(item.path)) in paths]
        if not matches:
            matches = [item for item in found if token in (item.name, item.path.name)]
        if not matches:
            raise InstallError(
                f"no unmanaged skill matches {token!r} "
                "(see `skills installed --unmanaged`; managed skills are not adopted again)"
            )
        selected.extend(item for item in matches if item not in selected)
    return selected


def _adopt_problem(item: UnmanagedSkill) -> tuple[int, str]:
    """Exit code and message for a directory `skills adopt` will not record."""

    where = item.found.install_path
    if item.status == UNKNOWN:
        reason = item.detail or "not in the catalog"
        return 2, f"{where}: not a catalog skill ({reason})"
    if item.status == STORE_LINK:
        return 4, (
            f"{where}: a link into the skill store, not a copy; record it with "
            f"`skill-tools skills install --mode link --overwrite <skill>`"
        )
    ids = " / ".join(item.candidates) or "<skill>"
    detail = f" ({item.detail})" if item.detail else ""
    return 4, (
        f"{where}: a modified copy of {ids}{detail}; replace it with "
        f"`skill-tools skills install --overwrite {item.candidates[0] if len(item.candidates) == 1 else '<canonical ID>'}`"
    )


def _command_adopt(args: argparse.Namespace, cwd: Path, scope: InstallScope) -> int:
    if args.all == bool(args.skills):
        raise ConfigError("adopt needs skill paths/names or --all (not both)")
    ensure_project_root_allowed(scope, "skills adopt")
    root, state_dir = scope.root, scope.state_dir
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
    config = _load_runtime_config(args, cwd, scope=scope)
    ensure_outside_store(scope, config.store.path)
    entries = _managed_entries(scope)
    found = find_unmanaged(
        root, config, entries, global_scope=scope.is_global, store_root=config.store.path
    )
    selected = list(found) if args.all else _select_found(found, args.skills, cwd, scope)
    if not selected:
        print("(no unmanaged skills)")
        return 0
    source = create_source(config)
    records = project_records(discover_catalog(source), config, scope)
    by_id = {record.canonical_id: record for record in records}
    policy = load_bundle_policy(source)
    hashes: dict[str, dict[str, str]] = {}

    def catalog_hashes(record):
        if record.canonical_id not in hashes:
            hashes[record.canonical_id] = bundle_file_hashes(source, record.bundle)
        return hashes[record.canonical_id]

    plans: list[AdoptPlan] = []
    problems: list[tuple[int, str]] = []
    for item in (classify(entry, records, policy, catalog_hashes) for entry in selected):
        if item.status != IDENTICAL:
            problems.append(_adopt_problem(item))
            continue
        record = by_id[item.canonical_id]
        candidates = adopt_targets(root, config, record, item.found, global_scope=scope.is_global)
        try:
            target_name = choose_target(item.found, candidates, args.target)
        except ConfigError as exc:
            problems.append((2, str(exc)))
            continue
        plans.append(AdoptPlan(item.found, record, target_name, catalog_hashes(record)))
    for plan in plans:
        action = "would adopt" if args.dry_run else "adopt"
        shown = scope.display(plan.found.path)
        target = f"\t{plan.target_name}" if plan.target_name is not None else ""
        print(
            f"{action}\t{plan.record.canonical_id}\t{shown}{target}"
            f"{_version_column(plan.record.bundle.version)}"
        )
    if problems:
        label = "skip" if args.all else "error"
        for _, message in problems:
            print(f"{label}: {message}", file=sys.stderr)
        if not args.all:
            print("nothing was adopted", file=sys.stderr)
            return max(code for code, _ in problems)
    if not plans:
        if args.all:
            print("(no identical unmanaged skills to adopt)")
        return 0
    print(f"source: {_source_description(source)}", file=sys.stderr)
    if args.dry_run:
        return 0
    execute_adopt(
        root,
        plans,
        source.descriptor,
        policy,
        state_dir=state_dir,
        relativize_source=not scope.is_global,
    )
    record_skill_changes(
        scope,
        (
            SkillChange(
                "adopt",
                plan.record.canonical_id,
                "copy",
                source.descriptor,
                plan.record.version,
            )
            for plan in plans
        ),
    )
    return 0
