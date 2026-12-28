"""User-global CLI index storage and source-bound snapshot validation."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import tempfile
import warnings
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .embedding import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL,
    attach_embeddings,
    build_embedding_text,
    hash_embedding_text,
)
from .entries import ENTRY_KINDS, KIND_HOOK, KIND_SKILL, KIND_TEMPLATE, KIND_TOOL
from ..models import IndexEntry, IndexError
from ..source import CatalogSource, fingerprint_key

INDEX_SCHEMA_VERSION = 4
READABLE_SCHEMA_VERSIONS = (3, 4)
"""Only version 4 may hold rows whose ``embedding`` is ``None`` (built without an API key)."""
DEFAULT_MAX_AGE_DAYS = 7
MAX_LEXICAL_TEXT_BYTES = 1024 * 1024


def lexical_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_DERIVED_ROW_KEYS = {"lexicalHash", "lexicalText", "embedding", "embeddingHash"}


def index_entries_match(index: Mapping[str, Any], entries: Sequence[IndexEntry]) -> bool:
    """Whether the index holds exactly ``entries``, including their displayed metadata."""

    rows = {(row["kind"], row["canonicalId"]): row for row in index["entries"]}
    return len(rows) == len(entries) and all(
        (row := rows.get((entry.kind, entry.canonical_id))) is not None
        and row["lexicalHash"] == lexical_hash(entry.lexical_text)
        and row["embeddingHash"] == hash_embedding_text(build_embedding_text(entry))
        and {key: value for key, value in row.items() if key not in _DERIVED_ROW_KEYS}
        == entry.metadata()
        for entry in entries
    )


def missing_embeddings(index: Mapping[str, Any]) -> int:
    """How many rows have no vector, because they were built without an API key."""

    return sum(row["embedding"] is None for row in index["entries"])


def _is_number_list(value: object, dimensions: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == dimensions
        and all(
            isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item)
            for item in value
        )
    )


def _is_string_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


_ROW_STRING_KEYS = (
    "kind",
    "canonicalId",
    "path",
    "name",
    "description",
    "embeddingHash",
    "lexicalHash",
    "lexicalText",
)
_KIND_STRING_KEYS = {
    KIND_SKILL: ("tool", "plugin"),
    KIND_HOOK: (),
    KIND_TOOL: ("install",),
    KIND_TEMPLATE: ("version", "installTo"),
}
_KIND_LIST_KEYS = {
    KIND_SKILL: ("files",),
    KIND_HOOK: ("agents", "requiresTools"),
    KIND_TOOL: (),
    KIND_TEMPLATE: (),
}


def _validate_row(row: object, *, embedding_optional: bool) -> None:
    if not isinstance(row, dict):
        raise IndexError("CLI skill index contains a non-object row")
    for key in _ROW_STRING_KEYS:
        if not isinstance(row.get(key), str):
            raise IndexError(f"CLI skill index row is missing string field: {key}")
    kind = row["kind"]
    if kind not in ENTRY_KINDS:
        raise IndexError(f"CLI skill index row has an unknown kind: {kind!r}; rebuild the index")
    for key in _KIND_STRING_KEYS[kind]:
        if not isinstance(row.get(key), str):
            raise IndexError(f"CLI skill index {kind} row is missing string field: {key}")
    for key in _KIND_LIST_KEYS[kind]:
        if not _is_string_list(row.get(key)):
            raise IndexError(f"CLI skill index {kind} row has an invalid {key} list")
    if kind == KIND_SKILL:
        status = row.get("status")
        if not isinstance(status, dict) or not isinstance(status.get("key"), str):
            raise IndexError("CLI skill index skill row has an invalid status")
    if embedding_optional and "embedding" in row and row["embedding"] is None:
        return
    if not _is_number_list(row.get("embedding"), EMBEDDING_DIMENSIONS):
        raise IndexError("CLI skill index row has an invalid embedding")


def validate_index(index: object) -> dict[str, Any]:
    """Validate the complete independent CLI schema before it is used."""

    if not isinstance(index, dict):
        raise IndexError("CLI skill index must contain a JSON object")
    schema_version = index.get("schemaVersion")
    if schema_version not in READABLE_SCHEMA_VERSIONS:
        raise IndexError(
            "CLI skill index schema version is unsupported; "
            "rebuild the index with `skill-tools index build`"
        )
    if index.get("embeddingModel") != EMBEDDING_MODEL:
        raise IndexError("CLI skill index embedding model is unsupported; rebuild the index")
    if index.get("embeddingDimensions") != EMBEDDING_DIMENSIONS:
        raise IndexError("CLI skill index embedding dimensions are unsupported; rebuild the index")
    source = index.get("source")
    if (
        not isinstance(source, dict)
        or not isinstance(source.get("descriptor"), dict)
        or not isinstance(source.get("fingerprint"), dict)
        or not isinstance(source.get("fingerprintKey"), str)
    ):
        raise IndexError("CLI skill index has invalid source metadata; rebuild the index")
    if "builtAt" in index and not isinstance(index.get("builtAt"), str):
        raise IndexError("CLI skill index has an invalid builtAt; rebuild the index")
    rows = index.get("entries")
    if not isinstance(rows, list):
        raise IndexError("CLI skill index entries must be a list")
    for row in rows:
        _validate_row(row, embedding_optional=schema_version >= 4)
    return index


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_built_at(index: Mapping[str, Any]) -> datetime | None:
    """Return the index build time, or None when it is absent or unusable."""

    raw = index.get("builtAt")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def index_age(index: Mapping[str, Any], *, now: datetime | None = None) -> timedelta | None:
    """Return how old an index is; None when unknown (missing, broken, or future)."""

    built_at = parse_built_at(index)
    if built_at is None:
        return None
    age = (now or utc_now()) - built_at
    if age < timedelta(0):
        return None
    return age


def is_fresh(
    index: Mapping[str, Any],
    max_age_days: float = DEFAULT_MAX_AGE_DAYS,
    *,
    now: datetime | None = None,
) -> bool:
    """Treat an unknown age as stale so a doubtful index is always rebuilt."""

    if max_age_days <= 0:
        return False
    age = index_age(index, now=now)
    return age is not None and age <= timedelta(days=max_age_days)


def read_index(path: Path, expected_fingerprint: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Read and validate an index, refusing snapshots from another source."""

    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise IndexError(
            f"CLI skill index not found: {path}; run `skill-tools index build`"
        ) from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IndexError(
            f"CLI skill index is unreadable or invalid: {path}; rebuild the index"
        ) from exc
    index = validate_index(parsed)
    if expected_fingerprint is not None:
        actual = index["source"]["fingerprint"]
        if dict(actual) != dict(expected_fingerprint):
            raise IndexError(
                "CLI skill index belongs to another source; run `skill-tools index build`"
            )
    return index


def _temporary_prefix(path: Path, source: CatalogSource) -> str:
    return f".{path.name}.{fingerprint_key(source.fingerprint)[:16]}."


def write_index(index: Mapping[str, Any], path: Path, source: CatalogSource | None = None) -> None:
    """Write an index using a same-directory temporary file and atomic replace."""

    validated = validate_index(dict(index))
    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    prefix = _temporary_prefix(path, source) if source is not None else f".{path.name}."
    for temporary in path.parent.glob(f"{prefix}*.tmp"):
        with contextlib.suppress(OSError):
            temporary.unlink()
    fd, temporary_name = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=path.parent)
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(validated, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            temporary_path.unlink()
        raise IndexError(f"could not atomically write CLI skill index: {exc}") from exc


def make_index(
    entries: Sequence[IndexEntry],
    source: CatalogSource,
    *,
    previous: Mapping[str, Any] | None = None,
    embedder=None,
    api_key: str | None = None,
    stats: dict[str, int] | None = None,
    built_at: datetime | None = None,
) -> dict[str, Any]:
    """Create a source-bound index, reusing vectors from a compatible snapshot.

    A previous snapshot is adopted whenever its embedding contract matches. The
    source fingerprint is deliberately not part of that check: a row's
    ``embeddingHash`` already decides whether its vector is still correct, while
    the fingerprint changes on any unrelated file in the repository.

    Without an API key, a row whose vector cannot be reused gets ``None`` instead.
    """

    previous_index = None
    if previous is not None:
        try:
            candidate = validate_index(dict(previous))
            if (
                candidate["embeddingModel"] == EMBEDDING_MODEL
                and candidate["embeddingDimensions"] == EMBEDDING_DIMENSIONS
            ):
                previous_index = candidate
        except IndexError:
            previous_index = None
    rows = attach_embeddings(
        entries, previous_index, embedder=embedder, api_key=api_key, stats=stats
    )
    indexed_rows = []
    for entry, (embedding, embedding_hash) in zip(entries, rows, strict=True):
        lexical_text = entry.lexical_text
        if len(lexical_text.encode("utf-8")) > MAX_LEXICAL_TEXT_BYTES:
            warnings.warn(
                f"{entry.kind} {entry.canonical_id}: text exceeds the "
                f"{MAX_LEXICAL_TEXT_BYTES}-byte lexical indexing limit; excluded from "
                "lexical search",
                stacklevel=2,
            )
            lexical_text = ""
        indexed_rows.append(
            {
                **entry.metadata(),
                "lexicalHash": lexical_hash(entry.lexical_text),
                "lexicalText": lexical_text,
                "embedding": embedding,
                "embeddingHash": embedding_hash,
            }
        )
    return {
        "schemaVersion": INDEX_SCHEMA_VERSION,
        "embeddingModel": EMBEDDING_MODEL,
        "embeddingDimensions": EMBEDDING_DIMENSIONS,
        "builtAt": (built_at or utc_now()).isoformat(),
        "source": {
            "descriptor": dict(source.descriptor),
            "fingerprint": dict(source.fingerprint),
            "fingerprintKey": fingerprint_key(source.fingerprint),
        },
        "entries": indexed_rows,
    }
