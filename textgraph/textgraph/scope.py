"""Which two points in time a check compares, and what changed between them."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from .snapshot import (
    GitError,
    GitTree,
    Snapshot,
    WorkTree,
    abs_path,
    git_output,
    is_checked_out,
    resolve_commit,
    run_git,
    split_nul,
)

STAGED = "staged"
CHANGED = "changed"
RANGE = "range"

_SUBMODULE_PATH = re.compile(r"^\s*path\s*=\s*(.+?)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class DiffSpec:
    """``--staged``, ``--changed`` or ``--diff``, before any ref is looked up."""

    kind: str
    base: str = "HEAD"
    # ``None``: compare with the working tree.
    tip: str | None = None
    merge_base: bool = False


def parse_range(text: str) -> DiffSpec:
    """``A``, ``A...``, ``A..B`` or ``A...B``.

    Unlike ``git diff``, leaving out the right side means the working tree.
    """
    for dots in ("...", ".."):
        base, found, tip = text.partition(dots)
        if found:
            break
    # An empty base is an unset variable in a script, not a request for HEAD.
    if not base.strip():
        raise GitError(f"--diff needs a commit to compare with: {text!r}")
    return DiffSpec(RANGE, base=base, tip=tip or None, merge_base=dots == "..." and bool(found))


@dataclass(frozen=True)
class Changes:
    """Paths that differ between the two points.

    ``changed`` holds added and modified files by their new path, including
    moved files that were also edited. ``moved`` maps new paths to old ones.
    """

    changed: frozenset[str] = frozenset()
    deleted: frozenset[str] = frozenset()
    moved: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Scope:
    """One repository to check. ``before`` is ``None`` when nothing is compared."""

    after: Snapshot
    before: GitTree | None = None
    # The repository's path inside the one the command runs on.
    prefix: str = ""

    @cached_property
    def changes(self) -> Changes:
        """Read on first use: most checks find nothing and never need it."""
        if self.before is None:
            return Changes()
        root, before = self.after.root, str(self.before.treeish)
        if isinstance(self.after, GitTree):
            tip = ["--cached", before] if self.after.is_index else [before, str(self.after.treeish)]
            return _diff(root, *tip)
        return _worktree_changes(root, before)


def open_scopes(root: Path, spec: DiffSpec | None, *, recurse: bool = False) -> list[Scope]:
    """The repository at ``root``, then its checked-out submodules when asked."""
    scopes = [_open(root, spec)]
    if recurse:
        for scope in scopes:
            # The list grows while it is read, which covers nested submodules.
            scopes.extend(_submodules(scope, spec))
    return scopes


def _open(root: Path, spec: DiffSpec | None) -> Scope:
    if spec is None:
        return Scope(WorkTree(root))
    if spec.kind == RANGE:
        base = _commit(root, spec.base)
        tip = _commit(root, spec.tip) if spec.tip else None
        if spec.merge_base:
            base = _merge_base(root, base, tip or _commit(root, "HEAD"), spec)
        after = WorkTree(root) if tip is None else GitTree(root, tip, disk_outside=False)
        return Scope(after, GitTree(root, base, disk_outside=after.disk_outside))
    head = resolve_commit(root, "HEAD")
    before = GitTree.empty(root) if head is None else GitTree(root, head)
    return Scope(GitTree.index(root) if spec.kind == STAGED else WorkTree(root), before)


def _submodules(scope: Scope, spec: DiffSpec | None) -> list[Scope]:
    # Only registered submodules: a junction or a nested clone is not one.
    registered = set(_SUBMODULE_PATH.findall(scope.after.read_text(".gitmodules") or ""))
    found: list[Scope] = []
    for path in sorted(registered & scope.after.gitlinks.keys()):
        root = abs_path(scope.after.root, path)
        if not is_checked_out(root):
            continue
        if spec is None or spec.kind != RANGE:
            sub = _open(root, spec)
        else:
            sub = _recorded(scope, path, root)
        sub.after.attach(scope.after, path)
        if sub.before is not None and scope.before is not None:
            sub.before.attach(scope.before, path)
        prefix = f"{scope.prefix}/{path}" if scope.prefix else path
        found.append(Scope(sub.after, sub.before, prefix))
    return found


def _recorded(scope: Scope, path: str, root: Path) -> Scope:
    """The submodule between the two commits its parent records for it."""
    after: Snapshot
    if isinstance(scope.after, GitTree):
        after = _pointer(root, path, scope.after)
    else:
        after = WorkTree(root)
    assert scope.before is not None
    if path in scope.before.gitlinks:
        return Scope(after, _pointer(root, path, scope.before))
    before = GitTree.empty(root)
    before.disk_outside = after.disk_outside
    return Scope(after, before)


def _pointer(root: Path, path: str, parent: GitTree) -> GitTree:
    oid = parent.gitlinks[path]
    if resolve_commit(root, oid) is None:
        raise GitError(
            f"{path}: commit {oid[:12]} is not in this clone; run `git fetch` in the submodule"
        )
    return GitTree(root, oid, disk_outside=parent.disk_outside)


def _commit(root: Path, rev: str) -> str:
    oid = resolve_commit(root, rev)
    if oid is None:
        raise GitError(f"no such commit: {rev}{_shallow_hint(root)}")
    return oid


def _merge_base(root: Path, base: str, tip: str, spec: DiffSpec) -> str:
    result = run_git(root, "merge-base", base, tip)
    if result.returncode != 0:
        raise GitError(
            f"no common ancestor of {spec.base} and {spec.tip or 'HEAD'}{_shallow_hint(root)}"
        )
    return result.stdout.decode().strip()


def _shallow_hint(root: Path) -> str:
    result = run_git(root, "rev-parse", "--is-shallow-repository")
    if result.stdout.strip() != b"true":
        return ""
    return (
        " (this is a shallow clone: run `git fetch --unshallow`,"
        " or set `fetch-depth: 0` in actions/checkout)"
    )


def _worktree_changes(root: Path, before: str) -> Changes:
    """Compare with the disk, seeing moves that were not made with ``git mv``.

    Git pairs a deleted file with an added one only when both are in the index,
    so everything is added to a copy. New objects go to a scratch directory as
    well: the repository itself is not written to.
    """
    index = root / os.fsdecode(git_output(root, "rev-parse", "--git-path", "index").strip())
    objects = root / os.fsdecode(git_output(root, "rev-parse", "--git-path", "objects").strip())
    with tempfile.TemporaryDirectory(prefix="textgraph-") as scratch:
        copy = Path(scratch) / "index"
        if index.is_file():
            # copy2 keeps the time stamp git compares file times with.
            shutil.copy2(index, copy)
        new_objects = Path(scratch) / "objects"
        new_objects.mkdir()
        env = {
            "GIT_INDEX_FILE": str(copy),
            "GIT_OBJECT_DIRECTORY": str(new_objects),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(objects.resolve()),
        }
        # A file that cannot be read is skipped; it only loses its move.
        run_git(root, "-c", "core.safecrlf=false", "add", "-A", "--ignore-errors", env=env)
        return _diff(root, "--cached", before, env=env)


def _diff(root: Path, *args: str, env: Mapping[str, str] | None = None) -> Changes:
    fields = iter(split_nul(git_output(root, "diff", "-M", "--name-status", "-z", *args, env=env)))
    changed: set[str] = set()
    deleted: set[str] = set()
    moved: dict[str, str] = {}
    for status in fields:
        path = next(fields)
        if status.startswith("R"):
            new = next(fields)
            moved[new] = path
            if status != "R100":
                changed.add(new)
        elif status == "D":
            deleted.add(path)
        else:
            changed.add(path)
    return Changes(frozenset(changed), frozenset(deleted), moved)
