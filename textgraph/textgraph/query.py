from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from .check import find_elsewhere, is_intended_resolution
from .config import Config
from .resolve import EXACT, UNRESOLVED, FileIndex, lookup_candidates, resolve_link
from .scan import Link, document_paths, scan_links
from .scope import Scope
from .snapshot import Snapshot

MODIFIED = "modified"
DELETED = "deleted"
MOVED = "moved"


@dataclass(frozen=True)
class QueryTarget:
    path: str | None
    candidates: tuple[str, ...]
    error: str | None


@dataclass(frozen=True)
class ImpactResult:
    target: str
    inbound: tuple[Link, ...]
    outbound: tuple[Link, ...]
    unresolved: tuple[Link, ...]


@dataclass(frozen=True)
class ChangedTarget:
    """A changed file, and the links to it from files the change left alone."""

    path: str
    change: str
    moved_to: str | None
    inbound: tuple[Link, ...]


def all_files(scopes: Sequence[Scope]) -> FileIndex:
    """The files of every repository, by their path from the first one."""
    if len(scopes) == 1:
        return scopes[0].after.files
    return FileIndex(
        [_prefixed(scope.prefix, path) for scope in scopes for path in scope.after.files]
    )


def all_links(scopes: Sequence[Scope], configs: Sequence[Config]) -> list[Link]:
    """The links of every document, also followed from one repository to another."""
    prefixes = {scope.after.root: scope.prefix for scope in scopes}
    links: list[Link] = []
    for scope, config in zip(scopes, configs, strict=True):
        sources = document_paths(scope.after, config)
        links += _joined_links(scope.after, config, sources, scope.prefix, prefixes)
    return links


def changed_targets(scopes: Sequence[Scope], configs: Sequence[Config]) -> list[ChangedTarget]:
    """What the change touched and other documents point to, sorted by path.

    Files that are part of the change are not listed as sources. The others
    are the same before and after, so their links are read as of before: that
    is where a deleted or moved target can still be found.
    """
    prefixes = {scope.after.root: scope.prefix for scope in scopes}
    changes: dict[str, tuple[str, str | None]] = {}
    links: list[Link] = []
    for scope, config in zip(scopes, configs, strict=True):
        if scope.before is None:
            continue
        touched: dict[str, tuple[str, str | None]] = {
            # A submodule's pointer is not a file someone describes.
            **{
                path: (MODIFIED, None)
                for path in scope.changes.changed - scope.after.gitlinks.keys()
            },
            **{path: (DELETED, None) for path in scope.changes.deleted},
            **{
                old: (MOVED, _prefixed(scope.prefix, new))
                for new, old in scope.changes.moved.items()
            },
        }
        changes.update({_prefixed(scope.prefix, path): what for path, what in touched.items()})
        sources = [path for path in document_paths(scope.before, config) if path not in touched]
        links += _joined_links(scope.before, config, sources, scope.prefix, prefixes)
    inbound: dict[str, list[Link]] = {}
    for link in links:
        if link.resolved in changes and is_intended_resolution(link):
            inbound.setdefault(link.resolved, []).append(link)
    return [
        ChangedTarget(path, *changes[path], inbound=tuple(inbound[path]))
        for path in sorted(inbound)
    ]


def _joined_links(
    tree: Snapshot,
    config: Config,
    sources: Iterable[str],
    prefix: str,
    prefixes: dict[Path, str],
) -> list[Link]:
    """Links with the paths of both ends as seen from the first repository."""
    links: list[Link] = []
    for link in scan_links(tree, config, sources):
        resolved, confidence = link.resolved, link.confidence
        where = prefix
        if len(prefixes) > 1 and not is_intended_resolution(link):
            found = find_elsewhere(tree, link)
            if found is not None and found[0].root in prefixes:
                where, resolved, confidence = prefixes[found[0].root], found[1], EXACT
        links.append(
            replace(
                link,
                source=_prefixed(prefix, link.source),
                resolved=None if resolved is None else _prefixed(where, resolved),
                confidence=confidence,
            )
        )
    return links


def _prefixed(prefix: str, path: str) -> str:
    return f"{prefix}/{path}" if prefix and path else prefix or path


def resolve_target(raw: str, root: Path, files: FileIndex, *, cwd: Path) -> QueryTarget:
    normalized = _to_repo_posix(raw, root)
    if normalized is None:
        return QueryTarget(path=None, candidates=(), error="path is outside the repository")
    source = _cwd_source(root, cwd)
    hit = resolve_link(normalized, source, files)
    if hit.resolved is not None:
        if hit.resolved not in files:
            return QueryTarget(path=None, candidates=(), error=f"not a file: {raw}")
        return QueryTarget(path=hit.resolved, candidates=(), error=None)
    candidates = tuple(lookup_candidates(normalized, files))
    if candidates:
        return QueryTarget(path=None, candidates=candidates, error="ambiguous path")
    return QueryTarget(path=None, candidates=(), error=f"no such file: {raw}")


def impact_for(links: Sequence[Link], target: str) -> ImpactResult:
    # A document's links to its own headings say nothing about other files.
    links = [link for link in links if not link.raw.startswith("#")]
    inbound = tuple(link for link in links if link.resolved == target)
    outbound_all = [link for link in links if link.source == target]
    outbound = tuple(link for link in outbound_all if link.confidence != UNRESOLVED)
    unresolved = tuple(link for link in outbound_all if link.confidence == UNRESOLVED)
    return ImpactResult(
        target=target,
        inbound=inbound,
        outbound=outbound,
        unresolved=unresolved,
    )


def impact_json(result: ImpactResult) -> dict[str, object]:
    return {
        "target": result.target,
        "inbound": [
            {
                "source": link.source,
                "raw": link.raw,
                "line": link.line,
                "confidence": link.confidence,
            }
            for link in result.inbound
        ],
        "outbound": [
            {
                "raw": link.raw,
                "resolved": link.resolved,
                "line": link.line,
                "confidence": link.confidence,
            }
            for link in result.outbound
        ],
        "unresolved": [
            {
                "raw": link.raw,
                "line": link.line,
                "confidence": link.confidence,
            }
            for link in result.unresolved
        ],
    }


def changed_targets_json(targets: Sequence[ChangedTarget]) -> dict[str, object]:
    return {
        "targets": [
            {
                "target": target.path,
                "change": target.change,
                "moved_to": target.moved_to,
                "inbound": [
                    {"source": link.source, "raw": link.raw, "line": link.line}
                    for link in target.inbound
                ],
            }
            for target in targets
        ]
    }


def _to_repo_posix(raw: str, root: Path) -> str | None:
    path = Path(raw)
    if path.is_absolute() or (len(raw) >= 2 and raw[1] == ":"):
        try:
            relative = path.resolve().relative_to(root.resolve())
        except ValueError:
            return None
        return relative.as_posix()
    text = raw.replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def _cwd_source(root: Path, cwd: Path) -> str:
    try:
        relative = cwd.resolve().relative_to(root.resolve())
    except ValueError:
        return "_query"
    posix = relative.as_posix()
    if posix == ".":
        return "_query"
    return f"{posix}/_query"
