"""The global store that link installs point at.

A link install copies each skill once into the store and places a junction
(Windows) or directory symlink (elsewhere) in the project. The store keeps one
copy per source identity x canonical ID, so updating that copy updates every
project that links to it.

The store reuses the ordinary installer: its root acts as an install root with
``<store>/.skill-tools`` as the state directory, so staging, replacement,
journal recovery and drift checks all come from ``installer`` / ``manifest``.
Each entry lives at ``<sourceKey>/<sha256(canonicalId)[:8]>/<bundleName>``.

Projects are scattered and cannot be scanned, so ``referrers.json`` records
which project path links to which entry. ``collect_garbage`` re-checks those
records and removes entries nothing links to any more; nothing else deletes
store entries.

Store operations take the store lock, project operations take the project
lock, and the two are never held together (store first, then project).
"""

from __future__ import annotations

import contextlib
import json
import os
import time
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any

from ..config import SkillToolsConfig
from ..fs_links import is_link_like, same_link_target, same_path
from ..models import ConfigError, InstallError, SkillBundle
from .installer import execute_install_locked, execute_remove_locked, record_entry_versions_locked
from .plan import InstallPlan
from .state import load_project_manifest, manifest_path, _project_install_lock
from .transaction import recover_transaction
from .manifest import MANIFEST_RELATIVE_PATH, write_manifest
from .manifest_entries import bundle_file_hashes
from .manifest_verify import verify_entry
from .store_keys import (
    GC_GRACE_SECONDS,
    GcResult,
    REFERRERS_FILE,
    REFERRERS_SCHEMA_VERSION,
    Referrer,
    StoreEntry,
    _referrer_from_json,
    entry_relative_path,
)


@dataclass(frozen=True)
class Store:
    """The store root; its state lives in ``<root>/.skill-tools`` like a project's."""

    root: Path

    @classmethod
    def from_config(cls, config: SkillToolsConfig) -> Store:
        return cls(config.store.path)

    def __post_init__(self) -> None:
        if not self.root.is_absolute():
            raise ConfigError(f"store.path must be absolute: {self.root}")
        object.__setattr__(self, "root", Path(os.path.normpath(self.root)))

    @property
    def state_dir(self) -> Path:
        return self.root / MANIFEST_RELATIVE_PATH.parent

    @property
    def referrers_path(self) -> Path:
        return self.state_dir / REFERRERS_FILE

    # -- location checks ---------------------------------------------------

    def contains(self, path: Path) -> bool:
        """True when ``path`` is the store root or lies inside it (lexically and resolved)."""

        candidates = {Path(os.path.abspath(path))}
        with contextlib.suppress(OSError):
            candidates.add(path.resolve())
        root = self.root.resolve() if self.root.exists() else self.root
        for candidate in candidates:
            for base in {self.root, root}:
                if same_path(candidate, base) or os.path.normcase(str(candidate)).startswith(
                    os.path.normcase(str(base)).rstrip("\\/") + os.sep
                ):
                    return True
        return False

    def ensure_outside(self, path: Path, label: str) -> None:
        """Refuse a project path (root or install destination) inside the store."""

        if self.contains(path):
            raise ConfigError(f"{label} lies inside the skill store {self.root}: {path}")

    def _prepare_root(self) -> Path:
        if is_link_like(self.root):
            raise InstallError(f"skill store must not be a symlink or junction: {self.root}")
        if self.root.exists() and not self.root.is_dir():
            raise InstallError(f"skill store is not a directory: {self.root}")
        self.root.mkdir(parents=True, exist_ok=True)
        resolved = self.root.resolve()
        if not same_path(resolved, self.root):
            raise InstallError(f"skill store path has a linked ancestor: {self.root} -> {resolved}")
        return resolved

    def _lock(self):
        return _project_install_lock(self.root, state_dir=self.state_dir)

    # -- referrers ----------------------------------------------------------

    def _load_referrers(self) -> list[Referrer]:
        path = self.referrers_path
        if is_link_like(path):
            raise InstallError(f"store referrers file must not be a symlink: {path}")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InstallError(f"store referrers file is unreadable: {path}: {exc}") from exc
        if (
            not isinstance(raw, dict)
            or set(raw) != {"schemaVersion", "referrers"}
            or raw["schemaVersion"] != REFERRERS_SCHEMA_VERSION
            or not isinstance(raw["referrers"], list)
        ):
            raise InstallError(
                f"store referrers file is invalid or from a newer skill-tools: {path}"
            )
        return [_referrer_from_json(item) for item in raw["referrers"]]

    def _write_referrers(self, referrers: Sequence[Referrer]) -> None:
        path = self.referrers_path
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        payload = {
            "schemaVersion": REFERRERS_SCHEMA_VERSION,
            "referrers": [item.to_json() for item in referrers],
        }
        try:
            with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise InstallError(f"could not write store referrers file: {exc}") from exc

    def _referrer_alive(self, referrer: Referrer, now: float, grace: float) -> bool:
        target = self.root.joinpath(*PurePosixPath(referrer.store_path).parts)
        if same_link_target(referrer.link, target):
            return True
        # Not linked (yet): keep a fresh record whose link may still be on its way.
        return not os.path.lexists(referrer.link) and now - referrer.added_at < grace

    # -- entries ------------------------------------------------------------

    def _entries_by_path(self) -> dict[str, dict[str, Any]]:
        manifest = load_project_manifest(self.root, state_dir=self.state_dir)
        return {entry["installPath"].casefold(): entry for entry in manifest["entries"]}

    def ensure(
        self,
        source,
        bundles: Sequence[SkillBundle],
        *,
        referrers: Iterable[Referrer] = (),
        refresh: bool = False,
        force: bool = False,
    ) -> tuple[StoreEntry, ...]:
        """Make sure each bundle has a store entry and record new referrers.

        A missing entry is copied in. An existing one is kept as is unless
        ``refresh`` re-copies it from ``source`` (``skills update`` on a link
        entry: every project linking to it sees the change). Existing entries
        are drift-checked first; ``force`` accepts drift when refreshing.
        Referrers (whose ``store_path`` must name one of these entries) are
        recorded in the same store transaction, so ``collect_garbage`` cannot
        remove a fresh entry before its first referrer exists.

        A kept entry whose files still equal the source's records the source
        bundle's version if it does not already (an entry written before
        versions were recorded); its files are not touched.
        """

        root = self._prepare_root()
        relative = {
            bundle.canonical_id: entry_relative_path(source.descriptor, bundle)
            for bundle in bundles
        }
        if len(set(path.casefold() for path in relative.values())) != len(bundles):
            raise InstallError("selected skills map to the same store entry")
        new_referrers = list(referrers)
        known = {path.casefold() for path in relative.values()}
        for referrer in new_referrers:
            if referrer.store_path.casefold() not in known:
                raise InstallError(
                    f"referrer names an entry that is not being ensured: {referrer.store_path}"
                )
        try:
            with self._lock():
                recover_transaction(root, state_dir=self.state_dir)
                existing = self._entries_by_path()
                to_copy: list[InstallPlan] = []
                managed: list[dict[str, Any]] = []
                versions: dict[str, str | None] = {}
                for bundle in bundles:
                    target = root.joinpath(*PurePosixPath(relative[bundle.canonical_id]).parts)
                    entry = existing.get(relative[bundle.canonical_id].casefold())
                    if entry is not None:
                        if refresh and force and not os.path.lexists(target):
                            # Deleted by hand: --force re-creates it from the source.
                            to_copy.append(
                                InstallPlan(
                                    bundle=bundle, target=target, target_name=None, overwrite=True
                                )
                            )
                            continue
                        verify_entry(root, entry, force=force and refresh)
                        if not refresh:
                            if entry.get("version") != bundle.version and (
                                bundle_file_hashes(source, bundle) == entry["files"]
                            ):
                                versions[entry["installPath"]] = bundle.version
                            continue
                        managed.append(entry)
                    to_copy.append(
                        InstallPlan(bundle=bundle, target=target, target_name=None, overwrite=True)
                    )
                if to_copy:
                    execute_install_locked(
                        source,
                        tuple(to_copy),
                        root,
                        overwrite=True,
                        managed_entries=tuple(managed),
                        force_managed=force,
                        state_dir=self.state_dir,
                    )
                if versions:
                    record_entry_versions_locked(root, versions, state_dir=self.state_dir)
                if new_referrers:
                    now = time.time()
                    stamped = [
                        Referrer(
                            project_root=Path(os.path.normpath(item.project_root)),
                            install_path=item.install_path,
                            canonical_id=item.canonical_id,
                            store_path=item.store_path,
                            added_at=now,
                        )
                        for item in new_referrers
                    ]
                    replaced = {item.key() for item in stamped}
                    kept = [item for item in self._load_referrers() if item.key() not in replaced]
                    self._write_referrers([*kept, *stamped])
                entries = self._entries_by_path()
                all_referrers = self._load_referrers()
        except InstallError as exc:
            if isinstance(exc.__cause__, PermissionError):
                raise InstallError(
                    f"{exc}; another process (such as an agent reading the skill) may have a "
                    "file in the store open; close it and retry"
                ) from exc
            raise
        except OSError as exc:
            raise InstallError(f"could not update the skill store: {exc}") from exc
        return tuple(
            self._store_entry(entries[relative[bundle.canonical_id].casefold()], all_referrers)
            for bundle in bundles
        )

    def _store_entry(self, entry: dict[str, Any], referrers: Sequence[Referrer]) -> StoreEntry:
        path = entry["installPath"]
        return StoreEntry(
            canonical_id=entry["canonicalId"],
            store_path=path,
            path=self.root.joinpath(*PurePosixPath(path).parts),
            entry=entry,
            referrers=tuple(
                item for item in referrers if item.store_path.casefold() == path.casefold()
            ),
        )

    @contextlib.contextmanager
    def locked_manifest(self) -> Iterator[dict[str, Any]]:
        """Hold the store lock (journal recovered) and yield the store manifest.

        For ``skills upstream`` on link entries: the store entry's recorded
        hashes are the base, and ``record_files_locked`` re-records them while
        the lock is still held. The project lock must not be held meanwhile.
        """

        if is_link_like(self.root) or not self.root.is_dir():
            raise InstallError(f"skill store is missing or is a link: {self.root}")
        with self._lock():
            recover_transaction(self.root, state_dir=self.state_dir)
            yield load_project_manifest(self.root, state_dir=self.state_dir)

    def record_files_locked(
        self, manifest: Mapping[str, Any], files: Mapping[str, Mapping[str, str]]
    ) -> None:
        """Re-record the ``files`` of store entries (keyed by store path) under ``locked_manifest``.

        Only the manifest changes; the files themselves are already what the
        hashes say (they were written back to the source as they are).
        """

        wanted = {path.casefold(): dict(hashes) for path, hashes in files.items()}
        entries = [
            {**entry, "files": wanted[entry["installPath"].casefold()]}
            if entry["installPath"].casefold() in wanted
            else entry
            for entry in manifest["entries"]
        ]
        try:
            write_manifest(
                manifest_path(self.root, state_dir=self.state_dir),
                {**manifest, "entries": entries},
            )
        except OSError as exc:
            raise InstallError(f"could not re-record the skill store manifest: {exc}") from exc

    def list_entries(self) -> tuple[StoreEntry, ...]:
        """Every store entry with its recorded referrers (records are not re-checked)."""

        if not self.root.is_dir():
            return ()
        with self._lock():
            recover_transaction(self.root, state_dir=self.state_dir)
            entries = self._entries_by_path()
            referrers = self._load_referrers()
        return tuple(
            self._store_entry(entry, referrers)
            for entry in sorted(entries.values(), key=lambda item: item["installPath"])
        )

    def referrer_project_roots(self) -> tuple[Path, ...]:
        """Distinct project roots recorded in ``referrers.json`` (records are not re-checked).

        Read under the store lock without journal recovery, so listing them never
        changes the store.
        """

        if not self.referrers_path.exists():
            return ()
        with self._lock():
            referrers = self._load_referrers()
        roots: dict[str, Path] = {}
        for item in referrers:
            roots.setdefault(item.key()[0], item.project_root)
        return tuple(roots.values())

    def referrer_count(self, store_path: str) -> int:
        return sum(
            1
            for entry in self.list_entries()
            if entry.store_path.casefold() == store_path.casefold()
            for _ in entry.referrers
        )

    def record_referrers(self, referrers: Iterable[Referrer]) -> None:
        """Record referrers for entries that already exist (others are skipped).

        Used to put back the records of links a failed project transaction left
        in place; new entries get their first referrer through ``ensure``.
        """

        items = list(referrers)
        if not items or not self.root.is_dir():
            return
        with self._lock():
            recover_transaction(self.root, state_dir=self.state_dir)
            existing = self._entries_by_path()
            now = time.time()
            stamped = [
                replace(item, project_root=Path(os.path.normpath(item.project_root)), added_at=now)
                for item in items
                if item.store_path.casefold() in existing
            ]
            if not stamped:
                return
            replaced = {item.key() for item in stamped}
            kept = [item for item in self._load_referrers() if item.key() not in replaced]
            self._write_referrers([*kept, *stamped])

    def remove_referrers(self, project_root: Path, install_paths: Iterable[str]) -> None:
        """Forget the records for links a project removed (the entries stay until GC)."""

        if not self.referrers_path.exists():
            return
        root = Path(os.path.normpath(project_root))
        dropped = {Referrer(root, path, "", "", 0.0).key() for path in install_paths}
        with self._lock():
            current = self._load_referrers()
            kept = [item for item in current if item.key() not in dropped]
            if len(kept) != len(current):
                self._write_referrers(kept)

    def collect_garbage(
        self, *, dry_run: bool = False, grace_seconds: float = GC_GRACE_SECONDS
    ) -> GcResult:
        """Drop stale referrer records, then remove entries no live record points at.

        A record is live while its project path is still a link to that entry
        (or it is younger than ``grace_seconds`` and its link does not exist
        yet). Drifted entries make the removal stop rather than delete edits.
        """

        if not self.root.is_dir():
            return GcResult((), ())
        root = self._prepare_root()
        try:
            with self._lock():
                recover_transaction(root, state_dir=self.state_dir)
                now = time.time()
                referrers = self._load_referrers()
                alive = [
                    item for item in referrers if self._referrer_alive(item, now, grace_seconds)
                ]
                pruned = tuple(item for item in referrers if item not in alive)
                used = {item.store_path.casefold() for item in alive}
                entries = self._entries_by_path()
                unused = tuple(
                    self._store_entry(entry, ())
                    for key, entry in sorted(entries.items())
                    if key not in used
                )
                if not dry_run:
                    if unused:
                        execute_remove_locked(
                            root,
                            tuple(item.entry for item in unused),
                            state_dir=self.state_dir,
                        )
                        _remove_empty_parents(root, [item.path for item in unused])
                    if pruned:
                        self._write_referrers(alive)
        except InstallError:
            raise
        except OSError as exc:
            raise InstallError(f"could not clean up the skill store: {exc}") from exc
        return GcResult(unused, pruned)


def _remove_empty_parents(root: Path, paths: Iterable[Path]) -> None:
    """Remove the now-empty ``<sourceKey>/<hash>`` directories left by removed entries."""

    for path in paths:
        current = path.parent
        while current != root and current.is_relative_to(root):
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent
