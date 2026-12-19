"""Where this session is: the repository, its submodules and the branch of a folder.

Names are not normalized here; the server does that, so the CLI and the hook cannot disagree.
The hook repeats these git calls (see README "フックとそろえている規則").
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

MAX_SUBMODULES = 100  # limits of the API
MAX_URL_CHARS = 512
# Set by the agents in the commands they run. The innermost agent of a nested run is unknown.
AGENTS = (("CODEX_THREAD_ID", "codex"), ("CLAUDECODE", "claude"))


@dataclass(frozen=True)
class Place:
    origin: str | None = None
    submodules: tuple[str, ...] = ()
    branch: str | None = None
    in_git: bool = False
    problem: str | None = None  # why git could not answer, when that is not "no repository"

    def session(self) -> dict:
        return {
            "origin": self.origin,
            "submodules": list(self.submodules),
            "branch": self.branch,
            "agent": agent(),
        }


def agent() -> str | None:
    return next((name for variable, name in AGENTS if os.environ.get(variable)), None)


def without_credentials(url: str) -> str | None:
    """The URL without user, password and query. None when it cannot be parsed or is too long."""

    url = url.strip()
    if "://" in url:
        try:
            parts = urlsplit(url)
        except ValueError:
            return None
        url = urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))
    else:
        # git@host:path. The part before @ is a login name, but nothing needs it either.
        url = re.sub(r"^[^/:]*(?::[^/@]*)?@", "", url)
    return url if url and len(url) <= MAX_URL_CHARS else None


def _git(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(folder), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=os.environ | {"LC_ALL": "C"},
        timeout=10,
        check=False,
    )


def locate(folder: Path | None = None) -> Place:
    folder = folder or Path.cwd()
    try:
        inside = _git(folder, "rev-parse", "--git-dir")
        if inside.returncode != 0:
            message = inside.stderr.strip()
            if "not a git repository" in message:
                return Place()
            return Place(problem=message.splitlines()[0] if message else "git が失敗しました")
        origin = _git(folder, "remote", "get-url", "origin")
        branch = _git(folder, "symbolic-ref", "--quiet", "--short", "HEAD")
        # `git submodule init` copies the URL into the local configuration.
        urls = _git(folder, "config", "--local", "-z", "--get-regexp", r"^submodule\..*\.url$")
    except (OSError, subprocess.TimeoutExpired) as error:
        return Place(problem=f"git を実行できません（{type(error).__name__}）")
    submodules = [
        cleaned
        for entry in urls.stdout.split("\0")
        if (cleaned := without_credentials(entry.partition("\n")[2]))
    ]
    return Place(
        origin=without_credentials(origin.stdout) if origin.returncode == 0 else None,
        submodules=tuple(dict.fromkeys(submodules))[:MAX_SUBMODULES],
        branch=branch.stdout.strip() or None,  # None: detached HEAD
        in_git=True,
    )
