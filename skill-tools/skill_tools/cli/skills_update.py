"""`skills update`, and the update plan shared with `skills sync`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ..catalog import discover_catalog
from ..config import create_source
from ..install.installer import execute_install, record_entry_versions
from ..install.manifest_entries import bundle_file_hashes
from ..install.manifest_verify import (
    install_path_of,
    installation_missing,
    verify_entry,
    verify_link_entry,
)
from ..install.plan import InstallPlan
from ..install.scope import (
    InstallScope,
    ensure_outside_store,
    ensure_project_root_allowed,
)
from ..install.store import Store
from ..install.store_keys import Referrer, entry_relative_path
from ..models import (
    InstallError,
    SkillBundle,
)
from ..projects.fleet import (
    SourceCache,
)
from .arguments import (
    _entry_matches_source,
    _load_runtime_config,
)
from .needs_notice import warn_missing_after_update
from .recording import SkillChange, record_skill_changes
from .skills_common import (
    _managed_entries,
    _missing_hint,
    _print_unmanaged_notice,
    _select_managed_entries,
    _version_change,
    _version_column,
)


@dataclass
class _UpdatePlan:
    """What an update would change; built (and printed) before anything is written."""

    plans: list[InstallPlan] = field(default_factory=list)
    copied: list[dict] = field(default_factory=list)
    link_bundles: dict[str, SkillBundle] = field(default_factory=dict)
    link_referrers: list[Referrer] = field(default_factory=list)
    shown_links: list[tuple[dict, Path, str | None]] = field(default_factory=list)
    # Unchanged skills whose recorded version differs (recorded before versions
    # existed): only the manifests are rewritten, never the files.
    project_versions: dict[str, str | None] = field(default_factory=dict)
    store_versions: dict[str, str | None] = field(default_factory=dict)

    @property
    def changes(self) -> bool:
        return bool(self.plans or self.link_bundles)


def _entries_matching_source(
    selected: Sequence[dict], source, root: Path, *, explicit: bool
) -> tuple[dict, ...]:
    """Entries recorded from the configured source; the rest warn (or stop when named)."""

    matching = tuple(entry for entry in selected if _entry_matches_source(entry, source, root))
    for entry in selected:
        if entry not in matching:
            if explicit:
                raise InstallError(
                    f"configured source does not match managed entry {entry['canonicalId']}; "
                    "refusing an implicit source switch"
                )
            print(
                f"warning: source changed for {entry['canonicalId']}; not updating it",
                file=sys.stderr,
            )
    return matching


def _command_update(
    args: argparse.Namespace,
    cwd: Path,
    scope: InstallScope,
    *,
    sources: SourceCache | None = None,
) -> int:
    ensure_project_root_allowed(scope, "skills update")
    selected = _select_managed_entries(_managed_entries(scope), args.skills)
    if not selected:
        print("(no managed skills)")
        return 0
    config = _load_runtime_config(args, cwd, scope=scope)
    ensure_outside_store(scope, config.store.path)
    source = create_source(config) if sources is None else sources.source(config)
    matching = _entries_matching_source(selected, source, scope.root, explicit=bool(args.skills))
    if not matching:
        return 0
    catalog = (
        discover_catalog(source)
        if sources is None
        else sources.catalog(config, "skills", discover_catalog)
    )
    plan = _plan_update(scope, config, source, catalog, matching, args.force, args.dry_run)
    if not args.dry_run:
        _apply_update(scope, config, source, plan, args.force)
    matched = {entry["canonicalId"] for entry in matching}
    updated = {item.canonical_id: item for item in catalog if item.canonical_id in matched}
    warn_missing_after_update(scope, config, source, sources, updated)
    return 0


def _plan_update(
    scope: InstallScope,
    config,
    source,
    catalog,
    matching: Sequence[dict],
    force: bool,
    dry_run: bool,
) -> _UpdatePlan:
    """Check drift and print the updates of ``matching``; nothing is written."""

    root = scope.root
    records = {record.canonical_id: record for record in catalog}
    plan = _UpdatePlan()
    store = Store.from_config(config)
    store_entries = (
        {item.store_path.casefold(): item for item in store.list_entries()}
        if any(entry["mode"] == "link" for entry in matching)
        else {}
    )
    action = "would update" if dry_run else "update"
    for entry in matching:
        record = records.get(entry["canonicalId"])
        if record is None:
            print(
                f"warning: {entry['canonicalId']} is no longer in the catalog; keeping installed files",
                file=sys.stderr,
            )
            continue
        gone = installation_missing(root, entry)
        if gone and (entry["mode"] == "link" or not force):
            what = "link" if entry["mode"] == "link" else "directory"
            raise InstallError(
                f"managed skill {what} is missing: {scope.display(install_path_of(root, entry))}; "
                f"{_missing_hint(entry)}"
            )
        if entry["mode"] == "link":
            link = verify_link_entry(root, entry, store_root=store.root, force=force)
            expected = entry_relative_path(source.descriptor, record.bundle)
            if expected.casefold() != entry["store"].casefold():
                raise InstallError(
                    f"managed link {entry['installPath']} points at store entry {entry['store']}, "
                    f"but the configured source maps it to {expected}; reinstall it with "
                    "`skills install --overwrite`"
                )
            store_entry = store_entries.get(entry["store"].casefold())
            if store_entry is not None and _unchanged(
                source, record.bundle, store.root, store_entry.entry
            ):
                version = record.version
                print(
                    f"unchanged\t{entry['canonicalId']}\t{scope.display(link)}"
                    f"{_version_column(version)}"
                )
                if store_entry.entry.get("version") != version:
                    plan.store_versions[store_entry.store_path] = version
                if entry.get("version") != version:
                    plan.project_versions[entry["installPath"]] = version
                continue
            # One refresh per store entry, however many links select it.
            plan.link_bundles.setdefault(entry["store"].casefold(), record.bundle)
            plan.link_referrers.append(
                Referrer(root, entry["installPath"], entry["canonicalId"], entry["store"])
            )
            plan.shown_links.append((entry, link, record.version))
            continue
        target = install_path_of(root, entry) if gone else verify_entry(root, entry, force=force)
        if not gone and _unchanged(source, record.bundle, root, entry):
            print(
                f"unchanged\t{entry['canonicalId']}\t{scope.display(target)}"
                f"{_version_column(record.version)}"
            )
            if entry.get("version") != record.version:
                plan.project_versions[entry["installPath"]] = record.version
            continue
        plan.plans.append(
            InstallPlan(
                bundle=record.bundle,
                target=target,
                target_name=entry["target"],
                overwrite=True,
            )
        )
        plan.copied.append(entry)
        if gone:
            suffix = " (force: the missing directory will be reinstalled)"
        else:
            suffix = " (force: modified managed files will be replaced)" if force else ""
        print(
            f"{action}\t{entry['canonicalId']}\t{scope.display(target)}"
            f"{_version_change(entry.get('version'), record.version)}{suffix}"
        )
        if not gone:
            _print_unmanaged_notice(target, entry, "deleted with the old directory")
    for entry, link, version in plan.shown_links:
        store_entry = store_entries.get(entry["store"].casefold())
        shared = len(store_entry.referrers) if store_entry is not None else 0
        suffix = " (force: store entry contents may be replaced)" if force else ""
        print(
            f"{action}\t{entry['canonicalId']}\t{scope.display(link)}"
            f"{_version_change(entry.get('version'), version)}"
            f"\t(shared: store entry {entry['store']} has {shared} link(s)){suffix}"
        )
    return plan


def _apply_update(scope: InstallScope, config, source, plan: _UpdatePlan, force: bool) -> None:
    root = scope.root
    store = Store.from_config(config)
    if plan.plans:
        execute_install(
            source,
            tuple(plan.plans),
            root,
            overwrite=True,
            managed_entries=tuple(plan.copied),
            force_managed=force,
            state_dir=scope.state_dir,
        )
    if plan.link_bundles:
        # Refreshing the store entry updates every project that links to it; the
        # project links stay as they are. The referrers are re-recorded so a store
        # entry re-created under --force is not garbage collected.
        store.ensure(
            source,
            tuple(plan.link_bundles.values()),
            referrers=plan.link_referrers,
            refresh=True,
            force=force,
        )
        # The links now point at the refreshed contents: record their version too.
        plan.project_versions.update(
            {entry["installPath"]: version for entry, _, version in plan.shown_links}
        )
    if plan.store_versions:
        record_entry_versions(store.root, plan.store_versions, state_dir=store.state_dir)
    if plan.project_versions:
        record_entry_versions(root, plan.project_versions, state_dir=scope.state_dir)
    # A changed link entry is this project's update too; the store refresh itself
    # is not recorded as a store event (that would count the same change twice).
    record_skill_changes(
        scope,
        (
            SkillChange("update", entry["canonicalId"], entry["mode"], source.descriptor, version)
            for entry, version in [
                *((entry, item.bundle.version) for entry, item in zip(plan.copied, plan.plans)),
                *((entry, version) for entry, _, version in plan.shown_links),
            ]
        ),
    )


def _unchanged(source, bundle: SkillBundle, root: Path, entry: dict) -> bool:
    """True when the source bundle equals the recorded copy and the copy has not drifted.

    ``bundle.files`` is the policy-filtered set, so it is compared with the
    manifest record rather than the raw source directory. A drifted copy (only
    reachable here under --force) is never unchanged: --force must restore it.
    """

    if bundle_file_hashes(source, bundle) != entry["files"]:
        return False
    try:
        verify_entry(root, entry)
    except InstallError:
        return False
    return True
