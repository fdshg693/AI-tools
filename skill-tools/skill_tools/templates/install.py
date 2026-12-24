"""Install, update, and remove templates in a project, recorded in skill-tools.templates.lock.

``apply_template_changes`` plans every file against the disk and then commits
the files and the lock together through the shared project lock and journal. The
manifest is passed through unchanged: it does not know templates.

What happens to one file is decided in ``merge.decide``. A conflict never stops
the other files; it stays recorded in the lock until a resolution is given.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from ..fs_links import is_link_like
from ..install.lockfile import LOCKFILE_NAME, lock_source
from ..install.manifest import MANIFEST_RELATIVE_PATH, hook_file_paths
from ..install.state import _project_install_lock, load_project_manifest, manifest_path
from ..install.transaction import execute_file_transaction, recover_transaction
from ..models import CatalogError, InstallError, SourceError, TemplateFile, TemplateRecord
from .catalog import KIND_MANAGED, KIND_SECTIONED, KIND_SEED, parse_version
from .changelog import migration_only, releases_between
from .lock import (
    KINDS,
    TEMPLATE_LOCK_NAME,
    EntryKey,
    child_keys,
    entry_key,
    join_path,
    load_template_lock,
    parent_key,
    render_template_lock,
    tracked_kinds,
)
from .merge import (
    CONFLICT,
    FORGET,
    KEEP,
    MATCH,
    TAKE,
    UNSPLIT,
    content_hash,
    decide,
    file_diff,
    file_hash,
    merged_content,
    normalize,
)

PASSIVE_VERBS = frozenset(
    {"unchanged", "held", "keep", "keep-seed", "seed-changed", "new-seed", "conflict", "match"}
)
"""Verbs that change no file, so ``--dry-run`` prints them without ``would``."""


@dataclass(frozen=True)
class Resolutions:
    """How to settle files, by project-relative path."""

    theirs: frozenset[str] = frozenset()
    ours: frozenset[str] = frozenset()
    local: frozenset[str] = frozenset()
    theirs_all: bool = False

    @property
    def paths(self) -> frozenset[str]:
        return self.theirs | self.ours | self.local


@dataclass(frozen=True)
class FileDifference:
    key: EntryKey
    path: str
    diff: tuple[str, ...]
    note: str = ""


@dataclass(frozen=True)
class TemplateOperation:
    """One template that the project gained, moved to another version, or no longer holds."""

    operation: str
    """``install`` / ``update`` / ``remove``."""
    name: str
    version: str
    """The version now in place (the removed one for ``remove``)."""
    source: Mapping[str, str]


@dataclass
class TemplateChangeSet:
    """What a templates command did (or would do with --dry-run)."""

    actions: list[tuple[str, str, str]] = field(default_factory=list)
    conflicts: list[FileDifference] = field(default_factory=list)
    discarded: list[FileDifference] = field(default_factory=list)
    """Local changes that ``--theirs`` overwrites."""
    releases: list[tuple[str, str]] = field(default_factory=list)
    """``(template name, CHANGELOG text)`` the update passes through."""
    held: list[tuple[str, str]] = field(default_factory=list)
    """``(template name, migration steps)`` of major updates that were not applied."""
    warnings: list[str] = field(default_factory=list)
    operations: list[TemplateOperation] = field(default_factory=list)
    """For the event record: at most one per operation and template, whatever the destinations."""
    changed: bool = False
    created_state: bool = False


def read_project_file(root: Path, relative: str) -> bytes | None:
    """A project file's bytes, None when absent; links and non-files are refused."""

    current = root
    for part in PurePosixPath(relative).parts:
        current = current / part
        if is_link_like(current):
            raise InstallError(f"template path contains a symlink or junction: {current}")
    if not current.exists():
        return None
    if not current.is_file():
        raise InstallError(f"template path is not a regular file: {current}")
    return current.read_bytes()


def upstream_hashes(template: TemplateRecord, source) -> dict[str, dict[str, str]]:
    """The hashes the lock holds once every file of ``template`` has been taken over."""

    result: dict[str, dict[str, str]] = {kind: {} for kind in KINDS}
    for item in template.files:
        content = source.read_file(item.source_path)
        result[item.kind][item.install_path.as_posix()] = file_hash(item.kind, content)
    return result


def local_changes(root: Path, entry: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """``(modified, missing)`` tracked files, relative to the template's destination."""

    modified: list[str] = []
    missing: list[str] = []
    for relative, kind in tracked_kinds(entry).items():
        content = read_project_file(root, join_path(entry["installTo"], relative))
        if content is None:
            missing.append(relative)
        elif file_hash(kind, content) != entry[kind][relative]:
            modified.append(relative)
    return modified, missing


def select_entries(
    entries: Mapping[EntryKey, dict[str, Any]], name: str, to: str | None
) -> EntryKey:
    """The one installation of ``name``; ``to`` picks among several destinations."""

    keys = [key for key in entries if key[1] == name]
    if not keys:
        raise InstallError(
            f"template {name} is not installed here; see `skill-tools templates installed`"
        )
    if to is not None:
        if (to, name) not in entries:
            places = ", ".join(key[0] for key in keys)
            raise InstallError(f"template {name} is not installed at {to} (installed at: {places})")
        return to, name
    if len(keys) > 1:
        places = ", ".join(key[0] for key in keys)
        raise InstallError(f"template {name} is installed at {places}; choose one with --to")
    return keys[0]


class TemplatePlanner:
    """Plans changes to files and lock entries; nothing is written here."""

    def __init__(
        self,
        root: Path,
        manifest: Mapping[str, Any],
        entries: dict[EntryKey, dict[str, Any]],
        *,
        source=None,
        catalog: Sequence[TemplateRecord] = (),
        resolutions: Resolutions | None = None,
    ) -> None:
        self.root = root
        self.manifest = manifest
        self.entries = entries
        self.source = source
        self.catalog = {template.name: template for template in catalog}
        self.resolutions = resolutions or Resolutions()
        self.changes: dict[str, bytes | None] = {}
        self.visited: set[str] = set()
        self.result = TemplateChangeSet()

    # -- commands -------------------------------------------------------------

    def install(self, name: str, to: str | None) -> EntryKey:
        template = self.catalog.get(name)
        if template is None:
            raise CatalogError(f"no template in the catalog matches {name!r}")
        key = (template.install_to.as_posix() if to is None else to, name)
        if key in self.entries:
            raise InstallError(
                f"template {name} is already installed at {key[0]}; use "
                f"`skill-tools templates update {name}` (it takes the same options)"
            )
        self._place(template, key[0], parent=None)
        return key

    def update(self, selected: Sequence[EntryKey], *, major: bool) -> None:
        pending = list(selected)
        for key in pending:  # grows: what a template brought along is updated with it
            pending.extend(child for child in child_keys(self.entries, key) if child not in pending)
        for key in pending:
            if key in self.entries:  # its folder may have been moved under its parent
                self._update(key, major=major)

    def remove(self, key: EntryKey) -> None:
        parent = parent_key(self.entries, key)
        if parent is not None:
            raise InstallError(
                f"template {key[1]} at {key[0]} was installed with {parent[1]} at {parent[0]}; "
                f"remove {parent[1]} instead"
            )
        pending = [key]
        for item in pending:
            pending.extend(child_keys(self.entries, item))
        for item in pending:
            self._remove(self.entries[item])
        removed = [self.entries.pop(item) for item in pending]
        for entry in removed:
            if not self._holds(entry["name"]):
                self._operation("remove", entry)

    def check_resolutions(self) -> None:
        unused = sorted(self.resolutions.paths - self.visited)
        if unused:
            reasons = [f"{name} was held back (add --major)" for name, _ in self.result.held]
            raise InstallError(
                "; ".join(
                    [
                        f"not a file of the templates handled here: {', '.join(unused)}",
                        "give the path from the project root",
                        *reasons,
                        *self.result.warnings,
                    ]
                )
            )

    # -- one template ---------------------------------------------------------

    def _place(self, template: TemplateRecord, to: str, *, parent: str | None) -> None:
        key = (to, template.name)
        if key in self.entries:
            if self.entries[key]["parent"] != parent:
                self.entries[key] = {**self.entries[key], "parent": parent}
                self._action("adopt", template.name, f"{to} (now belongs to {parent})")
            return
        old = self._moved_from(template.name, to)
        if old is not None:
            moved = {**self.entries.pop(old), "installTo": to, "parent": parent}
            self.entries[key] = moved
            self._action("move", template.name, f"{old[0]} -> {to}")
            self._update(key, major=False)
        else:
            entry = {
                "name": template.name,
                "version": template.version,
                "installTo": to,
                "source": lock_source(self.source.descriptor),
                "parent": parent,
                **{kind: {} for kind in KINDS},
                "local": [],
                "conflicts": [],
            }
            self._action("install", template.name, f"{to} ({template.version})")
            if not self._holds(template.name):
                self._operation("install", entry)
            self.entries[key] = self._merge(template, entry, fresh=True)
        self._place_includes(template, to)

    def _place_includes(self, template: TemplateRecord, to: str) -> None:
        for item in template.includes:
            child = self.catalog[item.template]
            self._place(child, join_path(to, item.install_to.as_posix()), parent=template.name)

    def _moved_from(self, name: str, to: str) -> EntryKey | None:
        """The record to carry over when the template's folder was moved to ``to`` by hand."""

        gone = []
        for key, entry in self.entries.items():
            files = [path for kind in KINDS for path in entry[kind]]
            if (
                key[1] == name
                and not any(os.path.lexists(self.root / key[0] / path) for path in files)
                and any((self.root / to / path).is_file() for path in files)
            ):
                gone.append(key)
        return gone[0] if len(gone) == 1 else None

    def _update(self, key: EntryKey, *, major: bool) -> None:
        entry = self.entries[key]
        to, name = key
        template = self.catalog.get(name)
        if template is None:
            self.result.warnings.append(
                f"template {name} is no longer in the source; keeping the installed files"
            )
            return
        old, new = entry["version"], template.version
        before, after = parse_version(old), parse_version(new)
        if after < before:
            self.result.warnings.append(
                f"the source has {name} {new}, older than the installed {old}; not updating it "
                "(is the source clone out of date?)"
            )
            return
        if after[0] > before[0] and not major:
            self._action("held", name, f"{to} ({old} -> {new})")
            steps = [migration_only(item) for item in self._releases(template, old)]
            self.result.held.append((name, "\n\n".join(item for item in steps if item)))
            return
        tracked = tracked_kinds(entry)
        if (
            tracked
            and not self.resolutions.paths
            and all(read_project_file(self.root, join_path(to, path)) is None for path in tracked)
        ):
            self.result.warnings.append(
                f"every file of template {name} is gone from {to}; not updating it. Drop the "
                f"record with `skill-tools templates remove {name} --to {to}`"
            )
            return
        position = len(self.result.actions)
        merged = self._merge(template, entry, fresh=False)
        same = all(merged[item] == entry[item] for item in merged.keys() - {"source"})
        if same:
            merged["source"] = entry["source"]  # a moved commit alone does not change the lock
        self.entries[key] = merged
        wrote = any(verb not in PASSIVE_VERBS for verb, _, _ in self.result.actions[position:])
        if old != new:
            self._operation("update", merged)
            line = ("update", name, f"{to} ({old} -> {new})")
            text = "\n\n".join(self._releases(template, old))
            if text:
                self.result.releases.append((name, text))
        elif same and not wrote:
            line = ("unchanged", name, f"{to} ({new})")
        else:
            settled = all(
                merged[kind].get(path) == digest
                for kind in KINDS
                for path, digest in entry[kind].items()
                if path not in entry["conflicts"]
            )
            line = ("update", name, f"{to} ({new}{'' if settled else ', content changed'})")
        self.result.actions.insert(position, line)
        self._sync_includes(template, key)

    def _sync_includes(self, template: TemplateRecord, key: EntryKey) -> None:
        wanted = {
            (join_path(key[0], item.install_to.as_posix()), item.template)
            for item in template.includes
        }
        for child in child_keys(self.entries, key):
            if child not in wanted:
                self.entries[child] = {**self.entries[child], "parent": None}
                self.result.warnings.append(
                    f"{template.name} no longer includes {child[1]}; {child[0]} is now on its own"
                )
        self._place_includes(template, key[0])

    def _releases(self, template: TemplateRecord, old: str) -> list[str]:
        path = template.directory / "CHANGELOG.md"
        try:
            text = self.source.read_file(path).decode("utf-8")
        except (SourceError, UnicodeDecodeError) as exc:
            self.result.warnings.append(f"could not read {path.as_posix()}: {exc}")
            return []
        return releases_between(text, old, template.version)

    # -- files ----------------------------------------------------------------

    def _merge(
        self, template: TemplateRecord, entry: Mapping[str, Any], *, fresh: bool
    ) -> dict[str, Any]:
        """Plan every file of ``template`` and return the entry that results."""

        to, name = entry["installTo"], entry["name"]
        recorded = {path: (kind, entry[kind][path]) for kind in KINDS for path in entry[kind]}
        merged = {
            **entry,
            "version": template.version,
            "source": lock_source(self.source.descriptor),
            **{kind: {} for kind in KINDS},
            "local": [],
            "conflicts": [],
        }
        used = self._used_paths((to, name))
        for item in sorted(template.files, key=lambda file: file.install_path.as_posix()):
            relative = item.install_path.as_posix()
            path = join_path(to, relative)
            self._ensure_free(path, item.kind, used)
            self._merge_file(
                item,
                path,
                recorded.pop(relative, None),
                merged,
                was_local=relative in entry["local"],
                fresh=fresh,
            )
        kept = {relative.casefold() for kind in KINDS for relative in merged[kind]}
        for relative, (kind, base) in recorded.items():
            if relative.casefold() in kept:
                continue  # only the case of the name changed: it may be the same file
            local = relative in entry["local"]
            if self._dropped_file(name, to, relative, kind, base, local=local):
                merged[kind][relative] = base
                merged["conflicts"].append(relative)
        for kind in KINDS:
            merged[kind] = dict(sorted(merged[kind].items()))
        merged["local"].sort()
        merged["conflicts"].sort()
        return merged

    def _merge_file(
        self,
        item: TemplateFile,
        path: str,
        recorded: tuple[str, str | None] | None,
        merged: dict[str, Any],
        *,
        was_local: bool,
        fresh: bool,
    ) -> None:
        self.visited.add(path)
        name, kind, relative = merged["name"], item.kind, item.install_path.as_posix()
        upstream = self.source.read_file(item.source_path)
        digest = file_hash(kind, upstream)
        if digest == UNSPLIT:
            raise CatalogError(
                f"{item.source_path.as_posix()} is declared sectioned but does not have "
                "exactly one boundary heading"
            )
        content = read_project_file(self.root, path)
        current = None if content is None else file_hash(kind, content)
        merged[kind][relative] = digest
        base = self._base(kind, recorded, content, current)

        choice = self._choice(path)
        mine = kind == KIND_SEED or was_local
        if choice == "local":
            if kind != KIND_SEED:
                merged["local"].append(relative)
            self._action("local", name, path)
        elif choice == "ours" and not mine:
            if current != digest:
                self._action("keep", name, path)
        elif choice == "ours" or (mine and choice is None):
            if was_local and kind != KIND_SEED and choice is None:
                merged["local"].append(relative)
            self._owned_file(name, path, recorded, base, current, digest, upstream, fresh)
        elif choice == "theirs":
            self._take(merged, path, kind, content, current, base, upstream, digest)
        else:
            decision = decide(base, current, digest)
            if decision == CONFLICT and self.resolutions.theirs_all:
                self._take(merged, path, kind, content, current, base, upstream, digest)
            elif decision == CONFLICT:
                merged[kind][relative] = base
                merged["conflicts"].append(relative)
                self._conflict(merged, path, kind, content, upstream)
            elif decision == TAKE:
                self._write(name, path, kind, content, upstream)
            elif decision == KEEP:
                self._action("keep", name, path + (" (deleted here)" if content is None else ""))
            elif decision == MATCH and base != digest:
                self._action("match", name, path)

    @staticmethod
    def _base(
        kind: str,
        recorded: tuple[str, str | None] | None,
        content: bytes | None,
        current: str | None,
    ) -> str | None:
        """The recorded hash in terms of ``kind``, which may differ from the recorded kind."""

        if recorded is None:
            return None
        old_kind, base = recorded
        if (old_kind == KIND_SECTIONED) == (kind == KIND_SECTIONED):
            return base
        if old_kind != KIND_SECTIONED and content is not None and content_hash(content) == base:
            return current  # an untouched whole file: take the new sectioned one
        return None

    def _owned_file(
        self,
        name: str,
        path: str,
        recorded: tuple[str, str | None] | None,
        base: str | None,
        current: str | None,
        digest: str,
        upstream: bytes,
        fresh: bool,
    ) -> None:
        """A seed or ``local`` file: placed by the first install, only reported afterwards."""

        if fresh:
            if current is None:
                self.changes[path] = normalize(upstream)
                self._action("seed", name, path)
            elif current != digest:
                self._action("keep-seed", name, path)
        elif recorded is None:
            if current is None:
                self._action("new-seed", name, path)
        elif base != digest and current != digest:
            self._action("seed-changed", name, path)

    def _dropped_file(
        self, name: str, to: str, relative: str, kind: str, base: str | None, *, local: bool
    ) -> bool:
        """A recorded file that upstream no longer has; True when it is in conflict."""

        path = join_path(to, relative)
        self.visited.add(path)
        choice = self._choice(path)
        content = read_project_file(self.root, path)
        current = None if content is None else file_hash(kind, content)
        if choice == "theirs":
            decision = FORGET if content is None else TAKE
        elif choice is not None or local or kind != KIND_MANAGED:
            # A sectioned file may hold the project's own section, so it is never deleted.
            decision = FORGET
        else:
            decision = decide(base, current, None)
            if decision == CONFLICT and self.resolutions.theirs_all:
                decision = TAKE
        if decision == CONFLICT:
            diff = tuple(file_diff(kind, path, content, None, ""))
            self.result.conflicts.append(FileDifference((to, name), path, diff))
            self._action("conflict", name, path)
            return True
        if decision == TAKE:
            if current != base:
                diff = tuple(file_diff(kind, path, content, b"", "removed upstream"))
                self.result.discarded.append(FileDifference((to, name), path, diff))
            self.changes[path] = None
            self._action("delete", name, path)
        elif content is not None:
            self._action("release", name, path)
        return False

    def _take(
        self,
        merged: Mapping[str, Any],
        path: str,
        kind: str,
        content: bytes | None,
        current: str | None,
        base: str | None,
        upstream: bytes,
        digest: str,
    ) -> None:
        if current == digest:
            return
        if content is not None and current != base:
            diff = tuple(file_diff(kind, path, content, upstream, "upstream"))
            note = "the whole file, your own section included" if current == UNSPLIT else ""
            key = entry_key(merged)
            self.result.discarded.append(FileDifference(key, path, diff, note))
        self._write(merged["name"], path, kind, content, upstream)

    def _conflict(
        self,
        merged: Mapping[str, Any],
        path: str,
        kind: str,
        content: bytes | None,
        upstream: bytes,
    ) -> None:
        note = ""
        if kind == KIND_SECTIONED and content is not None and file_hash(kind, content) == UNSPLIT:
            note = (
                "it does not have exactly one `## 導入先固有の運用` heading, so your own part "
                "cannot be told apart: add the heading, or use --ours / --local; --theirs "
                "replaces the whole file"
            )
        diff = tuple(file_diff(kind, path, content, upstream, "upstream"))
        self.result.conflicts.append(FileDifference(entry_key(merged), path, diff, note))
        self._action("conflict", merged["name"], path)

    def _write(
        self, name: str, path: str, kind: str, content: bytes | None, upstream: bytes
    ) -> None:
        self.changes[path] = merged_content(kind, content, upstream)
        self._action("add" if content is None else "replace", name, path)

    def _remove(self, entry: Mapping[str, Any]) -> None:
        name, to = entry["name"], entry["installTo"]
        self._action("remove", name, f"{to} ({entry['version']})")
        tracked = tracked_kinds(entry)
        for relative in sorted(path for kind in KINDS for path in entry[kind]):
            path = join_path(to, relative)
            content = read_project_file(self.root, path)
            if content is None:
                continue
            base = entry[KIND_MANAGED].get(relative)
            if tracked.get(relative) == KIND_MANAGED and content_hash(content) == base:
                self.changes[path] = None
                self._action("delete", name, path)
            else:
                self._action("release", name, path)

    # -- helpers --------------------------------------------------------------

    def _action(self, verb: str, name: str, detail: str) -> None:
        self.result.actions.append((verb, name, detail))

    def _holds(self, name: str) -> bool:
        return any(key[1] == name for key in self.entries)

    def _operation(self, operation: str, entry: Mapping[str, Any]) -> None:
        done = {(item.operation, item.name) for item in self.result.operations}
        if (operation, entry["name"]) not in done:
            self.result.operations.append(
                TemplateOperation(operation, entry["name"], entry["version"], entry["source"])
            )

    def _choice(self, path: str) -> str | None:
        for choice in ("theirs", "ours", "local"):
            if path in getattr(self.resolutions, choice):
                return choice
        return None

    def _used_paths(self, key: EntryKey) -> dict[str, str]:
        """Case-folded paths that something else manages -> what that is."""

        used = {
            path.casefold(): f"the hook {entry['hookId']}"
            for entry in self.manifest["hooks"]
            for path in hook_file_paths(entry)
        }
        for other, entry in self.entries.items():
            if other != key:
                for relative in tracked_kinds(entry):
                    path = join_path(other[0], relative).casefold()
                    used[path] = f"the template {other[1]} at {other[0]}"
        return used

    def _ensure_free(self, path: str, kind: str, used: Mapping[str, str]) -> None:
        folded = path.casefold()
        if folded.split("/")[0] == MANIFEST_RELATIVE_PATH.parts[0] or folded in {
            TEMPLATE_LOCK_NAME,
            LOCKFILE_NAME,
        }:
            raise InstallError(f"{path} overlaps skill-tools' own files")
        for entry in self.manifest["entries"]:
            if folded.startswith(entry["installPath"].casefold() + "/"):
                raise InstallError(f"{path} lies inside the managed skill {entry['installPath']}")
        if kind != KIND_SEED and folded in used:
            raise InstallError(f"{path} is already managed by {used[folded]}")


def _prune_empty_directories(root: Path, deleted: Sequence[str]) -> None:
    """Drop directories a deletion left empty; leftovers are harmless, so errors are ignored."""

    for path in deleted:
        for parent in PurePosixPath(path).parents:
            if not parent.parts:
                break
            try:
                (root / parent).rmdir()  # fails unless it is empty
            except OSError:
                break


def apply_template_changes(
    project: Path,
    plan: Callable[[TemplatePlanner], None],
    *,
    source=None,
    catalog: Sequence[TemplateRecord] = (),
    resolutions: Resolutions | None = None,
    dry_run: bool = False,
    upcoming: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> TemplateChangeSet:
    """Run ``plan`` on a planner for ``project`` and commit the result as one transaction.

    ``upcoming`` (``entries`` / ``hooks``, as in the manifest) holds the skills and hooks
    about to be installed, so that a ``dry_run`` finds a clash with them beforehand.
    """

    root = project.resolve()
    with _project_install_lock(root):
        recover_transaction(root)
        manifest = load_project_manifest(root)
        before = load_template_lock(root)
        known = manifest
        if upcoming is not None:
            known = {**manifest}
            for part in ("entries", "hooks"):
                known[part] = [*manifest[part], *upcoming[part]]
        planner = TemplatePlanner(
            root,
            known,
            dict(before),
            source=source,
            catalog=catalog,
            resolutions=resolutions,
        )
        plan(planner)
        planner.check_resolutions()
        result = planner.result
        changes = dict(planner.changes)
        if planner.entries != before:
            changes[TEMPLATE_LOCK_NAME] = (
                render_template_lock(planner.entries.values()) if planner.entries else None
            )
        result.changed = bool(changes)
        if changes and not dry_run:
            result.created_state = not manifest_path(root).exists()
            execute_file_transaction(root, list(changes.items()), manifest)
            deleted = [path for path, content in changes.items() if content is None]
            _prune_empty_directories(root, deleted)
    return result


def template_differences(
    root: Path,
    entry: Mapping[str, Any],
    template: TemplateRecord,
    source,
    paths: Sequence[str] = (),
) -> tuple[list[FileDifference], list[str]]:
    """The files that differ from the source now, and the differing ones left out.

    Seeds and ``local`` files belong to the project, so they are compared only
    when ``paths`` (project-relative files or folders) names them.
    """

    shown: list[FileDifference] = []
    skipped: list[str] = []
    matched: set[str] = set()
    for item in sorted(template.files, key=lambda file: file.install_path.as_posix()):
        relative = item.install_path.as_posix()
        path = join_path(entry["installTo"], relative)
        hits = [want for want in paths if PurePosixPath(path).is_relative_to(want)]
        matched.update(hits)
        if paths and not hits:
            continue
        content = read_project_file(root, path)
        upstream = source.read_file(item.source_path)
        if content is not None and file_hash(item.kind, content) == file_hash(item.kind, upstream):
            continue
        if not paths and (item.kind == KIND_SEED or relative in entry["local"]):
            skipped.append(path)
            continue
        if content is None:
            diff = ("(not in the project)",)
        else:
            diff = tuple(file_diff(item.kind, path, content, upstream, f"{template.version}"))
        shown.append(FileDifference(entry_key(entry), path, diff))
    unknown = [want for want in paths if want not in matched]
    if unknown:
        raise InstallError(f"not a file of template {template.name}: {', '.join(unknown)}")
    return shown, skipped
