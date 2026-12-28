"""`status`: whether managed skills, hooks, and templates are current, without changing anything.

For one scope (the CWD, ``--project-dir``, ``--global``) or every scope in the
projects ledger (``--all-projects``), each managed entry gets one state:

- ``missing``: the install directory, link, or every hook file is gone
- ``drifted``: installed files differ from the manifest (store entries are
  checked against the store's own manifest), a link points elsewhere, or a
  hook registration was edited or removed
- ``source-mismatch``: the configured source differs from the recorded one
  (``skills update`` / ``hooks update`` would skip the entry)
- ``not-in-catalog``: the source no longer publishes it
- ``outdated``: the source has different content (``a -> b``, or
  ``content changed`` when the version is the same)
- ``up-to-date``
- ``intact`` (``--offline`` only): files match the manifest; the source was not read
- ``needs-missing``: a skill or hook that a managed skill needs is not installed
  (a row of its own, named after what is missing; see docs/needs.md)
- ``bundle-missing``: a skill or hook that an installed template comes with is not
  installed (a row of its own; the template works without it, so not a problem)
- ``interrupted``: a transaction journal is left in the scope (or in the store a
  link points into); the entries are not judged

Templates are judged from skill-tools.templates.lock by version and hashes, never
by source. They use ``missing`` / ``not-in-catalog`` / ``outdated`` / ``up-to-date`` /
``intact`` and

- ``conflict``: files changed on both sides are still unsettled
- ``customized``: current, with files changed here (expected, so not a problem)
- ``unreadable``: the lock itself cannot be used

Nothing is written: no journal recovery, no lock, no ledger touch. The
decisions reuse the same tests as ``skills update`` / ``hooks update``
(``copy_entry_drift``, ``bundle_file_hashes``, ``_entry_matches_source``,
``expected_hook_entry``) without applying them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from ..catalog import discover_catalog
from ..fs_links import is_link_like, link_target, same_path
from ..hooks.catalog import load_hook_catalog
from ..hooks.install import HookTarget, expected_hook_entry
from ..hooks.registration_records import registration_label, remove_recorded
from ..hooks.registrars import RegistrationDocument
from ..install.state import _journal_path, load_project_manifest
from ..install.manifest import MANIFEST_RELATIVE_PATH, hook_file_paths
from ..install.lockfile import lock_source
from ..install.manifest_entries import bundle_file_hashes
from ..install.manifest_verify import (
    copy_entry_drift,
    link_install_path,
    link_store_root,
    resolve_install_path,
)
from ..install.scope import InstallScope, resolve_scope
from ..install.store import Store
from ..install.store_keys import entry_relative_path
from ..install.store_links import find_store_record, load_store_manifest
from ..models import (
    SkillRecord,
    InstallError,
    SkillToolsError,
)
from ..needs.bundle import bundle_roots, missing_parts
from ..needs.check import HOOK, MissingNeed, installed_skills
from ..projects.fleet import (
    SCOPE_OK,
    FleetScope,
    SourceCache,
    exit_code_for,
    ledger_scopes,
    refuse_global_overrides,
)
from ..repo_notes import is_note_path, project_records
from ..templates.catalog import load_template_catalog, parse_version
from ..templates.install import local_changes, upstream_hashes
from ..templates.lock import (
    KINDS,
    TEMPLATE_LOCK_NAME,
    has_template_lock,
    load_template_lock,
    tracked_kinds,
)
from .bundle_notice import bundle_fix_command
from .arguments import (
    _examples,
    _add_runtime_arguments,
    _add_scope_arguments,
    _entry_matches_source,
    _load_runtime_config,
    _source_description,
)
from .needs_notice import SupportCheck, find_missing, fix_command, hook_support

UP_TO_DATE = "up-to-date"
OUTDATED = "outdated"
DRIFTED = "drifted"
MISSING = "missing"
NOT_IN_CATALOG = "not-in-catalog"
SOURCE_MISMATCH = "source-mismatch"
INTACT = "intact"
INTERRUPTED = "interrupted"
NEEDS_MISSING = "needs-missing"
BUNDLE_MISSING = "bundle-missing"
CONFLICT = "conflict"
CUSTOMIZED = "customized"
UNREADABLE = "unreadable"
FINE_STATES = frozenset({UP_TO_DATE, INTACT, CUSTOMIZED})
SCOPE_ERROR = "error"
_KIND_ORDER = ("skill", "hook", "template")
ATTENTION_EXIT_CODE = 5


def _add_status_command(commands) -> None:
    parser = commands.add_parser(
        "status",
        help="show whether managed skills, hooks, and templates are up to date, changed, or gone "
        "(changes nothing)",
        description=(
            "List every managed skill, hook, and template with its state, using the checks of `skills "
            "update` / `hooks update` without applying them. Changes nothing: no journal "
            "recovery, no lock, no ledger update.\n\n"
            "States: up-to-date; outdated (`1.0.0 -> 1.1.0`, or `content changed`); drifted "
            "(files differ from the manifest, a link points elsewhere, or a hook registration "
            "was edited); missing; not-in-catalog; source-mismatch (`skills update` skips it); "
            "intact (with --offline, which only checks files against the manifest). A scope "
            "with an interrupted transaction shows `interrupted`.\n\n"
            "needs-missing is a row for a skill or hook that a managed skill needs but that is not "
            "installed here or user-wide, with the command that installs it; list it under "
            "needs.skip in the config to do without it (docs/needs.md).\n\n"
            "bundle-missing is a row for a skill or hook that an installed template comes with but "
            "that is not installed, with the command that adds it. The template works without it, "
            "so it does not need attention; needs.skip hides it. Not judged with --offline.\n\n"
            "Templates (from skill-tools.templates.lock; the source they came from does not matter) "
            "also have: conflict (files changed on both sides are unsettled) and customized (current, "
            "with files changed here; does not need attention).\n\n"
            "Output is TSV (kind, id, path, state, detail) with a `summary:` on stderr; "
            "--all-projects adds a scope column and refuses --config / --source / --repo / "
            "--github-* (each project reads its own config). Exit 0 whenever the list is "
            "printed; with --exit-code, 5 when anything needs attention."
        ),
        epilog=_examples(
            "skill-tools status",
            "skill-tools status --offline",
            "skill-tools status --all-projects --exit-code",
        ),
    )
    _add_runtime_arguments(parser)
    _add_scope_arguments(parser, global_option=True, all_projects=True)
    parser.add_argument("--json", action="store_true", help="write the result as JSON")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="do not read the source: only check installed files against the manifest",
    )
    parser.add_argument(
        "--exit-code",
        action="store_true",
        help=f"exit {ATTENTION_EXIT_CODE} when any entry is not up to date, something needed is missing, "
        "(or a scope has an interrupted transaction)",
    )


@dataclass
class EntryStatus:
    kind: str  # "skill" | "hook" | "template"
    id: str
    path: str
    state: str
    detail: str = ""
    agent: str | None = None
    target: str | None = None
    mode: str | None = None
    installed_version: str | None = None
    available_version: str | None = None
    modified: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"kind": self.kind, "id": self.id}
        if self.kind == "hook":
            payload["agent"] = self.agent
            payload["installDir"] = self.path
        elif self.kind == "template":
            payload["installTo"] = self.path
            payload["installedVersion"] = self.installed_version
            payload["availableVersion"] = self.available_version
            payload["conflicts"] = self.conflicts
        else:
            payload["target"] = self.target
            payload["installPath"] = self.path
            payload["mode"] = self.mode
            payload["installedVersion"] = self.installed_version
            payload["availableVersion"] = self.available_version
        payload["state"] = self.state
        payload["modified"] = self.modified
        payload["missing"] = self.missing
        payload["detail"] = self.detail or None
        return payload


@dataclass
class ScopeReport:
    label: str
    kind: str
    root: Path | None
    status: str = SCOPE_OK
    detail: str = ""
    error_code: int = 0
    source: str | None = None
    entries: list[EntryStatus] = field(default_factory=list)
    missing: list[tuple[MissingNeed, str]] = field(default_factory=list)
    """What the managed skills need and lack, each with the command that installs it."""
    bundle_missing: list[tuple[MissingNeed, str]] = field(default_factory=list)
    """The same for what the installed templates come with."""

    def needs_attention(self) -> bool:
        return (
            self.status == INTERRUPTED
            or bool(self.missing)
            or any(item.state not in FINE_STATES for item in self.entries)
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "scope": self.kind,
            "root": None if self.root is None else str(self.root),
            "status": self.status,
            "detail": self.detail or None,
            "source": self.source,
            "skills": [item.to_json() for item in self.entries if item.kind == "skill"],
            "hooks": [item.to_json() for item in self.entries if item.kind == "hook"],
            "templates": [item.to_json() for item in self.entries if item.kind == "template"],
            "needs": [
                {
                    "kind": need.kind,
                    "name": need.name,
                    "agent": need.agent,
                    "neededBy": list(need.needed_by),
                    "state": NEEDS_MISSING,
                    "fix": fix,
                }
                for need, fix in self.missing
            ],
            "bundles": [
                {
                    "kind": need.kind,
                    "name": need.name,
                    "agent": need.agent,
                    "templates": [name.removeprefix("the template ") for name in need.needed_by],
                    "state": BUNDLE_MISSING,
                    "fix": fix,
                }
                for need, fix in self.bundle_missing
            ],
        }


def _drift_detail(modified: list[str], missing: list[str]) -> str:
    parts = [
        f"{label}: {', '.join(paths)}"
        for label, paths in (("modified", modified), ("missing", missing))
        if paths
    ]
    return "; ".join(parts)


@dataclass
class _StoreCheck:
    """A store entry judged once, however many links (in however many projects) use it."""

    state: str | None  # None: intact
    detail: str = ""
    entry: dict | None = None
    modified: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def _only_notes_differ(recorded: Mapping[str, str], current: Mapping[str, str]) -> bool:
    return all(is_note_path(path) for path, _ in recorded.items() ^ current.items())


class _Checker:
    """Judges entries; caches store checks and bundle hashes across scopes."""

    def __init__(self, args: argparse.Namespace, cwd: Path) -> None:
        self.args = args
        self.cwd = cwd
        self.sources = SourceCache()
        self.stores: dict[tuple[str, str], _StoreCheck] = {}
        self.store_manifests: dict[str, dict | Exception] = {}
        # The files are part of the key: projects differ in the repo notes they get.
        self.hashes: dict[tuple, dict[str, str]] = {}
        self.project_catalogs: dict[Path, dict[str, SkillRecord]] = {}
        self.templates: dict[tuple[str, str], dict[str, dict[str, str]]] = {}

    # -- scopes ---------------------------------------------------------------

    def scope(self, scope: InstallScope, label: str) -> ScopeReport:
        report = ScopeReport(label, scope.kind, None if scope.is_global else scope.root)
        journal = _journal_path(scope.root, state_dir=scope.state_dir)
        if os.path.lexists(journal):
            report.status = INTERRUPTED
            report.detail = (
                f"an interrupted transaction is left in {journal}; the next managed command "
                "there recovers it"
            )
            return report
        manifest = load_project_manifest(scope.root, state_dir=scope.state_dir)
        templates = self.template_entries(scope, report)
        if not manifest["entries"] and not manifest["hooks"] and not templates:
            return report
        config = source = None
        if not self.args.offline:
            config = _load_runtime_config(self.args, self.cwd, scope=scope)
            source = self.sources.source(config)
        for entry in manifest["entries"]:
            report.entries.append(self.skill(scope, entry, config, source))
        documents: dict[str, RegistrationDocument | InstallError] = {}
        for entry in manifest["hooks"]:
            report.entries.append(self.hook(scope, entry, config, source, documents))
        for entry in templates:
            report.entries.append(self.template(scope, entry, config, source))
        report.entries.sort(key=lambda item: _KIND_ORDER.index(item.kind))
        self.needs(scope, manifest, config, report)
        if source is not None and templates:
            self.bundles(scope, manifest, templates, config, report)
        if source is not None:
            report.source = _source_description(source)
        return report

    def needs(self, scope: InstallScope, manifest: dict, config, report: ScopeReport) -> None:
        """Add what the managed skills lack; the config is read even with --offline."""

        skills = installed_skills(scope, manifest["entries"])
        if not any(skill.needs.skills or skill.needs.hooks for skill in skills):
            return
        if config is None:
            config = _load_runtime_config(self.args, self.cwd, scope=scope)

        supports = self.hook_support(config)
        missing = find_missing(scope, config, skills, manifest["hooks"], supports)
        report.missing = [(need, fix_command(scope, need)) for need in missing]

    def hook_support(self, config) -> SupportCheck:
        def read_hooks():
            # Offline nobody knows which agents have the hook, so it is reported for all.
            if self.args.offline:
                return ()
            return self.sources.catalog(
                config, "hooks", lambda src: {h.id: h for h in load_hook_catalog(src)}
            ).values()

        return hook_support(read_hooks)

    def template_catalog(self, config) -> dict:
        return self.sources.catalog(
            config, "templates", lambda src: {t.name: t for t in load_template_catalog(src)}
        )

    def bundles(
        self, scope: InstallScope, manifest: dict, templates: list[dict], config, report
    ) -> None:
        """Add what the installed templates come with, except what a skill needs anyway."""

        keys = [(entry["installTo"], entry["name"]) for entry in templates]
        roots = bundle_roots(config, self.template_catalog(config), keys)
        reported = {(need.kind, need.name, need.agent) for need, _ in report.missing}
        report.bundle_missing = [
            (need, bundle_fix_command(scope, root))
            for need, root in missing_parts(
                scope, config, roots, manifest, self.hook_support(config)
            )
            if (need.kind, need.name, need.agent) not in reported
        ]

    # -- skills ---------------------------------------------------------------

    def skill(self, scope: InstallScope, entry: dict, config, source) -> EntryStatus:
        mode = entry.get("mode", "copy")
        status = EntryStatus(
            "skill",
            entry["canonicalId"],
            _display(scope, entry["installPath"]),
            INTACT,
            target=entry["target"],
            mode=mode,
            installed_version=entry.get("version"),
        )
        store: _StoreCheck | None = None
        if mode == "link":
            store = self._link_disk(scope, entry, status)
            if store is not None and store.entry is not None:
                status.installed_version = store.entry.get("version", status.installed_version)
        else:
            self._copy_disk(scope, entry, status)
        if status.state != INTACT or source is None:
            return status
        if not _entry_matches_source(entry, source, scope.root):
            status.state = SOURCE_MISMATCH
            status.detail = "the configured source differs from the recorded one"
            return status
        records = self.sources.catalog(
            config, "skills", lambda src: {r.canonical_id: r for r in discover_catalog(src)}
        )
        record = records.get(entry["canonicalId"])
        if record is None:
            status.state = NOT_IN_CATALOG
            status.detail = "the source no longer publishes this skill"
            return status
        status.available_version = record.version
        if mode == "link":
            assert store is not None and store.entry is not None
            expected = entry_relative_path(source.descriptor, record.bundle)
            if expected.casefold() != entry["store"].casefold():
                status.state = SOURCE_MISMATCH
                status.detail = (
                    f"the configured source maps it to store entry {expected}, not "
                    f"{entry['store']}; reinstall with `skills install --overwrite`"
                )
                return status
            configured = Store.from_config(config).root
            base = link_store_root(link_install_path(scope.root, entry), entry)
            if base is not None and not same_path(base, configured):
                status.state = DRIFTED
                status.detail = (
                    f"the link points into {base}, not into the configured store {configured}"
                )
                return status
            recorded = store.entry["files"]
        else:
            recorded = entry["files"]
        bundle = record.bundle
        if mode != "link":
            bundle = self.project_catalog(scope, config, records)[record.canonical_id].bundle
        key = (SourceCache.key(config), record.canonical_id, bundle.files)
        if key not in self.hashes:
            self.hashes[key] = bundle_file_hashes(source, bundle)
        if self.hashes[key] == recorded:
            status.state = UP_TO_DATE
            return status
        status.state = OUTDATED
        old, new = status.installed_version, record.version
        if old != new:
            status.detail = f"{old or '(none)'} -> {new or '(none)'}"
        elif _only_notes_differ(recorded, self.hashes[key]):
            status.detail = "repo notes changed"
        else:
            status.detail = "content changed"
        return status

    def project_catalog(
        self, scope: InstallScope, config, records: Mapping[str, SkillRecord]
    ) -> dict[str, SkillRecord]:
        """The catalog with the repo notes this scope gets."""

        if scope.root not in self.project_catalogs:
            placed = project_records(records.values(), config, scope)
            self.project_catalogs[scope.root] = {item.canonical_id: item for item in placed}
        return self.project_catalogs[scope.root]

    def _copy_disk(self, scope: InstallScope, entry: dict, status: EntryStatus) -> None:
        try:
            target = resolve_install_path(scope.root, entry)
            if not target.is_dir():
                status.state = MISSING
                status.detail = "the install directory is gone"
                return
            modified, missing = copy_entry_drift(target, entry)
        except InstallError as exc:
            status.state = DRIFTED
            status.detail = str(exc)
            return
        if modified or missing:
            status.state = DRIFTED
            status.modified, status.missing = modified, missing
            status.detail = _drift_detail(modified, missing)

    def _link_disk(
        self, scope: InstallScope, entry: dict, status: EntryStatus
    ) -> _StoreCheck | None:
        try:
            link = link_install_path(scope.root, entry)
        except InstallError as exc:
            status.state, status.detail = DRIFTED, str(exc)
            return None
        if not os.path.lexists(link):
            status.state, status.detail = MISSING, "the link is gone"
            return None
        if not is_link_like(link):
            status.state = DRIFTED
            status.detail = "the link was replaced by a real directory or file"
            return None
        base = link_store_root(link, entry)
        if base is None:
            status.state = DRIFTED
            status.detail = f"the link points at {link_target(link)}, not at {entry['store']}"
            return None
        check = self._store_entry(base, entry["store"])
        if check.state is not None:
            status.state, status.detail = check.state, check.detail
            status.modified, status.missing = list(check.modified), list(check.missing)
        return check

    def _store_entry(self, base: Path, store_path: str) -> _StoreCheck:
        key = (str(base).casefold(), store_path.casefold())
        if key not in self.stores:
            self.stores[key] = self._judge_store_entry(base, store_path)
        return self.stores[key]

    def _judge_store_entry(self, base: Path, store_path: str) -> _StoreCheck:
        state_dir = base / MANIFEST_RELATIVE_PATH.parent
        if os.path.lexists(_journal_path(base, state_dir=state_dir)):
            return _StoreCheck(
                INTERRUPTED, f"the skill store {base} has an interrupted transaction"
            )
        directory = base.joinpath(*PurePosixPath(store_path).parts)
        if not directory.is_dir():
            return _StoreCheck(MISSING, f"the store entry {store_path} is gone")
        manifest = self.store_manifests.get(str(base).casefold())
        if manifest is None:
            try:
                manifest = load_store_manifest(base)
            except (InstallError, OSError) as exc:
                manifest = exc
            self.store_manifests[str(base).casefold()] = manifest
        if isinstance(manifest, Exception):
            return _StoreCheck(DRIFTED, f"the store manifest is unreadable: {manifest}")
        record = find_store_record(manifest, store_path)
        if record is None:
            return _StoreCheck(DRIFTED, f"the store manifest has no entry {store_path}")
        try:
            modified, missing = copy_entry_drift(directory.resolve(), record)
        except InstallError as exc:
            return _StoreCheck(DRIFTED, str(exc), record)
        if modified or missing:
            detail = f"store entry {store_path}: {_drift_detail(modified, missing)}"
            return _StoreCheck(DRIFTED, detail, record, modified, missing)
        return _StoreCheck(None, entry=record)

    # -- hooks ----------------------------------------------------------------

    def hook(
        self,
        scope: InstallScope,
        entry: dict,
        config,
        source,
        documents: dict[str, RegistrationDocument | InstallError],
    ) -> EntryStatus:
        status = EntryStatus(
            "hook",
            entry["hookId"],
            _display(scope, entry["installDir"]),
            INTACT,
            agent=entry["agent"],
        )
        self._hook_disk(scope, entry, status, documents)
        if status.state != INTACT or source is None:
            return status
        if not _entry_matches_source(entry, source, scope.root):
            status.state = SOURCE_MISMATCH
            status.detail = "the configured source differs from the recorded one"
            return status
        catalog = self.sources.catalog(
            config, "hooks", lambda src: {h.id: h for h in load_hook_catalog(src)}
        )
        hook = catalog.get(entry["hookId"])
        spec = hook.agent(entry["agent"]) if hook is not None else None
        if hook is None or spec is None:
            status.state = NOT_IN_CATALOG
            status.detail = "the source no longer publishes this hook for this agent"
            return status
        expected = expected_hook_entry(
            source,
            HookTarget(hook, spec, entry["installDir"]),
            config.hooks,
            global_scope=scope.is_global,
            home=scope.root,
        )
        recorded = {key: value for key, value in entry.items() if key != "source"}
        if recorded == expected:
            status.state = UP_TO_DATE
        else:
            status.state = OUTDATED
            status.detail = "content changed"
        return status

    def _hook_disk(
        self,
        scope: InstallScope,
        entry: dict,
        status: EntryStatus,
        documents: dict[str, RegistrationDocument | InstallError],
    ) -> None:
        modified, missing = self._hook_file_changes(scope, entry)
        if entry["files"] and len(missing) == len(entry["files"]):
            status.state, status.detail = MISSING, "every hook file is gone"
            status.missing = missing
            return
        changed = self._changed_registrations(scope, entry, documents)
        if modified or missing or changed:
            status.state = DRIFTED
            status.modified, status.missing = modified, missing
            parts = [_drift_detail(modified, missing)] if modified or missing else []
            if changed:
                parts.append(f"registration changed or missing: {', '.join(changed)}")
            status.detail = "; ".join(parts)

    @staticmethod
    def _hook_file_changes(scope: InstallScope, entry: dict) -> tuple[list[str], list[str]]:
        modified: list[str] = []
        missing: list[str] = []
        paths = hook_file_paths(entry)
        for path, digest in zip(paths, entry["files"].values(), strict=True):
            target = scope.root / path
            relative = path.removeprefix(f"{entry['installDir']}/")
            try:
                if is_link_like(target) or not target.is_file():
                    missing.append(relative)
                elif hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                    modified.append(relative)
            except OSError:
                missing.append(relative)
        return modified, missing

    def _changed_registrations(
        self,
        scope: InstallScope,
        entry: dict,
        documents: dict[str, RegistrationDocument | InstallError],
    ) -> list[str]:
        changed: list[str] = []
        for registration in entry["registrations"]:
            document = self._document(scope, entry["agent"], registration["file"], documents)
            where = registration_label(
                registration["file"], registration["event"], registration["matcher"]
            )
            try:
                found = not isinstance(document, InstallError) and remove_recorded(
                    document, entry["hookId"], registration
                )
            except InstallError:  # valid JSON of the wrong shape, such as ``{"hooks": []}``
                found = False
            if not found:
                changed.append(where)
        return changed

    # -- templates ------------------------------------------------------------

    @staticmethod
    def template_entries(scope: InstallScope, report: ScopeReport) -> list[dict]:
        """The recorded templates; an unusable lock is a row of its own, not a failure."""

        if scope.is_global or not has_template_lock(scope.root):
            return []
        try:
            return list(load_template_lock(scope.root).values())
        except InstallError as exc:
            row = EntryStatus("template", "-", TEMPLATE_LOCK_NAME, UNREADABLE, str(exc))
            report.entries.append(row)
            return []

    def template(self, scope: InstallScope, entry: dict, config, source) -> EntryStatus:
        status = EntryStatus(
            "template",
            entry["name"],
            entry["installTo"],
            INTACT,
            installed_version=entry["version"],
            conflicts=list(entry["conflicts"]),
        )
        try:
            status.modified, status.missing = local_changes(scope.root, entry)
        except InstallError as exc:
            status.state, status.detail = DRIFTED, str(exc)
            return status
        tracked = tracked_kinds(entry)
        if tracked and len(status.missing) == len(tracked):
            status.state, status.detail = MISSING, "every file of the template is gone"
            return status
        if entry["conflicts"]:
            status.state = CONFLICT
            status.detail = ", ".join(entry["conflicts"])
            return status
        customized = bool(status.modified or status.missing)
        status.state = CUSTOMIZED if customized else INTACT
        status.detail = _drift_detail(status.modified, status.missing)
        if source is None:
            return status
        template = self.template_catalog(config).get(entry["name"])
        if template is None:
            status.state = NOT_IN_CATALOG
            status.detail = "the source no longer publishes this template"
            return status
        status.available_version = template.version
        old, new = parse_version(entry["version"]), parse_version(template.version)
        if new > old:
            status.state, status.detail = OUTDATED, f"{entry['version']} -> {template.version}"
            return status
        status.state = CUSTOMIZED if customized else UP_TO_DATE
        if new < old:
            note = f"the source has the older {template.version}"
            status.detail = "; ".join(item for item in (status.detail, note) if item)
        elif not self._same_template(entry, template, config, source):
            status.state, status.detail = OUTDATED, "content changed"
        return status

    def _same_template(self, entry: dict, template, config, source) -> bool:
        origin = lock_source(source.descriptor)
        if origin["type"] != "local" and entry["source"] == origin:
            return True  # the very commit it was taken from; saves reading its files
        key = (SourceCache.key(config), template.name)
        if key not in self.templates:
            self.templates[key] = upstream_hashes(template, source)
        return all(self.templates[key][kind] == entry[kind] for kind in KINDS)

    @staticmethod
    def _document(
        scope: InstallScope,
        agent: str,
        relative: str,
        documents: dict[str, RegistrationDocument | InstallError],
    ) -> RegistrationDocument | InstallError:
        key = relative.casefold()
        if key not in documents:
            path = scope.root / relative
            try:
                if is_link_like(path) or (path.exists() and not path.is_file()):
                    raise InstallError(f"registration file is not a regular file: {path}")
                raw = path.read_bytes() if path.is_file() else None
                documents[key] = RegistrationDocument(agent, relative, raw)
            except InstallError as exc:
                documents[key] = exc
            except OSError as exc:
                documents[key] = InstallError(str(exc))
        return documents[key]


def _display(scope: InstallScope, relative: str) -> str:
    return f"~/{relative}" if scope.is_global else relative


# -- output -----------------------------------------------------------------


def _print_text(reports: list[ScopeReport], *, fleet: bool) -> None:
    rows: list[list[str]] = []
    for report in reports:
        prefix = [report.label] if fleet else []
        if report.status != SCOPE_OK:
            rows.append([*prefix, "scope", "-", "-", report.status, report.detail])
            continue
        for item in report.entries:
            identifier = f"{item.id} ({item.agent})" if item.kind == "hook" else item.id
            rows.append([*prefix, item.kind, identifier, item.path, item.state, item.detail])
        for state, verb, missing in (
            (NEEDS_MISSING, "needed by", report.missing),
            (BUNDLE_MISSING, "comes with", report.bundle_missing),
        ):
            for need, fix in missing:
                identifier = f"{need.name} ({need.agent})" if need.kind == HOOK else need.name
                detail = f"{verb} {', '.join(need.needed_by)}; run `{fix}`"
                rows.append([*prefix, need.kind, identifier, "-", state, detail])
    if not rows:
        print("(no managed skills, hooks, or templates)")
        return
    header = ["kind", "id", "path", "state", "detail"]
    print("\t".join((["scope"] if fleet else []) + header))
    for row in rows:
        print("\t".join(row))


def _summary(reports: list[ScopeReport]) -> str:
    counts: dict[str, int] = {}
    for report in reports:
        for item in report.entries:
            counts[item.state] = counts.get(item.state, 0) + 1
        for state, missing in (
            (NEEDS_MISSING, report.missing),
            (BUNDLE_MISSING, report.bundle_missing),
        ):
            if missing:
                counts[state] = counts.get(state, 0) + len(missing)
    if not counts:
        return "no managed entries"
    return ", ".join(f"{count} {state}" for state, count in sorted(counts.items()))


def _command_status(args: argparse.Namespace, cwd: Path) -> int:
    checker = _Checker(args, cwd)
    fleet = bool(getattr(args, "all_projects", False))
    reports: list[ScopeReport] = []
    error_code = 0
    if fleet:
        refuse_global_overrides(args)
        for item in ledger_scopes():
            reports.append(_fleet_report(checker, item))
            error_code = max(error_code, reports[-1].error_code)
    else:
        scope = resolve_scope(args, cwd)
        label = "~ (global)" if scope.is_global else str(scope.root)
        reports.append(checker.scope(scope, label))
    if args.json:
        print(json.dumps({"scopes": [r.to_json() for r in reports]}, ensure_ascii=False, indent=2))
    else:
        if fleet and not reports:
            print("(no recorded projects; run `skill-tools projects scan <dir>` to add them)")
        else:
            _print_text(reports, fleet=fleet)
        for source in dict.fromkeys(r.source for r in reports if r.source):
            print(f"source: {source}", file=sys.stderr)
        print(f"summary: {_summary(reports)}", file=sys.stderr)
    for report in reports:
        if report.status == SCOPE_ERROR:
            print(f"error: {report.label}: {report.detail}", file=sys.stderr)
    if error_code:
        return error_code
    if args.exit_code and any(report.needs_attention() for report in reports):
        return ATTENTION_EXIT_CODE
    return 0


def _fleet_report(checker: _Checker, item: FleetScope) -> ScopeReport:
    """One ledger scope; its failures become an ``error`` row instead of stopping the walk."""

    if item.scope is None or item.status != SCOPE_OK:
        kind = "global" if item.entry.root is None else "project"
        return ScopeReport(item.label, kind, item.entry.root, status=item.status)
    try:
        return checker.scope(item.scope, item.label)
    except (SkillToolsError, OSError) as exc:
        report = ScopeReport(item.label, item.scope.kind, item.entry.root, status=SCOPE_ERROR)
        report.detail = str(exc)
        report.error_code = exit_code_for(exc)
        return report
