"""Find skills in a scope's destinations that the manifest does not record, and match them.

A destination is every directory skill-tools may place skills in for the scope:
the default ``.claude/skills``, each ``targets`` destination and each per-skill
destination for a project, or the ``global_destination`` resolutions for
``--global``. Only its direct children are looked at. A child is a candidate
when it holds a regular ``SKILL.md`` and its root-relative path is not a
manifest ``installPath`` (copied by hand, or by an older skill-tools).

Links are never followed. A link pointing into the configured skill store is
reported as ``store-link`` (a link install missing from the manifest); any
other link is the user's own layout and is skipped.

Matching narrows the catalog by the SKILL.md ``name`` and decides by the
bundle hashes: the directory is hashed with the same bundle-relative paths and
the same bundle policy as a manifest record, so ``identical`` means the files
``skills adopt`` would record are exactly the ones on disk. Plugin-provided skills
(``~/.claude/plugins/`` etc.) are outside every destination and never seen.

Finding and matching write nothing. ``execute_adopt`` (``skill-tools skills adopt``)
is the one writer: under the project lock it hashes each directory again and
records it as a ``copy`` manifest entry in place, without moving any file.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ..config.model import DEFAULT_DESTINATION
from ..fs_links import is_link_like, link_target
from ..models import ConfigError, InstallError, SkillRecord
from ..skill_md import FRONTMATTER
from .plan import resolve_install_target
from .state import load_project_manifest, manifest_path, _project_install_lock
from .transaction import recover_transaction
from .manifest import write_manifest
from .manifest_entries import make_entry
from .policy import DEFAULT_EXCLUDED_DIRECTORIES, BundlePolicy

IDENTICAL = "identical"
MODIFIED = "modified"
UNKNOWN = "unknown"
STORE_LINK = "store-link"
UNCHECKED = "unchecked"
"""``--offline``: the source was not read, so the directory is not matched."""


def destination_candidates(config, *, global_scope: bool) -> tuple[str, ...]:
    """Every configured skill destination of the scope, root-relative, first spelling kept."""

    if global_scope:
        values: list[str] = [config.global_destination_for(None)]
        values.extend(config.global_destination_for(name) for name in config.targets)
    else:
        values = [DEFAULT_DESTINATION]
        values.extend(config.targets.values())
        values.extend(config.destinations.values())
        for per_target in config.target_destinations.values():
            values.extend(per_target.values())
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        key = PurePosixPath(Path(value).as_posix()).as_posix().casefold()
        if key not in seen:
            seen.add(key)
            result.append(value)
    return tuple(result)


def _resolved_destination(root: Path, relative: str) -> Path | None:
    """The destination directory as the installer resolves it, or None outside the root."""

    native = Path(relative)
    if not relative or native.is_absolute() or ".." in native.parts:
        return None
    resolved = (root / native).resolve()
    if not resolved.is_relative_to(root):
        return None
    return resolved


def has_unmanaged_skill(root: Path, relative: str, managed: Iterable[str]) -> bool:
    """True when ``root/relative`` holds ``SKILL.md`` and ``relative`` is not managed.

    ``managed`` holds casefolded manifest ``installPath`` values. Used by the
    project install's warning about same-named skills already in the user-wide
    destination.
    """

    key = Path(relative).as_posix().casefold()
    if key in set(managed):
        return False
    try:
        return (root / relative / "SKILL.md").is_file()
    except OSError:
        return False


@dataclass(frozen=True)
class FoundDirectory:
    """One unmanaged child of a destination."""

    path: Path
    install_path: str
    """Root-relative POSIX path (the form a manifest ``installPath`` takes)."""
    destination: str
    name: str | None = None
    """SKILL.md frontmatter ``name``; None for a store link or an unreadable SKILL.md."""
    error: str | None = None
    link: Path | None = None
    """For a store link: where it points."""


def _skill_name(skill_md: Path) -> tuple[str | None, str | None]:
    """``(name, error)`` from a SKILL.md frontmatter; never raises."""

    try:
        text = skill_md.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"invalid SKILL.md: {exc}"
    match = FRONTMATTER.match(text)
    if not match:
        return None, "invalid SKILL.md: YAML frontmatter is missing or incomplete"
    try:
        data = yaml.safe_load(match.group("body"))
    except yaml.YAMLError:
        return None, "invalid SKILL.md: invalid YAML frontmatter"
    name = data.get("name") if isinstance(data, dict) else None
    if not isinstance(name, str) or not name.strip():
        return None, "invalid SKILL.md: frontmatter field 'name' must be a non-empty string"
    return name.strip(), None


def find_unmanaged(
    root: Path,
    config,
    entries: Sequence[Mapping[str, Any]],
    *,
    global_scope: bool,
    store_root: Path | None = None,
) -> list[FoundDirectory]:
    """Unmanaged skill directories in the scope's destinations, in destination then name order."""

    root = root.resolve()
    managed = {str(entry["installPath"]).casefold() for entry in entries}
    store = Path(os.path.normcase(os.path.normpath(store_root))) if store_root else None
    found: list[FoundDirectory] = []
    seen: set[str] = set()
    for relative in destination_candidates(config, global_scope=global_scope):
        directory = _resolved_destination(root, relative)
        if directory is None:
            continue
        try:
            children = sorted(os.scandir(directory), key=lambda item: item.name.casefold())
        except OSError:
            continue
        for child in children:
            path = Path(child.path)
            install_path = path.relative_to(root).as_posix()
            key = install_path.casefold()
            if key in managed or key in seen:
                continue
            if is_link_like(path):
                target = link_target(path)
                if target is not None and store is not None:
                    normalized = Path(os.path.normcase(os.path.normpath(target)))
                    if normalized != store and normalized.is_relative_to(store):
                        seen.add(key)
                        found.append(FoundDirectory(path, install_path, relative, link=target))
                continue
            skill_md = path / "SKILL.md"
            try:
                if not path.is_dir() or not os.path.lexists(skill_md):
                    continue
            except OSError:
                continue
            seen.add(key)
            if is_link_like(skill_md) or not skill_md.is_file():
                found.append(
                    FoundDirectory(
                        path, install_path, relative, error="invalid SKILL.md: not a regular file"
                    )
                )
                continue
            name, error = _skill_name(skill_md)
            found.append(FoundDirectory(path, install_path, relative, name=name, error=error))
    return found


def directory_files(directory: Path, policy: BundlePolicy) -> tuple[list[str], list[str]]:
    """``(files, links)``: the files a manifest record would hold for ``directory``.

    Paths are directory-relative POSIX, filtered by ``policy`` like a bundle;
    dependency/cache directories (``.venv/``, ``__pycache__/`` ...) are pruned
    when the policy has no include list. Links are listed, never followed; a
    link with one of those names (even a broken one) is ignored altogether.
    """

    kept: list[str] = []
    links: list[str] = []
    for current, dirs, files in os.walk(directory, followlinks=False):
        current_path = Path(current)
        base = current_path.relative_to(directory)
        kept_dirs: list[str] = []
        for name in sorted(dirs):
            relative = (base / name).as_posix()
            if is_link_like(current_path / name):
                # A linked .venv / node_modules is as much a by-product as a real one.
                if name in DEFAULT_EXCLUDED_DIRECTORIES:
                    continue
                if policy.keep(relative):
                    links.append(relative)
                continue
            # Pruning is only a shortcut: with an include list, the walk goes on and
            # ``policy.keep`` decides each file (an include may restore one below).
            if name in DEFAULT_EXCLUDED_DIRECTORIES and not policy.include_lines:
                continue
            kept_dirs.append(name)
        dirs[:] = kept_dirs
        for name in sorted(files):
            relative = (base / name).as_posix()
            if not policy.keep(relative):
                continue
            file_path = current_path / name
            if is_link_like(file_path):
                # A broken link is listed among the files; the same names are ignored.
                if name not in DEFAULT_EXCLUDED_DIRECTORIES:
                    links.append(relative)
                continue
            kept.append(relative)
    return kept, links


def directory_hashes(directory: Path, policy: BundlePolicy) -> tuple[dict[str, str], list[str]]:
    """``directory_files`` with the SHA-256 of each file."""

    files, links = directory_files(directory, policy)
    hashes = {
        relative: hashlib.sha256((directory / relative).read_bytes()).hexdigest()
        for relative in files
    }
    return hashes, links


@dataclass
class UnmanagedSkill:
    """A found directory and what it is in the catalog."""

    found: FoundDirectory
    status: str
    candidates: list[str] = field(default_factory=list)
    """Canonical IDs: the one it equals (identical), or every same-named skill (modified)."""
    version: str | None = None
    detail: str = ""

    @property
    def canonical_id(self) -> str | None:
        return self.candidates[0] if self.status == IDENTICAL else None

    def to_json(self) -> dict[str, Any]:
        return {
            "installPath": self.found.install_path,
            "destination": self.found.destination,
            "name": self.found.name,
            "status": self.status,
            "canonicalIds": list(self.candidates),
            "version": self.version,
            "detail": self.detail or None,
        }


def _difference(local: Mapping[str, str], expected: Mapping[str, str], links: list[str]) -> str:
    modified = sorted(p for p in expected if p in local and local[p] != expected[p])
    missing = sorted(p for p in expected if p not in local)
    extra = sorted(p for p in local if p not in expected)
    parts = [
        f"{label}: {', '.join(paths)}"
        for label, paths in (
            ("modified", modified),
            ("missing", missing),
            ("extra", extra),
            ("links", sorted(links)),
        )
        if paths
    ]
    return "; ".join(parts)


def classify(
    found: FoundDirectory,
    records: Sequence[SkillRecord] | None,
    policy: BundlePolicy | None,
    catalog_hashes: Callable[[SkillRecord], Mapping[str, str]] | None,
) -> UnmanagedSkill:
    """Match one found directory against the catalog; ``records=None`` is ``--offline``."""

    if found.link is not None:
        return UnmanagedSkill(
            found,
            STORE_LINK,
            detail=f"links into the skill store ({found.link}) but the manifest has no entry",
        )
    if found.error is not None:
        return UnmanagedSkill(found, UNKNOWN, detail=found.error)
    if records is None or policy is None or catalog_hashes is None:
        return UnmanagedSkill(found, UNCHECKED)
    candidates = [record for record in records if record.bundle.name == found.name]
    if not candidates:
        return UnmanagedSkill(found, UNKNOWN, detail="no catalog skill has this name")
    try:
        local, links = directory_hashes(found.path, policy)
    except OSError as exc:
        return UnmanagedSkill(
            found,
            MODIFIED,
            [record.canonical_id for record in candidates],
            detail=f"could not read the directory: {exc}",
        )
    for record in candidates:
        if not links and dict(catalog_hashes(record)) == local:
            return UnmanagedSkill(found, IDENTICAL, [record.canonical_id], version=record.version)
    if len(candidates) == 1:
        record = candidates[0]
        detail = _difference(local, catalog_hashes(record), links)
        return UnmanagedSkill(
            found, MODIFIED, [record.canonical_id], version=record.version, detail=detail
        )
    return UnmanagedSkill(
        found,
        MODIFIED,
        [record.canonical_id for record in candidates],
        detail=f"differs from every same-named catalog skill ({len(candidates)})",
    )


# -- adopt --------------------------------------------------------------------

DEFAULT_TARGET = "default"
"""``skills adopt --target default``: record the entry without a target (the default destination)."""


@dataclass(frozen=True)
class AdoptPlan:
    """An ``identical`` directory and the manifest entry it becomes."""

    found: FoundDirectory
    record: SkillRecord
    target_name: str | None
    expected: Mapping[str, str]
    """The catalog's bundle hashes: what the directory must still hold when adopted."""


def adopt_targets(
    root: Path, config, record: SkillRecord, found: FoundDirectory, *, global_scope: bool
) -> list[str | None]:
    """The targets (None = no target) whose destination for ``record`` is ``found.path``.

    This is the reverse of ``resolve_install_target``: an install of the skill
    into that target would place it exactly at the found directory. A directory
    whose name differs from the skill's name matches no target.
    """

    wanted = os.path.normcase(str(found.path))
    matches: list[str | None] = []
    for target_name in (None, *config.targets):
        try:
            path = resolve_install_target(
                root, record.bundle, config, target_name, global_scope=global_scope
            )
        except ConfigError:
            continue
        if os.path.normcase(str(path)) == wanted:
            matches.append(target_name)
    return matches


def choose_target(
    found: FoundDirectory, candidates: Sequence[str | None], requested: str | None
) -> str | None:
    """The one target to record, or ``ConfigError`` when it is absent or ambiguous."""

    shown = ", ".join(DEFAULT_TARGET if name is None else name for name in candidates)
    if requested is not None:
        wanted = None if requested == DEFAULT_TARGET else requested
        if wanted not in candidates:
            raise ConfigError(
                f"{found.install_path}: --target {requested} does not place this skill here"
                + (f" (targets that do: {shown})" if candidates else "")
            )
        return wanted
    if not candidates:
        raise ConfigError(
            f"{found.install_path}: no target places this skill here (the directory name must "
            "be the skill's name, in a destination the config gives this skill)"
        )
    if len(candidates) > 1:
        raise ConfigError(
            f"{found.install_path}: several targets place this skill here ({shown}); "
            f"choose one with --target ({DEFAULT_TARGET} = no target)"
        )
    return candidates[0]


def execute_adopt(
    root: Path,
    plans: Sequence[AdoptPlan],
    source_descriptor: Mapping[str, str],
    policy: BundlePolicy,
    *,
    state_dir: Path | None = None,
    relativize_source: bool = True,
) -> list[dict[str, Any]]:
    """Record each plan as a ``copy`` entry; only the manifest is written.

    Under the project lock (after recovering an interrupted transaction), every
    directory is hashed again and must still equal the catalog bundle, and no
    entry may already hold its install path or its (canonical ID, target). Any
    failure stops before the manifest is written. A single atomic manifest
    replace needs no journal (as for ``record_entry_versions``).
    """

    root = root.resolve()
    with _project_install_lock(root, state_dir=state_dir):
        recover_transaction(root, state_dir=state_dir)
        manifest = load_project_manifest(root, state_dir=state_dir)
        entries = list(manifest["entries"])
        added: list[dict[str, Any]] = []
        for plan in plans:
            found = plan.found
            key = found.install_path.casefold()
            for entry in entries:
                if entry["installPath"].casefold() == key:
                    raise InstallError(f"{found.install_path} is already managed")
                if (
                    entry["canonicalId"] == plan.record.canonical_id
                    and entry["target"] == plan.target_name
                ):
                    raise InstallError(
                        f"{plan.record.canonical_id} is already managed for this target at "
                        f"{entry['installPath']}; not adopting {found.install_path}"
                    )
            if is_link_like(found.path) or not found.path.is_dir():
                raise InstallError(f"{found.install_path} is no longer a directory")
            try:
                local, links = directory_hashes(found.path, policy)
            except OSError as exc:
                raise InstallError(f"could not read {found.install_path}: {exc}") from exc
            if links or local != dict(plan.expected):
                raise InstallError(
                    f"{found.install_path} changed since it was checked; "
                    "run `skills installed --unmanaged` again"
                )
            entry = make_entry(
                canonical_id=plan.record.canonical_id,
                bundle_name=plan.record.bundle.name,
                target_name=plan.target_name,
                destination=found.path.parent.relative_to(root).as_posix(),
                install_path=found.path,
                project_root=root,
                source_descriptor=source_descriptor,
                bundle=plan.record.bundle,
                relativize_source=relativize_source,
            )
            entries.append(entry)
            added.append(entry)
        if added:
            write_manifest(
                manifest_path(root, state_dir=state_dir), {**manifest, "entries": entries}
            )
    return added
