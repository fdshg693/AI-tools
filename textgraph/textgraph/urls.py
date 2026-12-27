"""Which http(s) URLs a run looks at, and where they are written."""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .config import Config
from .extract import extract_urls
from .fetch import BROKEN, OK, UNVERIFIED, Verdict, check_urls
from .scan import document_paths, is_under
from .scope import Scope
from .snapshot import GitError, GitTree, Snapshot, abs_path, is_checked_out, run_git, split_nul

# Hosts for examples and for the local machine: nobody expects them to answer.
_EXAMPLE_HOSTS = ("example.com", "example.org", "example.net")
_LOCAL_SUFFIXES = (".localhost", ".example", ".test", ".invalid", ".local")
# "127.1" and "0x7f.1" are addresses too, and no top-level domain is a number.
_NUMERIC_LABEL = re.compile(r"\d+|0x[0-9a-f]*")

_GITHUB_REMOTE = re.compile(
    r"(?:https?://(?:[^/@]+@)?|ssh://git@|git@)github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class UrlPlace:
    """One place where ``url`` is written."""

    source: str
    line: int
    url: str


def find_urls(scope: Scope, config: Config, under: Sequence[str] = ("",)) -> list[UrlPlace]:
    """The URLs to check in the documents in ``under``, in file order.

    With two points in time, only URLs that no document had before the change:
    moving a document or repeating a known URL adds nothing to check.
    """
    sources = [path for path in document_paths(scope.after, config) if is_under(path, under)]
    places = [
        place
        for place in _places(scope.after, sources)
        if is_checkable(place.url) and not config.ignores_url(place.url)
    ]
    if places and scope.before is not None:
        # All documents, whatever ``under`` is: the URL may come from any of them.
        before = _places(scope.before, document_paths(scope.before, config))
        known = {place.url for place in before}
        places = [place for place in places if place.url not in known]
    return places


def judge(
    found: Sequence[tuple[Scope, Config, Sequence[UrlPlace]]], *, deadline: float | None = None
) -> list[tuple[UrlPlace, Verdict]]:
    """Each place, with its path from the first repository, and what its URL leads to."""
    judged: list[tuple[UrlPlace, Verdict | None]] = []
    for scope, config, places in found:
        repositories = LocalRepositories(scope.after, config.url_default_branch)
        # Per repository: a missing file is only broken for the repository itself.
        known = {url: _verdict_from(repositories, url) for url in {place.url for place in places}}
        judged += [(with_prefix(place, scope.prefix), known[place.url]) for place in places]
    asked = check_urls(
        [place.url for place, verdict in judged if verdict is None],
        may_follow=is_checkable,
        deadline=deadline,
    )
    return [(place, verdict or asked[place.url]) for place, verdict in judged]


def _verdict_from(repositories: LocalRepositories, url: str) -> Verdict | None:
    exists = repositories.has(url)
    if exists is None:
        return None
    return Verdict(OK) if exists else Verdict(BROKEN, "no such file in this repository")


def judged_to_json(judged: Sequence[tuple[UrlPlace, Verdict]]) -> dict[str, object]:
    def rows(status: str) -> list[dict[str, object]]:
        return [
            {"source": place.source, "line": place.line, "url": place.url, "reason": verdict.reason}
            for place, verdict in judged
            if verdict.status == status
        ]

    return {
        "findings": rows(BROKEN),
        "unverified": rows(UNVERIFIED),
        "checked": len({place.url for place, _ in judged}),
    }


def is_checkable(url: str) -> bool:
    """Whether ``url`` leads to a public host and carries no credentials."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
        # Reading the port is what rejects a placeholder like "host:PORT".
        _ = parts.port
    except ValueError:
        return False
    if "@" in parts.netloc or "." not in host or _is_address(host):
        return False
    if host.endswith(_LOCAL_SUFFIXES):
        return False
    return not any(host == name or host.endswith(f".{name}") for name in _EXAMPLE_HOSTS)


class LocalRepositories:
    """Answers for GitHub URLs of the default branch, from the clones at hand.

    A file that is only on a work branch is a 404 on GitHub until the merge, so
    these URLs are looked up in the checked repository, in the one it is a
    submodule of, and in the submodules of both.
    """

    def __init__(self, tree: Snapshot, branch: str) -> None:
        self._tree = tree
        self._branch = branch
        self._opened: dict[Path, Snapshot] = {}

    def has(self, url: str) -> bool | None:
        """Whether the target exists; ``None`` when only GitHub can tell."""
        target = _github_target(url, self._branch)
        if target is None:
            return None
        name, path = target
        if name == self._own_name:
            return _lists(self._tree, path)
        root = self._others.get(name)
        if root is None:
            return None
        # That clone may be behind the default branch: a missing file proves nothing.
        with suppress(GitError):
            if _lists(self._open(root), path):
                return True
        return None

    @cached_property
    def _own_name(self) -> str | None:
        return _origin_name(self._tree.root)

    @cached_property
    def _others(self) -> dict[str, Path]:
        root = self._tree.root
        found = _submodule_names(root)
        # Asked from git, not from ``Snapshot.parent``: that is only set with
        # --recurse-submodules.
        result = run_git(root, "rev-parse", "--show-superproject-working-tree")
        answer = os.fsdecode(result.stdout).rstrip("\r\n")
        if result.returncode == 0 and answer:
            parent = Path(answer)
            found |= _submodule_names(parent)
            name = _origin_name(parent)
            if name is not None:
                found[name] = parent
        return found

    def _open(self, root: Path) -> Snapshot:
        if root not in self._opened:
            self._opened[root] = GitTree.index(root)
        return self._opened[root]


def _github_target(url: str, branch: str) -> tuple[str, str] | None:
    """``owner/repo`` in lower case and the path, for a file or folder of ``branch``."""
    parts = urlsplit(url)
    if (parts.hostname or "") not in ("github.com", "www.github.com"):
        return None
    segments = unquote(parts.path).split("/", 4)
    if len(segments) < 5 or segments[3] not in ("blob", "tree"):
        return None
    inside = f"{segments[4]}/"
    if not inside.startswith(f"{branch}/"):
        return None
    path = inside.removeprefix(f"{branch}/").rstrip("/")
    if any(part in ("", ".", "..") for part in path.split("/")) and path:
        return None
    return f"{segments[1]}/{segments[2]}".lower(), path


def _lists(tree: Snapshot, path: str) -> bool:
    # Not ``Snapshot.has``: it ignores case, and GitHub does not.
    return not path or path in tree.files or path in tree.files.dirs


def _origin_name(root: Path) -> str | None:
    result = run_git(root, "config", "--get", "remote.origin.url")
    return _github_name(os.fsdecode(result.stdout).strip())


def _submodule_names(root: Path) -> dict[str, Path]:
    """The checked-out submodules of the repository at ``root`` by their GitHub name."""
    if not (root / ".gitmodules").is_file():
        return {}
    result = run_git(
        root, "config", "-z", "-f", ".gitmodules", "--get-regexp", r"^submodule\..*\.(path|url)$"
    )
    values = dict(entry.split("\n", 1) for entry in split_nul(result.stdout) if "\n" in entry)
    found: dict[str, Path] = {}
    for key, path in values.items():
        if not key.endswith(".path"):
            continue
        name = _github_name(values.get(f"{key.removesuffix('.path')}.url", ""))
        if name is not None and is_checked_out(abs_path(root, path)):
            found[name] = abs_path(root, path)
    return found


def _github_name(remote: str) -> str | None:
    match = _GITHUB_REMOTE.fullmatch(remote)
    return match[1].lower() if match else None


def with_prefix(place: UrlPlace, prefix: str) -> UrlPlace:
    return replace(place, source=f"{prefix}/{place.source}") if prefix else place


def places_to_json(places: Iterable[UrlPlace]) -> dict[str, object]:
    return {
        "urls": [{"source": place.source, "line": place.line, "url": place.url} for place in places]
    }


def _places(tree: Snapshot, sources: Sequence[str]) -> list[UrlPlace]:
    tree.load(sources)
    places: list[UrlPlace] = []
    for source in sources:
        found = extract_urls(tree.read_text(source) or "")
        # "[https://a.dev](https://a.dev)" is one place.
        places += dict.fromkeys(UrlPlace(source, item.line, item.url) for item in found)
    return places


def _is_address(host: str) -> bool:
    if _NUMERIC_LABEL.fullmatch(host.rsplit(".", 1)[-1]):
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True
