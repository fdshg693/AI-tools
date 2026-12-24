"""Reading a repository as it is at one point: its file list and file contents.

Everything that asks "which files are there" or "what does this file say" goes
through a :class:`Snapshot`, so link checking does not depend on whether the
answers come from the disk (:class:`WorkTree`), from the index or from a commit
(:class:`GitTree`).
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import cached_property, lru_cache
from pathlib import Path

from .resolve import FileIndex, _join, _lookup_cascade, _parent

_GITLINK = "160000"
_SYMLINK = "120000"
_MAX_SYMLINKS = 8

# Variables a git hook exports to say which repository it runs in. A command
# for another repository (parent <-> submodule) must not see them.
_LOCATION_ENV = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_DIR",
        "GIT_GRAFT_FILE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_INTERNAL_SUPER_PREFIX",
        "GIT_NAMESPACE",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
        "GIT_REPLACE_REF_BASE",
        "GIT_SHALLOW_FILE",
        "GIT_WORK_TREE",
    }
)


class GitError(RuntimeError):
    pass


def abs_path(root: Path, posix_path: str) -> Path:
    return root.joinpath(*posix_path.split("/")) if posix_path else root


def run_git(
    root: Path, *args: str, stdin: bytes = b"", env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[bytes]:
    """Run git for the repository at ``root``, whatever hook we are called from."""
    return subprocess.run(
        ["git", *args],
        cwd=root,
        env={**_base_env(root), **(env or {})},
        input=stdin,
        capture_output=True,
        check=False,
    )


def git_output(
    root: Path, *args: str, stdin: bytes = b"", env: Mapping[str, str] | None = None
) -> bytes:
    result = run_git(root, *args, stdin=stdin, env=env)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise GitError(detail or f"git {args[0]} failed")
    return result.stdout


def _base_env(root: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in _LOCATION_ENV}
    # Never take index.lock just to refresh stat data: parallel hook jobs and
    # other sessions work in the same repository.
    env["GIT_OPTIONAL_LOCKS"] = "0"
    index = os.environ.get("GIT_INDEX_FILE")
    if index:
        own = _own_index(root, index, os.getcwd())
        if own is not None:
            env["GIT_INDEX_FILE"] = own
    return env


@lru_cache(maxsize=None)
def _own_index(root: Path, index: str, cwd: str) -> str | None:
    """``index`` as an absolute path when it belongs to the repository at ``root``.

    ``git commit -a`` and ``git commit -- <path>`` hand their hooks a temporary
    index in the git directory; it holds what is about to be committed.
    """
    git_dir = _git_dir(root)
    if git_dir is None:
        return None
    for base in (Path(cwd), root):
        path = base / index
        if path.is_file() and path.resolve().parent == git_dir:
            return str(path.resolve())
    return None


def _git_dir(root: Path) -> Path | None:
    """The git directory of the repository at ``root``, without starting git.

    A hook asks this for every submodule. ``.git`` is the directory itself, or a
    file that names it in a submodule and in a linked worktree.
    """
    entry = root / ".git"
    if entry.is_dir():
        return entry.resolve()
    try:
        text = entry.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    return (root / text.removeprefix("gitdir:").strip()).resolve()


def is_checked_out(root: Path) -> bool:
    return (root / ".git").exists()


class Snapshot:
    """What :class:`WorkTree` and :class:`GitTree` share.

    ``parent`` and ``prefix`` are set when the repository is checked together
    with the one that contains it (``--recurse-submodules``): links that leave
    the root are then looked up in ``parent`` at the matching point in time.
    """

    label = ""
    # The files are the ones on disk, so existing on disk is enough.
    reads_disk = False
    # The files are the index, so a file on disk may still be missing here.
    is_index = False

    def __init__(self, root: Path, *, disk_outside: bool = True) -> None:
        self.root = root
        # Whether the disk around the repository belongs to this point in time.
        self.disk_outside = disk_outside
        self.parent: Snapshot | None = None
        self.prefix = ""
        self._submodules: dict[str, Snapshot | None] = {}

    @property
    def files(self) -> FileIndex:
        raise NotImplementedError

    @property
    def gitlinks(self) -> Mapping[str, str]:
        """Submodule paths and the commits recorded for them."""
        raise NotImplementedError

    def read_text(self, path: str) -> str | None:
        """The file's text, or ``None`` when it is not a regular file."""
        raise NotImplementedError

    def load(self, paths: Iterable[str]) -> None:
        """Announce the files that will be read, so they can be fetched at once."""

    def _open_submodule(self, path: str) -> Snapshot | None:
        raise NotImplementedError

    def attach(self, parent: Snapshot, prefix: str) -> None:
        self.parent = parent
        self.prefix = prefix

    def has(self, path: str) -> bool:
        """Whether a link to ``path``, written from the root, finds a target."""
        return not path or _lookup_cascade(path, "", self.files) is not None

    def gitlink_above(self, path: str) -> str | None:
        """The submodule that ``path`` is inside of."""
        parts = path.split("/")
        for count in range(1, len(parts)):
            above = "/".join(parts[:count])
            if above in self.gitlinks:
                return above
        return None

    def submodule(self, path: str) -> Snapshot | None:
        """The submodule at this point in time, or ``None`` when it is not available."""
        if path not in self._submodules:
            checked_out = is_checked_out(abs_path(self.root, path))
            self._submodules[path] = self._open_submodule(path) if checked_out else None
        return self._submodules[path]

    @cached_property
    def has_superproject(self) -> bool:
        """Whether this repository is a submodule checked out inside its parent."""
        result = run_git(self.root, "rev-parse", "--show-superproject-working-tree")
        return result.returncode == 0 and bool(result.stdout.strip())

    def ignored(self, paths: Iterable[str]) -> set[str]:
        """The paths that ``.gitignore`` rules match, whether or not they exist."""
        return self._check_ignore(sorted({path for path in paths if path and "\0" not in path}))

    def _check_ignore(self, paths: Sequence[str]) -> set[str]:
        if not paths:
            return set()
        # A directory-only rule (``temp/``) matches a path that is not on disk
        # only when it is asked with a trailing slash. The leading ``./`` keeps
        # a path that starts with ":" from being read as pathspec magic.
        asked = [f"./{path}{end}" for path in paths for end in ("", "/")]
        result = run_git(
            self.root,
            "check-ignore",
            "--stdin",
            "-z",
            "-v",
            stdin="".join(f"{ask}\0" for ask in asked).encode("utf-8"),
        )
        if result.returncode in (0, 1):
            fields = result.stdout.decode("utf-8").split("\0")
            hits: set[str] = set()
            # Records are (rule file, line, pattern, path); "!" rules un-ignore.
            for pattern, ask in zip(fields[2::4], fields[3::4], strict=False):
                # With the trailing slash git also matches the empty name after
                # it, which "*" and a blank line in a CRLF .gitignore both hit.
                # Only a directory-only rule is a real answer to that question.
                if not pattern.startswith("!") and (not ask.endswith("/") or pattern.endswith("/")):
                    hits.add(ask.removeprefix("./").removesuffix("/"))
            return hits
        # One path git refuses (inside a submodule, beyond a symlink) fails the
        # whole batch. Halve it until only the refused paths are left, then ask
        # about their directory: the symlink itself may be ignored.
        if len(paths) == 1:
            parent = _parent(paths[0])
            return set(paths) if parent and self._check_ignore([parent]) else set()
        middle = len(paths) // 2
        return self._check_ignore(paths[:middle]) | self._check_ignore(paths[middle:])


class WorkTree(Snapshot):
    """The files on disk: tracked ones that still exist, plus untracked ones."""

    label = "working tree"
    reads_disk = True

    @cached_property
    def files(self) -> FileIndex:
        listed = self._ls_files("--cached", "--others", "--exclude-standard")
        # ``--cached`` still names tracked files that were deleted without
        # ``git rm``. They are neither link sources nor valid targets.
        return FileIndex(set(listed) - set(self._ls_files("--deleted")))

    @cached_property
    def gitlinks(self) -> Mapping[str, str]:
        return _gitlinks(_index_entries(self.root))

    def read_text(self, path: str) -> str | None:
        full = abs_path(self.root, path)
        if not full.is_file():
            return None
        return full.read_text(encoding="utf-8", errors="replace")

    def _open_submodule(self, path: str) -> Snapshot | None:
        return WorkTree(abs_path(self.root, path))

    def _ls_files(self, *args: str) -> list[str]:
        return split_nul(git_output(self.root, "ls-files", "-z", *args))


class GitTree(Snapshot):
    """The files recorded in the index or in a commit, read from git only."""

    def __init__(self, root: Path, treeish: str | None, *, disk_outside: bool = True) -> None:
        super().__init__(root, disk_outside=disk_outside)
        self.treeish = treeish
        self.is_index = treeish is None
        self.label = treeish or "staged"
        self._blobs: dict[str, str] = {}
        self._submodules_loaded = False

    @classmethod
    def index(cls, root: Path) -> GitTree:
        return cls(root, None)

    @classmethod
    def empty(cls, root: Path) -> GitTree:
        """The state before the first commit."""
        oid = git_output(root, "hash-object", "-t", "tree", "--stdin").decode().strip()
        return cls(root, oid)

    @cached_property
    def _entries(self) -> Mapping[str, tuple[str, str]]:
        if self.treeish is not None:
            return _tree_entries(self.root, self.treeish)
        entries = _index_entries(self.root)
        # ``git add -N`` lists a file in the index without putting it in the commit.
        # What is modified inside a submodule does not matter, and git is slow to find out.
        listed = git_output(
            self.root,
            "diff-files",
            "--ignore-submodules=dirty",
            "--diff-filter=A",
            "--name-only",
            "-z",
        )
        for path in split_nul(listed):
            entries.pop(path, None)
        return entries

    @cached_property
    def files(self) -> FileIndex:
        return FileIndex(self._entries)

    @cached_property
    def gitlinks(self) -> Mapping[str, str]:
        return _gitlinks(self._entries)

    def load(self, paths: Iterable[str]) -> None:
        oids = {oid for path in paths if (oid := self._blob_oid(path)) is not None}
        self._fetch(sorted(oids - self._blobs.keys()))

    def read_text(self, path: str) -> str | None:
        oid = self._blob_oid(path)
        return None if oid is None else self._blob(oid)

    def head(self) -> Snapshot | None:
        """The commit that is checked out now, or ``None`` before the first one."""
        if "HEAD" not in self._submodules:
            oid = resolve_commit(self.root, "HEAD")
            self._submodules["HEAD"] = None if oid is None else GitTree(self.root, oid)
        return self._submodules["HEAD"]

    def _open_submodule(self, path: str) -> Snapshot | None:
        self._load_submodules()
        tree = GitTree(
            abs_path(self.root, path), self.gitlinks[path], disk_outside=self.disk_outside
        )
        try:
            tree.files
        except GitError:
            # The recorded commit has not been fetched.
            return None
        return tree

    def _load_submodules(self) -> None:
        """List the files of all submodules at once: one after another is slow on Windows.

        A commit that is missing here fails again, and is handled, where it is used.
        """
        if self._submodules_loaded:
            return
        self._submodules_loaded = True
        roots = [(abs_path(self.root, path), oid) for path, oid in self.gitlinks.items()]
        present = [(root, oid) for root, oid in roots if is_checked_out(root)]

        def load(item: tuple[Path, str]) -> None:
            with suppress(GitError):
                _tree_entries(*item)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(load, present))

    def _blob_oid(self, path: str) -> str | None:
        # Symlinks are followed, as they are when the same file is read from disk.
        for _ in range(_MAX_SYMLINKS):
            mode, oid = self._entries.get(path, (_GITLINK, ""))
            if mode == _GITLINK:
                return None
            if mode != _SYMLINK:
                return oid
            target = self._blob(oid)
            joined = None if target.startswith("/") else _join(_parent(path), target)
            if joined is None:
                return None
            path = joined
        return None

    def _blob(self, oid: str) -> str:
        if oid not in self._blobs:
            self._fetch([oid])
        return self._blobs[oid]

    def _fetch(self, oids: Sequence[str]) -> None:
        if not oids:
            return
        stdin = "".join(f"{oid}\n" for oid in oids).encode("ascii")
        data = git_output(self.root, "cat-file", "--batch", stdin=stdin)
        start = 0
        for oid in oids:
            end = data.index(b"\n", start)
            header = data[start:end].split()
            if len(header) != 3:
                raise GitError(f"cannot read object {oid} in {self.root}")
            size = int(header[2])
            body = data[end + 1 : end + 1 + size].decode("utf-8", errors="replace")
            # The same newline translation as reading a text file from disk.
            self._blobs[oid] = body.replace("\r\n", "\n").replace("\r", "\n")
            start = end + 1 + size + 1


def resolve_commit(root: Path, rev: str) -> str | None:
    if rev.startswith("-"):
        return None
    result = run_git(root, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    return result.stdout.decode().strip() if result.returncode == 0 else None


def _index_entries(root: Path) -> dict[str, tuple[str, str]]:
    entries: dict[str, tuple[str, str]] = {}
    # An unmerged path has one record per side; any of them stands for the file.
    for record in split_nul(git_output(root, "ls-files", "-s", "-z")):
        meta, path = record.split("\t", 1)
        mode, oid, _stage = meta.split(" ")
        entries[path] = (mode, oid)
    return entries


@lru_cache(maxsize=None)
def _tree_entries(root: Path, treeish: str) -> Mapping[str, tuple[str, str]]:
    """Read once per tree: both sides of a comparison often record the same submodule commit.

    ``treeish`` is always a full object name, so the answer cannot change.
    """
    entries: dict[str, tuple[str, str]] = {}
    for record in split_nul(git_output(root, "ls-tree", "-r", "-z", "--full-tree", treeish)):
        meta, path = record.split("\t", 1)
        mode, _kind, oid = meta.split(" ")
        entries[path] = (mode, oid)
    return entries


def _gitlinks(entries: Mapping[str, tuple[str, str]]) -> dict[str, str]:
    return {path: oid for path, (mode, oid) in entries.items() if mode == _GITLINK}


def split_nul(data: bytes) -> list[str]:
    return [chunk.decode("utf-8", errors="replace") for chunk in data.split(b"\0") if chunk]
