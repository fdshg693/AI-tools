"""Lexical and semantic search over the CLI-only index snapshot."""

from __future__ import annotations

import math
import re
import warnings
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from .embedding import (
    EMBEDDING_DIMENSIONS,
    SEARCH_TIMEOUT_SECONDS,
    fetch_embeddings,
    resolve_api_key,
)
from .build import read_index
from .entries import ENTRY_KINDS
from ..models import EmbeddingError, SearchResult
from ..source import display_skill_path

_CJK = "\u3005\u3040-\u30ff\u3400-\u9fff"
# A run of Japanese, or a run of other letters and digits: "PDFから" holds the word "pdf".
_TOKEN = re.compile(rf"[{_CJK}]+|[^\W_{_CJK}]+")
_CJK_START = re.compile(rf"[{_CJK}]")
_HIRAGANA_ONLY = re.compile(r"[\u3040-\u309f]+")
_LEXICAL_FIELDS = ("lexicalText", "name", "description")
_SNIPPET_LIMIT = 240
_RRF_K = 60
METHOD_HYBRID = "hybrid"
METHOD_LEXICAL = "lexical"


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not left:
        return float("nan")
    if any(not math.isfinite(value) for value in (*left, *right)):
        return float("nan")
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return float("nan")
    return sum(a * b for a, b in zip(left, right, strict=True)) / (left_norm * right_norm)


def _tokens(text: str) -> list[str]:
    result: list[str] = []
    for token in _TOKEN.findall(text.casefold()):
        if _CJK_START.match(token):
            result.extend(token[index : index + 2] for index in range(max(1, len(token) - 1)))
        else:
            result.append(token)
    return result


def _query_tokens(query: str) -> list[str]:
    """The query's distinct terms, without Japanese pairs that match almost any text.

    A pair of hiragana is mostly particles and inflections ("から", "する"). A query made
    only of such pairs keeps them all.
    """

    tokens = sorted(set(_tokens(query)))
    return [token for token in tokens if not _HIRAGANA_ONLY.fullmatch(token)] or tokens


def _tie_break(row: Mapping[str, Any]) -> tuple[int, str]:
    """Order equal scores by ``(kind, ID)``: an ID alone is not unique across kinds."""

    return ENTRY_KINDS.index(row["kind"]), row["canonicalId"]


def _bm25_scores(query: str, rows: Sequence[Mapping[str, Any]]) -> list[tuple[int, float]]:
    """Rank rows by the sum of their body, name, and description scores.

    Each field is scored on its own, so a match in a short name or description is not
    diluted by a long body.
    """

    query_terms = _query_tokens(query)
    totals: dict[int, float] = {}
    for field in _LEXICAL_FIELDS:
        documents = [_tokens(row[field]) for row in rows]
        average_length = sum(map(len, documents)) / max(1, len(documents))
        for term in query_terms:
            frequencies = [document.count(term) for document in documents]
            document_frequency = sum(frequency > 0 for frequency in frequencies)
            if not document_frequency:
                continue
            inverse_frequency = math.log(
                1 + (len(documents) - document_frequency + 0.5) / (document_frequency + 0.5)
            )
            for index, frequency in enumerate(frequencies):
                if frequency == 0:
                    continue
                length_norm = 1.5 * (
                    1 - 0.75 + 0.75 * len(documents[index]) / max(1, average_length)
                )
                score = inverse_frequency * frequency * 2.5 / (frequency + length_norm)
                totals[index] = totals.get(index, 0.0) + score
    return sorted(totals.items(), key=lambda item: (-item[1], _tie_break(rows[item[0]])))


def _snippet(text: str, query: str) -> str | None:
    flat = re.sub(r"\s+", " ", text).strip()
    folded = flat.casefold()
    positions = [folded.find(token) for token in _query_tokens(query) if folded.find(token) >= 0]
    if not positions:
        return None
    start_at = min(positions)
    start = max(0, min(start_at - _SNIPPET_LIMIT // 3, len(flat) - _SNIPPET_LIMIT))
    end = min(len(flat), start + _SNIPPET_LIMIT)
    snippet = flat[start:end]
    if start:
        snippet = "..." + snippet
    if end < len(flat):
        snippet += "..."
    return snippet


def _query_embedding(
    query: str,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None,
    api_key: str,
) -> list[float]:
    if embedder is None:
        vectors = fetch_embeddings([query], api_key=api_key, timeout=SEARCH_TIMEOUT_SECONDS)
    else:
        vectors = list(embedder([query]))
    if len(vectors) != 1 or len(vectors[0]) != EMBEDDING_DIMENSIONS:
        raise EmbeddingError("query embedding has unexpected dimensions")
    return [float(value) for value in vectors[0]]


def _semantic_ranking(
    query: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None,
    api_key: str | None,
) -> list[tuple[int, float]] | None:
    """Rank rows by meaning, or warn why that is not possible and return None."""

    without_embedding = sum(row["embedding"] is None for row in rows)
    if not rows:
        return None
    if without_embedding == len(rows):
        _warn_lexical_only(
            "the index has no embeddings; to add them, set OPENROUTER_API_KEY and run "
            "`skill-tools index build`"
        )
        return None
    if embedder is None:
        api_key = api_key or resolve_api_key()
        if not api_key:
            _warn_lexical_only("OPENROUTER_API_KEY is not set")
            return None
    try:
        query_embedding = _query_embedding(query, embedder, api_key or "")
    except EmbeddingError as exc:
        _warn_lexical_only(" ".join(str(exc).split()))
        return None
    if without_embedding:
        warnings.warn(
            f"{without_embedding} of {len(rows)} searched items have no embedding and rank lower "
            "than they should; set OPENROUTER_API_KEY and run `skill-tools index build`",
            stacklevel=3,
        )
    semantic: list[tuple[int, float]] = []
    for row_index, row in enumerate(rows):
        if row["embedding"] is None:
            continue
        score = cosine_similarity(query_embedding, row["embedding"])
        if math.isfinite(score):
            semantic.append((row_index, score))
    return sorted(semantic, key=lambda item: (-item[1], _tie_break(rows[item[0]])))


def _warn_lexical_only(reason: str) -> None:
    warnings.warn(f"searched by words only, without semantic search: {reason}", stacklevel=4)


def search_index(
    query: str,
    index: Mapping[str, Any],
    *,
    kinds: Collection[str] | None = None,
    top_k: int = 10,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None = None,
    api_key: str | None = None,
) -> list[SearchResult]:
    """Rank the snapshot's rows of ``kinds`` (all when None); no source tree is rescanned.

    Without an API key, without embeddings in the index, or when the API fails, the rows are
    ranked by words only: a warning says why, and every result's ``method`` is ``lexical``.
    """

    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    if top_k < 0:
        raise ValueError("top_k must not be negative")
    searched = frozenset(ENTRY_KINDS if kinds is None else kinds)
    if not searched <= frozenset(ENTRY_KINDS):
        raise ValueError(f"kinds must be among {', '.join(ENTRY_KINDS)}")
    descriptor = index.get("source", {}).get("descriptor")
    if not isinstance(descriptor, dict):
        descriptor = None
    # Filter before ranking: BM25 statistics and RRF ranks depend on the searched set.
    rows = [row for row in index["entries"] if row["kind"] in searched]
    semantic = _semantic_ranking(query, rows, embedder=embedder, api_key=api_key)
    method = METHOD_LEXICAL if semantic is None else METHOD_HYBRID
    semantic_ranks = {row_index: rank for rank, (row_index, _) in enumerate(semantic or (), 1)}
    lexical = _bm25_scores(query, rows)
    lexical_ranks = {row_index: rank for rank, (row_index, _) in enumerate(lexical, 1)}
    candidates = set(semantic_ranks) | set(lexical_ranks)
    ranked = sorted(
        candidates,
        key=lambda row_index: (
            -sum(
                1 / (_RRF_K + rank)
                for rank in (semantic_ranks.get(row_index), lexical_ranks.get(row_index))
                if rank is not None
            ),
            _tie_break(rows[row_index]),
        ),
    )
    results: list[SearchResult] = []
    for row_index in ranked[:top_k]:
        row = rows[row_index]
        score = sum(
            1 / (_RRF_K + rank)
            for rank in (semantic_ranks.get(row_index), lexical_ranks.get(row_index))
            if rank is not None
        )
        status = row.get("status")
        agents = row.get("agents")
        results.append(
            SearchResult(
                kind=row["kind"],
                path=display_skill_path(row["path"], descriptor),
                canonical_id=row["canonicalId"],
                name=row["name"],
                description=row["description"],
                score=score,
                snippet=_snippet(row["lexicalText"], query),
                method=method,
                tool=row.get("tool"),
                plugin=row.get("plugin"),
                status=None if status is None else status["key"],
                agents=None if agents is None else tuple(agents),
                install=row.get("install"),
                version=row.get("version"),
                install_to=row.get("installTo"),
                bundle=row.get("bundle"),
            )
        )
    return results


def search_path(
    query: str,
    index_path: Path,
    *,
    expected_fingerprint: Mapping[str, str] | None = None,
    kinds: Collection[str] | None = None,
    top_k: int = 10,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None = None,
    api_key: str | None = None,
) -> list[SearchResult]:
    """Load a validated source-bound index and search its snapshot."""

    index = read_index(index_path, expected_fingerprint=expected_fingerprint)
    return search_index(query, index, kinds=kinds, top_k=top_k, embedder=embedder, api_key=api_key)
