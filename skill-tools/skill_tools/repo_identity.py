"""``repo_id``: one name for a repository, the same in every clone, worktree, and device.

``owner/repo`` for github.com and ``host/owner/repo`` elsewhere, in lower case. It comes
from the URL of the ``origin`` remote unless the project's config sets ``repo_id``. The
value is stored in files and used as a relative path, so it never holds what else a URL
may carry (user name, token, port) nor a part that is unsafe as a folder name.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .models import ConfigError

if TYPE_CHECKING:
    from .config import SkillToolsConfig

_PART = re.compile(r"[a-z0-9._-]*[a-z0-9_-]")
"""No separator, no ``.`` / ``..``, and no trailing dot (Windows drops it)."""
_WINDOWS_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?")
_SCP_LIKE = re.compile(r"(?:[^@/]*@)?(?P<host>[^:/@]{2,}):(?P<path>.+)")
"""``git@host:owner/repo``. A one-letter host is a Windows drive."""
_REMOTE_SCHEMES = frozenset({"https", "http", "ssh", "git", "git+ssh", "ssh+git"})
_GITHUB_HOSTS = frozenset({"github.com", "www.github.com", "ssh.github.com"})
_GIT_LOCATION_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")


@dataclass(frozen=True)
class RepoIdentity:
    repo_id: str | None
    reason: str
    """Where the value came from, or why there is none."""


def normalize_repo_id(value: object) -> str:
    """Check a ``repo_id`` written by a person and return it in lower case."""

    if isinstance(value, str):
        text = value.strip().lower()
        parts = text.split("/")
        if len(parts) >= 2 and all(_is_safe_part(part) for part in parts):
            return text
    raise ConfigError(
        "repo_id must look like owner/repo or host/owner/repo "
        f"(letters, digits, '.', '_', '-'): {value!r}"
    )


def repo_id_from_url(url: str) -> str | None:
    """The ``repo_id`` of a remote URL; None for a local path or a name that is not usable."""

    url = url.strip()
    if "://" in url:
        try:
            parsed = urlsplit(url)
            host = parsed.hostname
        except ValueError:
            return None
        if parsed.scheme.lower() not in _REMOTE_SCHEMES:
            return None
        path = parsed.path
    else:
        match = _SCP_LIKE.fullmatch(url)
        if match is None:
            return None
        host, path = match["host"], match["path"]
    if not host:
        return None
    host = host.lower()
    path = path.strip("/").lower().removesuffix(".git")
    if host in _GITHUB_HOSTS:
        if path.count("/") != 1:
            return None
        text = path
    else:
        text = f"{host}/{path}"
    try:
        return normalize_repo_id(text)
    except ConfigError:
        return None


def resolve_repo_identity(config: SkillToolsConfig, directory: Path) -> RepoIdentity:
    """The configured ``repo_id``, else the one of the ``origin`` seen from ``directory``."""

    if config.repo_id is not None:
        return RepoIdentity(config.repo_id, "config")
    url = _origin_url(directory)
    if url is None:
        return RepoIdentity(None, "no git remote named origin")
    repo_id = repo_id_from_url(url)
    if repo_id is None:
        # The URL is not quoted: it may hold a token.
        return RepoIdentity(None, "the URL of origin gives no usable name")
    return RepoIdentity(repo_id, "origin")


def _is_safe_part(part: str) -> bool:
    return _PART.fullmatch(part) is not None and _WINDOWS_DEVICE.fullmatch(part) is None


def repository_root(directory: Path) -> Path | None:
    """The top folder of the git working tree that holds ``directory``."""

    text = _git(directory, "rev-parse", "--show-toplevel")
    return Path(text).resolve() if text else None


def _origin_url(directory: Path) -> str | None:
    return _git(directory, "remote", "get-url", "origin")


def _git(directory: Path, *arguments: str) -> str | None:
    """The output of a read-only git command; None when it fails or prints nothing."""

    # Inside a git hook these point at the repository of the hook, not at ``directory``.
    env = {key: value for key, value in os.environ.items() if key not in _GIT_LOCATION_VARIABLES}
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), *arguments],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            env=env,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None
