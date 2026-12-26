"""`index build` / `index search`."""

from __future__ import annotations

import argparse
import json
import sys
import warnings
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from ..config import create_source
from ..index.build import (
    DEFAULT_MAX_AGE_DAYS,
    index_age,
    index_entries_match,
    is_fresh,
    make_index,
    missing_embeddings,
    read_index,
    write_index,
)
from ..index.entries import ENTRY_KINDS, SkippedKind, collect_entries, load_kind_entries
from ..index.embedding import EMBEDDING_MODEL, resolve_api_key
from ..index.search import search_index
from ..models import (
    CatalogError,
    IndexEntry,
    IndexError,
    SearchResult,
    SourceError,
)
from .arguments import (
    _examples,
    _add_runtime_arguments,
    _configured_source_description,
    _index_matches_configured_source,
    _load_runtime_config,
    _source_description,
)


def _add_index_command(commands) -> None:
    index = commands.add_parser(
        "index",
        help="build and search the CLI-only index of skills, hooks, tools, and templates (lexical + embeddings)",
        description=(
            "The CLI's own index (index.path), separate from the skills site's index. "
            "OPENROUTER_API_KEY in the environment (or in tools/skill-tools/.env of a source "
            "checkout) adds semantic search; without it, both commands work with words only. "
            "Freshness gate, embedding reuse, and ranking: "
            "docs/index-and-search.md."
        ),
    )
    sub = index.add_subparsers(dest="index_command", required=True, metavar="<index command>")
    _add_build_index_command(sub)
    _add_search_command(sub)


def _add_search_command(sub) -> None:
    search = sub.add_parser(
        "search",
        help="search the CLI-only global index snapshot",
        description=(
            "Rank the skills, distributable hooks, registered tools, and templates in the "
            "saved index together; --kind narrows the search. The `canonicalId` of a result is what "
            "`skills install`, `hooks install`, `tools install`, or `templates install` accepts for "
            "its kind (`tools install` needs a local source). "
            "A GitHub source is not fetched again. Without OPENROUTER_API_KEY, or when the "
            "embedding API fails, the search uses words only and says so on stderr (`method: "
            "lexical` in --json). A missing index or an index of another source exits non-zero; "
            "a fingerprint mismatch or an old index only warns. With a local source, results no "
            "longer in the source's catalog are warned about (`inSourceCatalog: false` in "
            "--json); run `index build` to refresh."
        ),
        epilog=_examples(
            'skill-tools index search --query "search skills locally with vectors"',
            'skill-tools index search -q "..." --kind skill --top 5 --json',
            'skill-tools index search -q "..." --kind hook --kind tool',
            'skill-tools index search -q "..." --kind template',
        ),
    )
    _add_runtime_arguments(search)
    search.add_argument("--query", "-q", required=True, help="search query")
    search.add_argument(
        "--kind",
        action="append",
        choices=ENTRY_KINDS,
        help="search only this kind; repeatable (default: every kind)",
    )
    search.add_argument("--top", "-k", type=int, default=10, help="number of results to show")
    search.add_argument("--json", action="store_true", help="write results as JSON")


def _add_build_index_command(sub) -> None:
    build_index = sub.add_parser(
        "build",
        help="rebuild the CLI-only global index from the configured source",
        description=(
            "Write the CLI index for the configured source: its skills, distributable hooks, "
            "registered tools, and templates. The rebuild is skipped while the index is younger than "
            "--max-age-days and the entries and the embedding settings are unchanged. Without "
            "OPENROUTER_API_KEY, vectors that cannot be reused are left out with a warning; the "
            "next build with the key adds them. When the "
            "hook, tool, or template catalog cannot be read, that kind is left out with a warning."
        ),
        epilog=_examples("skill-tools index build", "skill-tools index build --force"),
    )
    _add_runtime_arguments(build_index)
    build_index.add_argument(
        "--force",
        action="store_true",
        help="rebuild even when the existing index is still fresh",
    )
    build_index.add_argument(
        "--max-age-days",
        type=float,
        default=DEFAULT_MAX_AGE_DAYS,
        help=(
            "skip the rebuild while the existing index is younger than this "
            f"(default: {DEFAULT_MAX_AGE_DAYS}; 0 always rebuilds)"
        ),
    )


def _print_warnings(caught: Sequence[warnings.WarningMessage]) -> None:
    for warning in caught:
        print(f"warning: {warning.message}", file=sys.stderr)


def _read_search_index(config):
    """Load the snapshot, matching on source identity rather than fingerprint.

    A local fingerprint covers every visible file in the repository, so it drifts
    on changes that cannot affect the stored vectors. Searching is therefore a
    warning, not an error, when only the fingerprint moved.
    """

    index = read_index(config.index.path)
    if not _index_matches_configured_source(index, config):
        raise IndexError("CLI skill index belongs to another source; run `skill-tools index build`")
    age = index_age(index)
    if age is None:
        print(
            "warning: CLI skill index has no known build time; "
            "consider running `skill-tools index build`",
            file=sys.stderr,
        )
    elif age.days > DEFAULT_MAX_AGE_DAYS:
        print(
            f"warning: CLI skill index is {age.days} days old; "
            "consider running `skill-tools index build`",
            file=sys.stderr,
        )
    return index


_UNKNOWN_IDS_SHOWN = 5


def _check_results_in_catalog(config, results: Sequence[SearchResult]) -> list[bool | None]:
    """Whether each result is in the configured local source's current catalog.

    The index is matched on source identity, not content, so it can still list
    items that were moved, unregistered, or no longer distributed since it was
    built; installing such an ID fails. Results are shown as stored either way.
    Only the catalogs of the kinds found are read, and one that cannot be read
    leaves only its own kind unchecked (``None``). Only a local source is checked:
    a GitHub source must not touch the network here.
    """

    if config.source.type != "local" or not results:
        return [None] * len(results)
    try:
        source = create_source(config)
    except SourceError as exc:
        print(
            f"warning: could not check results against the source catalog: {exc}", file=sys.stderr
        )
        return [None] * len(results)
    known: dict[str, set[str]] = {}
    for kind in ENTRY_KINDS:
        if all(result.kind != kind for result in results):
            continue
        try:
            entries = load_kind_entries(source, kind)
        except (CatalogError, SourceError) as exc:
            print(
                f"warning: could not check {kind} results against the source catalog: {exc}",
                file=sys.stderr,
            )
            continue
        known[kind] = {entry.canonical_id for entry in entries}
    return [
        result.canonical_id in known[result.kind] if result.kind in known else None
        for result in results
    ]


def _warn_about_unknown_results(
    results: Sequence[SearchResult], in_catalog: Sequence[bool | None]
) -> None:
    unknown = [
        f"{result.kind} {result.canonical_id}"
        for result, ok in zip(results, in_catalog, strict=False)
        if ok is False
    ]
    if not unknown:
        return
    shown = ", ".join(unknown[:_UNKNOWN_IDS_SHOWN])
    if len(unknown) > _UNKNOWN_IDS_SHOWN:
        shown += f", and {len(unknown) - _UNKNOWN_IDS_SHOWN} more"
    print(
        f"warning: {len(unknown)} of {len(results)} result(s) are not in the source's current "
        f"catalog (the index is out of sync with the source): {shown}; "
        "run `skill-tools index build`",
        file=sys.stderr,
    )


def _result_payload(result: SearchResult, in_source_catalog: bool | None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": result.kind,
        "path": result.path,
        "canonicalId": result.canonical_id,
        "name": result.name,
        "description": result.description,
        "tool": result.tool,
        "plugin": result.plugin,
        "status": None if result.status is None else {"key": result.status},
        "score": result.score,
        "snippet": result.snippet,
        "method": result.method,
        "inSourceCatalog": in_source_catalog,
    }
    if result.agents is not None:
        payload["agents"] = list(result.agents)
    if result.install is not None:
        payload["install"] = result.install
    if result.version is not None:
        payload["version"] = result.version
    if result.install_to is not None:
        payload["installTo"] = result.install_to
    if result.bundle is not None:
        payload["bundle"] = dict(result.bundle)
    return payload


def _print_search_table(results: Sequence[SearchResult]) -> None:
    if not results:
        print("(no results)")
        return
    print("\t".join(["score", "kind", "canonical_id", "path", "name", "snippet"]))
    for result in results:
        print(
            "\t".join(
                [
                    f"{result.score:.4f}",
                    result.kind,
                    result.canonical_id,
                    result.path,
                    result.name,
                    result.snippet or "",
                ]
            )
        )


def _command_search(
    args: argparse.Namespace,
    cwd: Path,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None,
) -> int:
    config = _load_runtime_config(args, cwd)
    if args.top < 0:
        raise CatalogError("--top must not be negative")
    index = _read_search_index(config)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        results = search_index(
            args.query, index, kinds=args.kind, top_k=args.top, embedder=embedder
        )
    _print_warnings(caught)
    in_catalog = _check_results_in_catalog(config, results)
    _warn_about_unknown_results(results, in_catalog)
    if args.json:
        payload = [
            _result_payload(result, flag) for result, flag in zip(results, in_catalog, strict=False)
        ]
        print(json.dumps(payload, indent=2))
    else:
        _print_search_table(results)
    return 0


def _existing_index(config):
    try:
        return read_index(config.index.path)
    except IndexError:
        return None


def _skip_for_freshness(
    args: argparse.Namespace, config, previous, entries, *, can_embed: bool
) -> bool:
    """Skip only when the index age, every entry, and every vector it could have are current."""

    if getattr(args, "force", False) or previous is None:
        return False
    max_age_days = getattr(args, "max_age_days", DEFAULT_MAX_AGE_DAYS)
    if not _index_matches_configured_source(previous, config):
        return False
    if can_embed and missing_embeddings(previous):
        return False
    return is_fresh(previous, max_age_days) and index_entries_match(previous, entries)


def _warn_about_missing_embeddings(index) -> None:
    missing = missing_embeddings(index)
    if missing:
        print(
            f"warning: {missing} of {len(index['entries'])} entries have no embedding because "
            "OPENROUTER_API_KEY is not set, so semantic search does not cover them; set it and "
            "run `skill-tools index build` to add them",
            file=sys.stderr,
        )


def _warn_about_skipped_kinds(skipped: Sequence[SkippedKind]) -> None:
    for item in skipped:
        print(
            f"warning: {item.kind}s are left out of the index because their catalog could not "
            f"be read: {item.reason}; fix it and run `skill-tools index build` again",
            file=sys.stderr,
        )


def _kind_counts(entries: Sequence[IndexEntry]) -> str:
    counts = Counter(entry.kind for entry in entries)
    return ", ".join(f"{kind}s: {counts[kind]}" for kind in ENTRY_KINDS)


def _command_build_index(
    args: argparse.Namespace,
    cwd: Path,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None,
) -> int:
    config = _load_runtime_config(args, cwd)
    previous = _existing_index(config)
    source = create_source(config)
    entries, skipped = collect_entries(source)
    _warn_about_skipped_kinds(skipped)
    can_embed = embedder is not None or resolve_api_key() is not None
    if _skip_for_freshness(args, config, previous, entries, can_embed=can_embed):
        print(
            f"Index is up to date: {config.index.path} "
            f"(builtAt: {previous.get('builtAt')}); use --force to rebuild"
        )
        _warn_about_missing_embeddings(previous)
        print(f"source: {_configured_source_description(config)}", file=sys.stderr)
        return 0
    stats: dict[str, int] = {}
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        index = make_index(entries, source, previous=previous, embedder=embedder, stats=stats)
        write_index(index, config.index.path, source)
    _print_warnings(caught)
    _warn_about_missing_embeddings(index)
    print(
        f"Wrote {len(entries)} entries ({_kind_counts(entries)}) to {config.index.path} "
        f"(embeddingModel: {index.get('embeddingModel', EMBEDDING_MODEL)}, "
        f"embedded: {stats.get('embedded', 0)}, reused: {stats.get('reused', 0)})"
    )
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return 0
