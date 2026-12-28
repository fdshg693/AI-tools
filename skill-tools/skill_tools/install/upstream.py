"""Write files edited at an install location back to the local source (`skills upstream`).

Each managed file is compared three ways: L (the installed file), S (the file
in the source clone, read from disk under the catalog's skill directory) and B
(the base: the hash recorded when it was installed, which equals S at that
time because install copies the source bytes as they are). Only files changed
at the install location (L != B) are candidates; S decides whether writing is
safe. Every entry is planned before anything is written, and one conflict
stops the whole run.

The base is passed in (``base_hashes``) so a link entry can supply the store
manifest's hashes instead of a copy entry's ``files``.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from ..fs_links import is_link_like
from ..models import InstallError, SkillToolsError, SourceError
from ..repo_notes import NoteWriter, is_note_path
from .manifest_verify import _recorded_file_path
from .policy import DEFAULT_EXCLUDED_DIRECTORIES, SKILL_CHANGELOG, BundlePolicy

# Actions on one file. WRITE / ADD / DELETE change the source; SAME only
# re-records the hash; SKIP_* and CONFLICT change nothing.
WRITE = "write"
ADD = "add"
DELETE = "delete"
SAME = "same"
SKIP_DELETED = "skip-deleted"
SKIP_IGNORED = "skip-ignored"
SKIP_NEW = "skip-new"
SKIP_NOTE = "skip-note"
CONFLICT = "conflict"

SOURCE_CHANGES = (WRITE, ADD, DELETE)
_RECORDED = (WRITE, ADD, SAME)


@dataclass(frozen=True)
class UpstreamOptions:
    force: bool = False
    include_new: bool = False
    include_deleted: bool = False
    notes: NoteWriter = NoteWriter(None, "the repository is not known")
    """Whose repo notes go back. Theirs need no ``include_new``; ``force`` adds no others."""


@dataclass(frozen=True)
class FileAction:
    relative: str
    action: str
    detail: str = ""
    local_hash: str | None = None
    """Hash of L to record in the manifest (None for a deletion)."""
    source_hash: str | None = None
    """Hash of S when planned (None: S did not exist); checked again before writing."""
    content: bytes | None = None
    """L's bytes for WRITE / ADD."""


@dataclass
class EntryUpstream:
    """The plan for one manifest entry."""

    entry: dict
    install_dir: Path
    source_root: Path
    source_dir: Path
    """The skill directory in the source clone (absolute)."""
    options: UpstreamOptions = field(default_factory=UpstreamOptions)
    files: list[FileAction] = field(default_factory=list)

    @property
    def conflicts(self) -> list[FileAction]:
        return [item for item in self.files if item.action == CONFLICT]

    @property
    def changes(self) -> list[FileAction]:
        return [item for item in self.files if item.action in (*SOURCE_CHANGES, SAME)]

    def recorded_files(self) -> dict[str, str]:
        """The entry's ``files`` after upstream: L for what was written back or already equal."""

        files = dict(self.entry["files"])
        for item in self.files:
            if item.action == DELETE or (item.action == SAME and item.local_hash is None):
                files.pop(item.relative, None)
            elif item.action in _RECORDED:
                files[item.relative] = item.local_hash
        return files


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_file_path(source_root: Path, source_dir: Path, relative: str) -> Path:
    """The source path of a skill file; links and paths leaving the clone are refused.

    Every component from the source root down must not be a symlink or
    junction (the umbrella creates junctions from `.links.yaml`), so a write
    never lands somewhere the clone only points at.
    """

    root = source_root.resolve()
    path = source_dir / Path(*PurePosixPath(relative).parts)
    try:
        parts = path.relative_to(root).parts
    except ValueError as exc:
        raise SourceError(f"source path escapes the local repository: {path}") from exc
    current = root
    for part in parts:
        current = current / part
        if is_link_like(current):
            raise SourceError(f"source path goes through a link; not writing there: {current}")
    if not path.resolve(strict=False).is_relative_to(root):
        raise SourceError(f"source path escapes the local repository: {path}")
    return path


def _read_source(path: Path) -> bytes | None:
    if not path.exists():
        return None
    if not path.is_file():
        raise SourceError(f"source path is not a regular file: {path}")
    return path.read_bytes()


def _new_files(install_dir: Path, recorded: Iterable[str]) -> list[str]:
    """Files under the install directory the manifest does not record (links and caches skipped)."""

    known = set(recorded)
    found: list[str] = []
    for directory, child_dirs, child_files in os.walk(install_dir, followlinks=False):
        here = Path(directory)
        child_dirs[:] = sorted(
            child
            for child in child_dirs
            if child not in DEFAULT_EXCLUDED_DIRECTORIES and not is_link_like(here / child)
        )
        for name in sorted(child_files):
            path = here / name
            if is_link_like(path):
                continue
            relative = path.relative_to(install_dir).as_posix()
            if relative not in known:
                found.append(relative)
    return found


_CHANGELOG_SKIP = "a skill's CHANGELOG.md is not installed; edit it in the source"


def _local_changelog(
    install_dir: Path, base_hashes: Mapping[str, str], policy: BundlePolicy
) -> bool:
    """Whether a CHANGELOG.md was written at the install location that is not handed back.

    Other files the policy leaves out are by-products; this one was written to be kept,
    so skipping it is reported.
    """

    return (
        SKILL_CHANGELOG not in base_hashes
        and not policy.keep(SKILL_CHANGELOG)
        and (install_dir / SKILL_CHANGELOG).is_file()
    )


def git_ignored(directory: Path, relatives: list[str]) -> set[str]:
    """The paths among ``relatives`` (relative to ``directory``) that git would ignore.

    Without git, or outside a repository, nothing is reported as ignored.
    """

    if not relatives:
        return set()
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), "check-ignore", "--no-index", "--stdin", "-z"],
            input=b"".join(os.fsencode(relative) + b"\0" for relative in relatives),
            capture_output=True,
            check=False,
        )
    except OSError:
        return set()
    if result.returncode not in (0, 1):
        return set()
    return {os.fsdecode(raw) for raw in result.stdout.split(b"\0") if raw}


def plan_entry(
    entry: dict,
    install_dir: Path,
    base_hashes: Mapping[str, str],
    source_root: Path,
    source_dir: Path,
    policy: BundlePolicy,
    options: UpstreamOptions,
    *,
    restored_by_include: Callable[[str], bool],
) -> EntryUpstream:
    """Decide what to do with every file of one entry; nothing is written.

    ``restored_by_include`` tells whether a recorded file is in the bundle only
    because of an ``include:`` in `.skill-tools` (a gitignored `.env` and the
    like); such files usually hold values for the install location and are
    not written back.
    """

    plan = EntryUpstream(entry, install_dir, source_root, source_dir, options)
    for relative, base in sorted(base_hashes.items()):
        local_path = _recorded_file_path(install_dir, relative)
        source_path = source_file_path(source_root, source_dir, relative)
        current = _read_source(source_path)
        source_hash = None if current is None else _sha256(current)
        refusal = options.notes.refusal(relative) if is_note_path(relative) else None
        if not local_path.is_file():
            action = _plan_deleted(relative, base, source_hash, options)
            if refusal is not None and action.action in (DELETE, CONFLICT):
                action = FileAction(relative, SKIP_NOTE, refusal)
            plan.files.append(action)
            continue
        content = local_path.read_bytes()
        local_hash = _sha256(content)
        if local_hash == base:
            continue
        if refusal is not None and local_hash != source_hash:
            plan.files.append(FileAction(relative, SKIP_NOTE, refusal))
            continue
        if restored_by_include(relative):
            plan.files.append(
                FileAction(relative, SKIP_IGNORED, "restored by include: in .skill-tools")
            )
            continue
        plan.files.append(_plan_modified(relative, base, local_hash, source_hash, content, options))
    plan.files.extend(_plan_new_candidates(plan, base_hashes, policy))
    if _local_changelog(install_dir, base_hashes, policy):
        plan.files.append(FileAction(SKILL_CHANGELOG, SKIP_IGNORED, _CHANGELOG_SKIP))
    return plan


def _plan_modified(
    relative: str,
    base: str,
    local_hash: str,
    source_hash: str | None,
    content: bytes,
    options: UpstreamOptions,
) -> FileAction:
    if source_hash == local_hash:
        return FileAction(relative, SAME, "", local_hash, source_hash)
    if source_hash == base:
        return FileAction(relative, WRITE, "", local_hash, source_hash, content)
    detail = (
        "gone from the source (deleted or moved after install)"
        if source_hash is None
        else "changed in the source too since install"
    )
    if options.force:
        action = ADD if source_hash is None else WRITE
        return FileAction(relative, action, f"force: {detail}", local_hash, source_hash, content)
    return FileAction(relative, CONFLICT, detail, local_hash, source_hash)


def _plan_deleted(
    relative: str, base: str, source_hash: str | None, options: UpstreamOptions
) -> FileAction:
    if not options.include_deleted:
        return FileAction(relative, SKIP_DELETED, "deleted at the install location")
    if relative == "SKILL.md":
        return FileAction(relative, CONFLICT, "SKILL.md cannot be deleted from the source")
    if source_hash is None:
        # Already gone from the source: only the record is dropped.
        return FileAction(relative, SAME, "already deleted in the source", None, None)
    if source_hash == base or options.force:
        detail = "" if source_hash == base else "force: changed in the source too since install"
        return FileAction(relative, DELETE, detail, None, source_hash)
    return FileAction(relative, CONFLICT, "deleted here but changed in the source since install")


def _plan_new_candidates(
    plan: EntryUpstream, base_hashes: Mapping[str, str], policy: BundlePolicy
) -> list[FileAction]:
    candidates = _new_candidates(plan.install_dir, base_hashes, policy)
    if not candidates:
        return []
    included = [relative for relative in candidates if policy.included(relative)]
    rest = [relative for relative in candidates if relative not in included]
    ignored = git_ignored(plan.source_dir, rest) if plan.source_dir.is_dir() else set()
    actions = [
        FileAction(relative, SKIP_IGNORED, "restored by include: in .skill-tools")
        for relative in included
    ]
    for relative in rest:
        if relative in ignored:
            actions.append(FileAction(relative, SKIP_IGNORED, "ignored by git in the source"))
            continue
        actions.append(_plan_added(plan, relative))
    return sorted(actions, key=lambda item: item.relative)


def _new_candidates(
    install_dir: Path, base_hashes: Mapping[str, str], policy: BundlePolicy
) -> list[str]:
    return [
        relative
        for relative in _new_files(install_dir, base_hashes)
        if policy.keep(relative)
        and not (is_note_path(relative) and relative.endswith("/.DS_Store"))
    ]


def _plan_added(plan: EntryUpstream, relative: str) -> FileAction:
    if is_note_path(relative):
        refusal = plan.options.notes.refusal(relative)
        if refusal is not None:
            return FileAction(relative, SKIP_NOTE, refusal)
    elif not plan.options.include_new:
        return FileAction(relative, SKIP_NEW, "new file (pass --include-new to add it)")
    local_path = _recorded_file_path(plan.install_dir, relative)
    content = local_path.read_bytes()
    local_hash = _sha256(content)
    source_path = source_file_path(plan.source_root, plan.source_dir, relative)
    current = _read_source(source_path)
    if current is None:
        return FileAction(relative, ADD, "", local_hash, None, content)
    source_hash = _sha256(current)
    if source_hash == local_hash:
        return FileAction(relative, SAME, "", local_hash, source_hash)
    if plan.options.force:
        return FileAction(
            relative, WRITE, "force: differs from the source file", local_hash, source_hash, content
        )
    return FileAction(relative, CONFLICT, "a different file of that name is in the source")


def _write_atomically(path: Path, content: bytes) -> None:
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".upstream", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            shutil.copymode(path, temporary)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


@dataclass
class _Undo:
    """What to put back if a later write fails: saved originals, created files and dirs."""

    backup_dir: Path
    saved: list[tuple[Path, Path]] = field(default_factory=list)
    created_files: list[Path] = field(default_factory=list)
    created_dirs: list[Path] = field(default_factory=list)

    def save(self, path: Path) -> None:
        if path.exists():
            copy = self.backup_dir / str(len(self.saved))
            shutil.copy2(path, copy)
            self.saved.append((path, copy))
        else:
            self.created_files.append(path)

    def make_parents(self, path: Path, stop: Path) -> None:
        missing: list[Path] = []
        current = path.parent
        while not current.exists() and current != stop and current.is_relative_to(stop):
            missing.append(current)
            current = current.parent
        for directory in reversed(missing):
            directory.mkdir()
            self.created_dirs.append(directory)

    def restore(self) -> list[str]:
        """Put every saved file back; returns the paths that could not be restored."""

        failed: list[str] = []
        for path in self.created_files:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                failed.append(str(path))
        for path, copy in self.saved:
            try:
                _write_atomically(path, copy.read_bytes())
            except OSError:
                failed.append(str(path))
        for directory in reversed(self.created_dirs):
            try:
                directory.rmdir()
            except OSError:
                pass
        return failed


def apply_upstream(
    plans: Iterable[EntryUpstream], record: Callable[[dict[str, dict[str, str]]], None]
) -> list[Path]:
    """Write every planned source change, then call ``record`` with the new ``files`` per entry.

    ``record`` receives ``{installPath: files}`` and writes the manifest. Each
    source file is checked again right before writing; if it changed since the
    plan (another session edited it), nothing is written. Originals are saved
    to a temporary directory outside the clone and put back if any write or
    ``record`` fails. Returns the source paths that were changed.
    """

    plans = list(plans)
    work: list[tuple[EntryUpstream, FileAction, Path]] = [
        (plan, item, source_file_path(plan.source_root, plan.source_dir, item.relative))
        for plan in plans
        for item in plan.files
        if item.action in SOURCE_CHANGES
    ]
    for _, item, path in work:
        current = _read_source(path)
        now = None if current is None else _sha256(current)
        if now != item.source_hash:
            raise InstallError(f"source file changed after planning; nothing was written: {path}")
    with tempfile.TemporaryDirectory(prefix="skill-tools-upstream-") as backup:
        undo = _Undo(Path(backup))
        try:
            for plan, item, path in work:
                undo.save(path)
                if item.action == DELETE:
                    path.unlink()
                    continue
                undo.make_parents(path, plan.source_dir)
                _write_atomically(path, item.content or b"")
            record({plan.entry["installPath"]: plan.recorded_files() for plan in plans})
        except (OSError, SkillToolsError) as exc:
            failed = undo.restore()
            note = f"; could not restore: {', '.join(failed)}" if failed else ""
            raise InstallError(
                f"writing to the source failed and the source was restored: {exc}{note}"
            ) from exc
    return [path for _, _, path in work]


# -- --patch ----------------------------------------------------------------

SKIP_BASE = "base unavailable"
SKIP_BINARY = "binary"


@dataclass(frozen=True)
class PatchFile:
    """One file of a ``--patch``: its diff, or why it was left out."""

    relative: str
    diff: str | None = None
    skip: str | None = None


def _text(data: bytes | None) -> str | None:
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _mode(path: Path | None) -> str:
    try:
        executable = path is not None and bool(path.stat().st_mode & 0o111)
    except OSError:
        executable = False
    return "100755" if executable else "100644"


def unified_patch(
    path: str, old: str | None, new: str | None, *, old_mode: str, new_mode: str
) -> str:
    """A git-style diff of one file (``old``/``new`` None: created/deleted) for `git apply`."""

    header = [f"diff --git a/{path} b/{path}\n"]
    if old is None:
        header.append(f"new file mode {new_mode}\n")
    elif new is None:
        header.append(f"deleted file mode {old_mode}\n")
    body = list(
        difflib.unified_diff(
            (old or "").splitlines(keepends=True),
            (new or "").splitlines(keepends=True),
            "/dev/null" if old is None else f"a/{path}",
            "/dev/null" if new is None else f"b/{path}",
        )
    )
    lines = []
    for line in body:
        lines.append(line)
        if not line.endswith("\n"):
            lines.append("\n\\ No newline at end of file\n")
    return "".join(header + lines)


def patch_entry(
    install_dir: Path,
    base_hashes: Mapping[str, str],
    skill_dir: PurePosixPath,
    read_base: Callable[[str], tuple[bytes, Path | None] | None],
    policy: BundlePolicy,
    options: UpstreamOptions,
    *,
    restored_by_include: Callable[[str], bool],
    ignored: Callable[[list[str]], set[str]],
) -> list[PatchFile]:
    """The diff from the source as installed to the installed files; nothing is written.

    ``read_base(relative)`` returns the original bytes (and the source path,
    for its file mode) only when they still hash to the recorded base, so the
    patch never undoes changes made in the source since install. Files whose
    original cannot be had, and files that are not UTF-8, are left out with a
    reason instead.
    """

    found: list[PatchFile] = []

    def diff(relative: str, local: Path | None, base: tuple[bytes, Path | None] | None) -> None:
        old = None if base is None else _text(base[0])
        new = None if local is None else _text(local.read_bytes())
        if (base is not None and old is None) or (local is not None and new is None):
            found.append(PatchFile(relative, skip=SKIP_BINARY))
            return
        path = (skill_dir / relative).as_posix()
        old_mode = _mode(None if base is None else base[1])
        new_mode = _mode(local)
        found.append(
            PatchFile(relative, unified_patch(path, old, new, old_mode=old_mode, new_mode=new_mode))
        )

    for relative, recorded in sorted(base_hashes.items()):
        local_path = _recorded_file_path(install_dir, relative)
        refusal = options.notes.refusal(relative) if is_note_path(relative) else None
        if not local_path.is_file():
            if not options.include_deleted:
                found.append(PatchFile(relative, skip="deleted here (pass --include-deleted)"))
            elif refusal is not None:
                found.append(PatchFile(relative, skip=refusal))
            elif relative == "SKILL.md":
                found.append(PatchFile(relative, skip="SKILL.md is never deleted"))
            elif (base := _base(read_base, relative, recorded)) is None:
                found.append(PatchFile(relative, skip=SKIP_BASE))
            else:
                diff(relative, None, base)
            continue
        if _sha256(local_path.read_bytes()) == recorded:
            continue
        if refusal is not None:
            found.append(PatchFile(relative, skip=refusal))
        elif restored_by_include(relative):
            found.append(PatchFile(relative, skip="restored by include: in .skill-tools"))
        elif (base := _base(read_base, relative, recorded)) is None:
            found.append(PatchFile(relative, skip=SKIP_BASE))
        else:
            diff(relative, local_path, base)

    candidates = _new_candidates(install_dir, base_hashes, policy)
    rest = [relative for relative in candidates if not policy.included(relative)]
    skipped_by_git = ignored(rest)
    for relative in candidates:
        if relative not in rest:
            found.append(PatchFile(relative, skip="restored by include: in .skill-tools"))
        elif relative in skipped_by_git:
            found.append(PatchFile(relative, skip="ignored by git in the source"))
        elif is_note_path(relative) and (refusal := options.notes.refusal(relative)) is not None:
            found.append(PatchFile(relative, skip=refusal))
        elif not is_note_path(relative) and not options.include_new:
            found.append(PatchFile(relative, skip="new file (pass --include-new)"))
        else:
            diff(relative, _recorded_file_path(install_dir, relative), None)
    if _local_changelog(install_dir, base_hashes, policy):
        found.append(PatchFile(SKILL_CHANGELOG, skip=_CHANGELOG_SKIP))
    return sorted(found, key=lambda item: item.relative)


def _base(
    read_base: Callable[[str], tuple[bytes, Path | None] | None], relative: str, recorded: str
) -> tuple[bytes, Path | None] | None:
    base = read_base(relative)
    if base is None or _sha256(base[0]) != recorded:
        return None
    return base
