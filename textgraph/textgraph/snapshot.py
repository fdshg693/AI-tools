"""Reading a repository as it is at one point: its file list and file contents.

Only the working tree is implemented. Everything that asks "which files are
there" or "what does this file say" goes through here, so link checking does
not depend on where the answers come from.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterable, Sequence
from functools import cached_property
from pathlib import Path

from .resolve import FileIndex


class GitError(RuntimeError):
    pass


def abs_path(root: Path, posix_path: str) -> Path:
    return root.joinpath(*posix_path.split("/"))


class WorkTree:
    """The files on disk: tracked ones that still exist, plus untracked ones."""

    def __init__(self, root: Path) -> None:
        self.root = root

    @cached_property
    def files(self) -> FileIndex:
        listed = self._ls_files("--cached", "--others", "--exclude-standard")
        # ``--cached`` still names tracked files that were deleted without
        # ``git rm``. They are neither link sources nor valid targets.
        return FileIndex(set(listed) - set(self._ls_files("--deleted")))

    def read_text(self, path: str) -> str | None:
        """The file's text, or ``None`` when it is not a regular file."""
        full = abs_path(self.root, path)
        if not full.is_file():
            return None
        return full.read_text(encoding="utf-8", errors="replace")

    def ignored(self, paths: Iterable[str]) -> set[str]:
        """The paths that ``.gitignore`` rules match, whether or not they exist."""
        return self._check_ignore(sorted({path for path in paths if path and "\0" not in path}))

    @cached_property
    def has_superproject(self) -> bool:
        """Whether this repository is a submodule checked out inside its parent."""
        result = self._git("rev-parse", "--show-superproject-working-tree")
        return result.returncode == 0 and bool(result.stdout.strip())

    def _check_ignore(self, paths: Sequence[str]) -> set[str]:
        if not paths:
            return set()
        # A directory-only rule (``temp/``) matches a path that is not on disk
        # only when it is asked with a trailing slash. The leading ``./`` keeps
        # a path that starts with ":" from being read as pathspec magic.
        asked = [f"./{path}{end}" for path in paths for end in ("", "/")]
        result = self._git(
            "check-ignore", "--stdin", "-z", "-v", stdin="".join(f"{ask}\0" for ask in asked)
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
        # whole batch. Halve it until only the refused paths are left out.
        if len(paths) == 1:
            return set()
        middle = len(paths) // 2
        return self._check_ignore(paths[:middle]) | self._check_ignore(paths[middle:])

    def _ls_files(self, *args: str) -> list[str]:
        result = self._git("ls-files", "-z", *args)
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise GitError(detail or "git ls-files failed")
        return _split_nul(result.stdout)

    def _git(self, *args: str, stdin: str = "") -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", *args],
            cwd=self.root,
            input=stdin.encode("utf-8"),
            capture_output=True,
            check=False,
        )


def _split_nul(data: bytes) -> list[str]:
    return [chunk.decode("utf-8") for chunk in data.split(b"\0") if chunk]
