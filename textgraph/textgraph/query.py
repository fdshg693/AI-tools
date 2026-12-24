from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .resolve import UNRESOLVED, FileIndex, lookup_candidates, resolve_link
from .scan import Link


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
