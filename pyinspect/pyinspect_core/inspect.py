"""Orchestrate JSON lookup, cache, download, index, and optional import."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from packaging.version import InvalidVersion, Version

from pyinspect_core.cache import (
    FETCHED_SDIST,
    FETCHED_WHEEL,
    INDEX_NAME,
    LOCK_NAME,
    SNAPSHOT_NAME,
    TREE_DIRNAME,
    WHEELS_DIRNAME,
    CacheState,
    atomic_replace,
    cache_dir,
    exclusive_lock,
    fetched_versions,
    find_fetched,
    load_state,
    remove_incomplete,
    staging_dir,
    write_state,
)
from pyinspect_core.config import (
    EXIT_IMPORT_FAILED,
    EXIT_METADATA_ONLY,
    EXIT_SUCCESS,
    EXIT_SYMBOL_NOT_FOUND,
    SDIST_UNPACK_RATIO,
)
from pyinspect_core.diff import Side, write_diff
from pyinspect_core.environment import get_max_bytes, get_output_dir
from pyinspect_core.importer import (
    ImportResult,
    format_import_lines,
    resolve_module,
    run_isolated_import,
)
from pyinspect_core.index import (
    IMPORT_HEADING,
    collapse_tests,
    extract_wheel,
    format_file_tree,
    format_large_files,
    iter_tree_entries,
    recommended_paths,
    render_index,
    upsert_import_section,
)
from pyinspect_core.layout import find_roots, typed_summary
from pyinspect_core.pypi import (
    ProjectRelease,
    RuntimeRequestError,
    Specifier,
    UsageError,
    DistFile,
    download_file,
    dump_release_snapshot,
    fetch_project_json,
    load_release_snapshot,
    normalize_name,
    parse_release,
    parse_specifier,
    runs_here,
    select_import_wheel,
    select_read_wheel,
    select_sdist,
)
from pyinspect_core.sdist import (
    SdistError,
    SdistTooLargeError,
    extract_sdist,
    unsupported_reason,
)
from pyinspect_core.surface import SymbolSearch, format_surface, parse_symbol, search_symbol

if TYPE_CHECKING:
    import requests

SDIST_UNEXTRACTABLE = "metadata-only:sdist-unextractable"
SDIST_IMPORT_REASON = (
    "no usable wheel on PyPI for this version; --import does not build an sdist, "
    "because that runs its code"
)

ImportRunner = Callable[[Path, str], ImportResult]


@dataclass(frozen=True)
class InspectOutcome:
    exit_code: int
    index_path: Path | None  # the comparison file for ``--diff``
    search: SymbolSearch | None = None  # None also when there was no tree to search


@dataclass(frozen=True)
class _Plan:
    """What to do with one release: _decide's choice, updated by what unpacking finds."""

    fetch: bool
    state: str
    reason: str
    read_file: DistFile | None
    import_wheel: DistFile | None


@dataclass(frozen=True)
class _Options:
    """How the caller asked to inspect a release."""

    pinned: bool
    do_import: bool
    module: str | None
    limit: int
    session: requests.Session | None
    runner: ImportRunner


def _default_import_runner(wheel_path: Path, module: str) -> ImportResult:
    return run_isolated_import(wheel_path, module)


def _decide(
    release: ProjectRelease,
    *,
    pinned: bool,
    do_import: bool,
    max_bytes: int,
) -> tuple[bool, str, str, DistFile | None, DistFile | None]:
    """Return ``(fetch, state, reason, read_file, import_wheel)``.

    ``read_file`` is an sdist only when the version has no usable wheel.
    """
    if not pinned and release.yanked:
        return (
            False,
            "metadata-only:yanked-latest",
            "latest version is yanked; not fetching it",
            None,
            None,
        )

    read = select_read_wheel(release.wheels, allow_yanked=pinned)
    import_w = select_import_wheel(release.wheels, allow_yanked=pinned) if do_import else None

    if do_import and import_w is not None and import_w.size > max_bytes:
        return (
            False,
            "metadata-only:over-size",
            f"import wheel {import_w.filename} is {import_w.size} bytes (max {max_bytes})",
            read,
            import_w,
        )
    if read is None:
        return _decide_sdist(release, pinned=pinned, max_bytes=max_bytes)
    if read.size > max_bytes:
        return (
            False,
            "metadata-only:over-size",
            f"wheel {read.filename} is {read.size} bytes (max {max_bytes})",
            read,
            import_w,
        )
    return True, FETCHED_WHEEL, _fetched_reason(read.filename, read.size), read, import_w


def _decide_sdist(
    release: ProjectRelease, *, pinned: bool, max_bytes: int
) -> tuple[bool, str, str, DistFile | None, None]:
    """``_decide`` for a version without a usable wheel."""
    sdist = select_sdist(release.sdists, allow_yanked=pinned)
    if sdist is None:
        reason = "no wheel, and no .tar.gz or .zip sdist, on PyPI for this version"
        return False, "metadata-only:no-wheel", reason, None, None
    if sdist.size > max_bytes:
        reason = f"no wheel; sdist {sdist.filename} is {sdist.size} bytes (max {max_bytes})"
        return False, "metadata-only:over-size", reason, None, None
    unsupported = unsupported_reason(sdist.filename)
    if unsupported is not None:
        return False, SDIST_UNEXTRACTABLE, f"no wheel; {unsupported}", None, None
    return True, FETCHED_SDIST, _fetched_reason(sdist.filename, sdist.size), sdist, None


def _fetched_reason(filename: str, size: int | None, skipped_links: int = 0) -> str:
    reason = filename if size is None else f"{filename} ({size} bytes)"
    return f"{reason}; links not unpacked: {skipped_links}" if skipped_links else reason


def _import_lines_from_index(index_path: Path) -> list[str] | None:
    if not index_path.is_file():
        return None
    text = index_path.read_text(encoding="utf-8")
    _before, heading, body = text.partition(IMPORT_HEADING)
    if not heading:
        return None
    lines = [line for line in body.splitlines() if line.strip()]
    return lines or None


def _write_index_file(
    directory: Path,
    release: ProjectRelease,
    *,
    state: str,
    reason: str,
    import_lines: list[str] | None,
) -> None:
    tree_root = directory / TREE_DIRNAME
    roots = find_roots(tree_root)
    # Collapse before the tree limit applies, so tests cannot use up the entries.
    entries = collapse_tests(
        iter_tree_entries(tree_root, directory), roots, prefix=f"{TREE_DIRNAME}/"
    )
    text = render_index(
        release,
        state=state,
        reason=reason,
        typed=typed_summary(tree_root, roots),
        tree_lines=format_file_tree(entries, prefix=f"{TREE_DIRNAME}/"),
        large_lines=format_large_files(entries),
        recommended=recommended_paths(tree_root, directory),
        surface_lines=format_surface(tree_root, roots, prefix=f"{TREE_DIRNAME}/"),
        import_lines=import_lines,
    )
    (directory / INDEX_NAME).write_text(text, encoding="utf-8")


def _ensure_file(
    file: DistFile,
    dest_dir: Path,
    *,
    session: requests.Session | None,
) -> Path:
    dest = dest_dir / file.filename
    if dest.is_file() and dest.stat().st_size == file.size:
        return dest
    download_file(file, dest, session=session)
    return dest


def _run_import(
    *,
    tree_root: Path,
    wheel_path: Path | None,
    module: str | None,
    is_sdist: bool,
    runner: ImportRunner,
    no_wheel_reason: str | None = None,
) -> ImportResult:
    if is_sdist:
        return ImportResult(False, module, [], SDIST_IMPORT_REASON)
    chosen, error = resolve_module(tree_root, module)
    if error or not chosen:
        return ImportResult(
            False, chosen, [], error or "could not infer an import name; pass --module"
        )
    if wheel_path is None or not wheel_path.is_file():
        return ImportResult(
            False,
            chosen,
            [],
            no_wheel_reason or "no wheel compatible with this interpreter for --import",
        )
    return runner(wheel_path, chosen)


def _import_is_cached(directory: Path, state: CacheState, module: str | None) -> bool:
    requested, _error = resolve_module(directory / TREE_DIRNAME, module)
    return state.import_ok and state.import_module == requested


def _local_import_wheel(directory: Path, state: CacheState, release: ProjectRelease) -> Path | None:
    """A downloaded wheel that this interpreter can install.

    Only the recorded names: an interrupted download can leave a partial file.
    """
    for name in (state.import_wheel, state.read_wheel):
        if name and runs_here(name, release.requires_python):
            path = directory / WHEELS_DIRNAME / name
            if path.is_file():
                return path
    return None


def _reuse_tree(
    directory: Path,
    release: ProjectRelease,
    state: CacheState,
    *,
    do_import: bool,
    module: str | None,
    wheel_path: Path | None,
    runner: ImportRunner,
    no_wheel_reason: str | None = None,
) -> InspectOutcome:
    """Rewrite the index of a downloaded tree, and import again if that is needed."""
    index_path = directory / INDEX_NAME
    filename = state.read_wheel or "(unknown)"
    read_path = directory / WHEELS_DIRNAME / filename
    size = read_path.stat().st_size if read_path.is_file() else None
    _write_index_file(
        directory,
        release,
        state=state.status,
        reason=_fetched_reason(filename, size, state.skipped_links),
        import_lines=_import_lines_from_index(index_path),
    )
    if not do_import or _import_is_cached(directory, state, module):
        return InspectOutcome(EXIT_SUCCESS, index_path)

    result = _run_import(
        tree_root=directory / TREE_DIRNAME,
        wheel_path=wheel_path,
        module=module,
        is_sdist=state.status == FETCHED_SDIST,
        runner=runner,
        no_wheel_reason=no_wheel_reason,
    )
    updated = upsert_import_section(
        index_path.read_text(encoding="utf-8"), format_import_lines(result)
    )
    index_path.write_text(updated, encoding="utf-8")
    state.import_done = True
    state.import_ok = result.ok
    state.import_module = result.module
    write_state(directory, state)
    return InspectOutcome(EXIT_SUCCESS if result.ok else EXIT_IMPORT_FAILED, index_path)


def _inspect_offline(
    final: Path,
    *,
    do_import: bool,
    module: str | None,
    runner: ImportRunner,
) -> InspectOutcome | None:
    """Answer from the cache alone, or return None. The caller holds the lock."""
    state = load_state(final)
    release = load_release_snapshot(final / SNAPSHOT_NAME)
    if state is None or not state.is_fetched or release is None:
        return None
    wheel_path = None
    if do_import and not _import_is_cached(final, state, module):
        wheel_path = _local_import_wheel(final, state, release)
        if wheel_path is None:
            return None
    return _reuse_tree(
        final,
        release,
        state,
        do_import=do_import,
        module=module,
        wheel_path=wheel_path,
        runner=runner,
    )


def _keeps_existing(existing: CacheState, plan: _Plan) -> bool:
    """Whether the downloaded tree of a fetched ``existing`` state stays in use."""
    # A wheel that is no longer usable on PyPI still shows what gets installed.
    downgrade = existing.status == FETCHED_WHEEL and plan.state == FETCHED_SDIST
    return (
        not plan.fetch
        or plan.read_file is None
        or downgrade
        or existing.read_wheel == plan.read_file.filename
    )


def _reuse_import_wheel(
    final: Path,
    release: ProjectRelease,
    existing: CacheState,
    plan: _Plan,
    options: _Options,
) -> tuple[Path | None, str | None, str | None]:
    """Find or download the wheel for importing from a reused tree.

    Return ``(wheel_path, downloaded_name, no_wheel_reason)``. ``downloaded_name``
    is set only when the planned import wheel is the one to use.
    """
    if not options.do_import or _import_is_cached(final, existing, options.module):
        return None, None, None
    if plan.import_wheel is not None and plan.import_wheel.size <= options.limit:
        wheel_path = _ensure_file(
            plan.import_wheel, final / WHEELS_DIRNAME, session=options.session
        )
        return wheel_path, plan.import_wheel.filename, None
    wheel_path = _local_import_wheel(final, existing, release)
    # ``reason`` is about the import wheel only in these two cases.
    if plan.import_wheel is not None or (release.yanked and not options.pinned):
        return wheel_path, None, plan.reason
    return wheel_path, None, None


def _reuse_existing(
    final: Path,
    release: ProjectRelease,
    existing: CacheState,
    plan: _Plan,
    options: _Options,
) -> InspectOutcome:
    (final / SNAPSHOT_NAME).write_text(dump_release_snapshot(release), encoding="utf-8")
    wheel_path, downloaded_name, no_wheel_reason = _reuse_import_wheel(
        final, release, existing, plan, options
    )
    if downloaded_name is not None:
        existing.import_wheel = downloaded_name
    return _reuse_tree(
        final,
        release,
        existing,
        do_import=options.do_import,
        module=options.module,
        wheel_path=wheel_path,
        runner=options.runner,
        no_wheel_reason=no_wheel_reason,
    )


def _unpack_read_file(staging: Path, plan: _Plan, options: _Options) -> tuple[_Plan, int]:
    """Download and unpack the read file. Return ``(plan, skipped_links)``.

    An sdist that cannot be unpacked turns the plan into a metadata-only one.
    """
    if not plan.fetch or plan.read_file is None:
        return plan, 0
    wheels_dir = staging / WHEELS_DIRNAME
    wheels_dir.mkdir()
    read_path = _ensure_file(plan.read_file, wheels_dir, session=options.session)
    if plan.state != FETCHED_SDIST:
        extract_wheel(read_path, staging / TREE_DIRNAME)
        return plan, 0
    try:
        skipped_links = extract_sdist(
            read_path, staging / TREE_DIRNAME, max_total=options.limit * SDIST_UNPACK_RATIO
        )
    except SdistError as exc:
        too_large = isinstance(exc, SdistTooLargeError)
        state = "metadata-only:over-size" if too_large else SDIST_UNEXTRACTABLE
        reason = f"no wheel; sdist {plan.read_file.filename} was not unpacked: {exc}"
        shutil.rmtree(wheels_dir, ignore_errors=True)
        return replace(plan, fetch=False, state=state, reason=reason), 0
    reason = _fetched_reason(plan.read_file.filename, plan.read_file.size, skipped_links)
    return replace(plan, reason=reason), skipped_links


def _staged_import(staging: Path, plan: _Plan, options: _Options) -> ImportResult | None:
    """Import from the unpacked staging directory, or return None without ``--import``."""
    if not options.do_import:
        return None
    if not plan.fetch or plan.read_file is None:
        return ImportResult(False, options.module, [], "metadata-only; not importing")
    wheel_path = None
    if plan.import_wheel is not None:
        wheel_path = _ensure_file(
            plan.import_wheel, staging / WHEELS_DIRNAME, session=options.session
        )
    return _run_import(
        tree_root=staging / TREE_DIRNAME,
        wheel_path=wheel_path,
        module=options.module,
        is_sdist=plan.state == FETCHED_SDIST,
        runner=options.runner,
    )


def _new_state(
    plan: _Plan, result: ImportResult | None, options: _Options, skipped_links: int
) -> CacheState:
    stored_read = plan.read_file.filename if plan.read_file and plan.fetch else None
    stored_import = plan.import_wheel.filename if plan.import_wheel and plan.fetch else None
    return CacheState(
        status=plan.state if plan.fetch else "metadata-only",
        reason=plan.state,
        max_bytes=options.limit,
        read_wheel=stored_read,
        import_wheel=stored_import,
        import_done=bool(options.do_import),
        import_ok=bool(result is not None and result.ok),
        import_module=result.module if result is not None else None,
        skipped_links=skipped_links,
    )


def _fill_cache(
    final: Path, release: ProjectRelease, plan: _Plan, options: _Options
) -> InspectOutcome:
    """Build the cache directory in staging, then swap it into place."""
    staging = staging_dir(final)
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)

    try:
        (staging / SNAPSHOT_NAME).write_text(dump_release_snapshot(release), encoding="utf-8")
        plan, skipped_links = _unpack_read_file(staging, plan, options)
        result = _staged_import(staging, plan, options)
        import_lines = format_import_lines(result) if result is not None else None
        _write_index_file(
            staging,
            release,
            state=plan.state,
            reason=plan.reason,
            import_lines=import_lines,
        )
        write_state(staging, _new_state(plan, result, options, skipped_links))
        atomic_replace(staging, final)
    except BaseException:  # Ctrl-C too: nothing else removes this process's staging directory.
        shutil.rmtree(staging, ignore_errors=True)
        raise

    index_path = final / INDEX_NAME
    if not plan.fetch:
        return InspectOutcome(EXIT_METADATA_ONLY, index_path)
    if options.do_import and result is not None and not result.ok:
        return InspectOutcome(EXIT_IMPORT_FAILED, index_path)
    return InspectOutcome(EXIT_SUCCESS, index_path)


def _inspect_locked(
    final: Path,
    release: ProjectRelease,
    *,
    pinned: bool,
    do_import: bool,
    module: str | None,
    limit: int,
    session: requests.Session | None,
    runner: ImportRunner,
) -> InspectOutcome:
    """Reuse or fill the cache directory with a fresh ``release``. The caller holds the lock."""
    plan = _Plan(*_decide(release, pinned=pinned, do_import=do_import, max_bytes=limit))
    options = _Options(
        pinned=pinned,
        do_import=do_import,
        module=module,
        limit=limit,
        session=session,
        runner=runner,
    )

    remove_incomplete(final)
    existing = load_state(final)

    if existing is not None and existing.is_fetched and _keeps_existing(existing, plan):
        return _reuse_existing(final, release, existing, plan, options)
    return _fill_cache(final, release, plan, options)


def _fetch_release(
    spec: Specifier, root: Path, *, session: requests.Session | None
) -> ProjectRelease:
    try:
        return parse_release(fetch_project_json(spec, session=session))
    except RuntimeRequestError as exc:
        # Never fall back to these: an old version must not pass for the latest one.
        cached = [path.name for path in fetched_versions(root, spec.name).values()]
        if not cached:
            raise
        raise RuntimeRequestError(
            f"{exc}\ncached versions: {', '.join(cached)} "
            f"(readable without network access as {spec.name}==VERSION)"
        ) from exc


def _with_search(outcome: InspectOutcome, parts: tuple[str, ...] | None) -> InspectOutcome:
    """Add the ``--symbol`` matches. The caller holds the lock: the tree can be replaced."""
    if parts is None or outcome.index_path is None or outcome.exit_code != EXIT_SUCCESS:
        return outcome
    tree_root = outcome.index_path.parent / TREE_DIRNAME
    search = search_symbol(tree_root, parts, prefix=f"{tree_root.as_posix()}/")
    code = EXIT_SUCCESS if search.lines else EXIT_SYMBOL_NOT_FOUND
    return InspectOutcome(code, outcome.index_path, search)


def _parse_diff(spec: Specifier, version: str) -> Specifier:
    try:
        Version(version)
    except InvalidVersion as exc:
        raise UsageError(f"--diff takes a version such as 1.2.3, not {version!r}") from exc
    return Specifier(name=spec.name, version=version.strip(), pinned=True)


def _run_diff(
    spec: Specifier,
    other: Specifier,
    root: Path,
    *,
    refresh: bool,
    limit: int,
    session: requests.Session | None,
) -> InspectOutcome:
    """Fetch both versions as usual, then compare them under one lock."""

    def reject_same(version: str | None) -> None:
        if version is not None and Version(version) == Version(other.version or ""):
            raise UsageError(f"--diff needs two different versions; both are {version}")

    reject_same(spec.version)
    # Look up both before any file is written: either one can be missing on PyPI.
    found: list[tuple[Specifier, Path | None, ProjectRelease | None]] = []
    for item in (spec, other):
        cached = None
        if item.version is not None and not refresh:
            cached = find_fetched(root, item.name, item.version)
        release = _fetch_release(item, root, session=session) if cached is None else None
        if item is spec and release is not None:
            reject_same(release.version)
        found.append((item, cached, release))

    sides: list[Side] = []
    with exclusive_lock(root / normalize_name(spec.name) / LOCK_NAME):
        for item, cached, release in found:
            outcome = None
            if cached is not None:
                outcome = _inspect_offline(
                    cached, do_import=False, module=None, runner=_default_import_runner
                )
            if outcome is None:
                release = release or _fetch_release(item, root, session=session)
                outcome = _inspect_locked(
                    cache_dir(root, release.name, release.version),
                    release,
                    pinned=item.pinned,
                    do_import=False,
                    module=None,
                    limit=limit,
                    session=session,
                    runner=_default_import_runner,
                )
            sides.append(_load_side(outcome))
        path = write_diff(*sides)
    fetched = all(side.state.is_fetched for side in sides)
    return InspectOutcome(EXIT_SUCCESS if fetched else EXIT_METADATA_ONLY, path)


def _load_side(outcome: InspectOutcome) -> Side:
    directory = outcome.index_path.parent if outcome.index_path is not None else None
    state = load_state(directory) if directory is not None else None
    release = load_release_snapshot(directory / SNAPSHOT_NAME) if directory is not None else None
    if directory is None or state is None or release is None:
        raise RuntimeRequestError(f"the cache could not be read back: {directory}")
    return Side(directory, release, state)


def run_inspect(
    specifier: str,
    *,
    do_import: bool = False,
    module: str | None = None,
    symbol: str | None = None,
    diff: str | None = None,
    refresh: bool = False,
    output_dir: Path | None = None,
    max_bytes: int | None = None,
    session: requests.Session | None = None,
    import_runner: ImportRunner | None = None,
) -> InspectOutcome:
    if module and not do_import:
        raise UsageError("--module requires --import")
    if symbol is not None and do_import:
        raise UsageError("--symbol cannot be combined with --import")
    if diff is not None and (do_import or symbol is not None):
        raise UsageError("--diff cannot be combined with --import or --symbol")
    parts = parse_symbol(symbol) if symbol is not None else None
    if symbol is not None and parts is None:
        raise UsageError(f"--symbol must be a dotted Python name: {symbol!r}")

    spec = parse_specifier(specifier)
    root = output_dir if output_dir is not None else get_output_dir()
    limit = max_bytes if max_bytes is not None else get_max_bytes()
    runner = import_runner or _default_import_runner

    if diff is not None:
        other = _parse_diff(spec, diff)
        return _run_diff(spec, other, root, refresh=refresh, limit=limit, session=session)

    if spec.version is not None and not refresh:
        cached = find_fetched(root, spec.name, spec.version)
        if cached is not None:
            with exclusive_lock(cached.parent / LOCK_NAME):
                outcome = _inspect_offline(
                    cached, do_import=do_import, module=module, runner=runner
                )
                if outcome is not None:
                    return _with_search(outcome, parts)

    release = _fetch_release(spec, root, session=session)
    final = cache_dir(root, release.name, release.version)
    with exclusive_lock(final.parent / LOCK_NAME):
        outcome = _inspect_locked(
            final,
            release,
            pinned=spec.pinned,
            do_import=do_import,
            module=module,
            limit=limit,
            session=session,
            runner=runner,
        )
        return _with_search(outcome, parts)
