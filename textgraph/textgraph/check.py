from __future__ import annotations

import os
from collections import Counter
from collections.abc import Container, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from .anchors import anchors_of, has_anchor, is_markdown, names_heading, similar_anchors
from .config import Config
from .frontmatter import is_safe_replacement
from .resolve import (
    EXACT,
    FRONTMATTER,
    GIT_RENAME,
    GIT_RENAME_BASENAME,
    IMPLIED_SUFFIX,
    UNIQUE_BASENAME,
    UNIQUE_SUFFIX,
    UNRESOLVED,
    FileIndex,
    _join,
    _lookup_cascade,
    _parent,
    _split_target,
    fallback_candidates,
    narrow_candidates,
    written_bases,
    written_from,
    written_variants,
)
from .scan import Link, document_paths, is_script_file, is_under, scan_links, script_paths
from .scope import Scope
from .snapshot import GitTree, Snapshot, abs_path, run_git

# The target, or the file holding the link, was moved by the compared change.
MOVED = "moved"
APPLYABLE = frozenset({UNIQUE_SUFFIX, GIT_RENAME, MOVED})
AMBIGUOUS = "ambiguous"
SUGGESTED = "suggested"
# The target is on disk, but nobody ran ``git add`` for it.
UNTRACKED = "untracked"
# The submodule has the target, but its parent records an older commit.
STALE_POINTER = "stale-pointer"
# The file is there, but it has no such heading.
MISSING_ANCHOR = "missing-anchor"
EXTERNAL = "external"
# Why a link is external: it exists on disk, it is a gitignored file that has
# not been generated here, it leaves a repository whose parent is unknown, git
# has it in another repository, or it points into a submodule that is not here.
ON_DISK = "on-disk"
IGNORED = "ignored"
OUTSIDE = "outside-root"
OTHER_REPOSITORY = "other-repository"
NO_SUBMODULE = "submodule-missing"


@dataclass(frozen=True)
class Finding:
    source: str
    raw: str
    kind: str
    line: int
    status: str
    confidence: str
    suggested: tuple[str, ...]
    replacement: str | None

    @property
    def applyable(self) -> bool:
        return (
            self.status == SUGGESTED
            and self.confidence in APPLYABLE
            and self.replacement is not None
        )

    @property
    def is_problem(self) -> bool:
        """Whether this finding counts toward a failing exit code."""
        return self.status != EXTERNAL


# A raw path with any of these characters in a script is a template or a code
# fragment (f"{name}.md", "[x](...)" in a regex, "$HOME/...", "*.md"), not a
# link someone wrote to a file. ``is_script_noise`` also drops raws with a
# backslash and raws with neither "/" nor ".". Documents keep reporting all of
# them: there such a link is a real typo.
SCRIPT_NOISE_CHARS = frozenset("{}[]$*")


def find_broken_links(
    tree: Snapshot, config: Config, *, scripts: bool = False, under: Sequence[str] = ("",)
) -> list[Finding]:
    """Links that do not name an existing file as written.

    ``under`` limits which files are read for links. Targets are always looked
    up in the whole tree.
    """
    sources = _under(document_paths(tree, config), under)
    if scripts:
        sources += _under(script_paths(tree, config), under)
    broken = _broken_links(tree, config, sources)
    verdicts = _verdicts(tree, broken)
    renames = RenameIndex(
        tree.root, tree.files, commit=tree.treeish if isinstance(tree, GitTree) else None
    )
    findings = [
        _verdict_finding(tree, link, *verdicts[link])
        if link in verdicts
        else _suggest(link, tree.files, renames)
        for link in broken
    ]
    findings.sort(key=lambda item: (item.source, item.line, item.raw))
    return findings


def split_new(
    scope: Scope, config: Config, findings: Sequence[Finding]
) -> tuple[list[Finding], list[Finding]]:
    """Split broken links into (made by the change, there before it).

    A link was there before when the same file, or the file it was moved from,
    had the same link and it was broken then. Equal links are told apart by
    count. Only the files that hold a broken link now are read again.
    """
    before = scope.before
    if before is None or not findings:
        return list(findings), []
    origins: dict[str, str] = {}
    for source in {finding.source for finding in findings}:
        origin = source if source in before.files else scope.changes.moved.get(source)
        if origin is not None:
            origins[source] = origin
    links = _broken_links(before, config, sorted(set(origins.values())))
    verdicts = _verdicts(before, links)
    remaining = Counter(
        (link.source, link.raw, link.kind == FRONTMATTER)
        for link in links
        if link not in verdicts or verdicts[link][0] != EXTERNAL
    )
    new: list[Finding] = []
    old: list[Finding] = []
    for finding in findings:
        key = (origins.get(finding.source, ""), finding.raw, finding.kind == FRONTMATTER)
        if remaining[key] > 0:
            remaining[key] -= 1
            old.append(finding)
        else:
            new.append(finding)
    return new, old


def with_prefix(finding: Finding, prefix: str) -> Finding:
    """The finding with its paths as seen from the parent repository."""
    if not prefix:
        return finding
    return replace(
        finding,
        source=f"{prefix}/{finding.source}",
        suggested=tuple(f"{prefix}/{path}" for path in finding.suggested),
    )


def _broken_links(tree: Snapshot, config: Config, sources: Sequence[str]) -> list[Link]:
    """Links whose file, or whose heading in that file, is not as written.

    The latter have the confidence ``MISSING_ANCHOR``.
    """
    unintended: list[Link] = []
    anchored: list[Link] = []
    for link in scan_links(tree, config, sources):
        if config.ignores_target(_split_target(link.raw)[0]):
            continue
        if is_script_file(link.source) and is_script_noise(link.raw):
            continue
        if not is_intended_resolution(link):
            unintended.append(link)
        elif _is_heading_link(link):
            anchored.append(link)
    targets = sorted({link.resolved for link in anchored if link.resolved is not None})
    tree.load(targets)
    anchors = {path: _anchors_in(tree, path) for path in targets}
    for link in anchored:
        assert link.resolved is not None
        known = anchors[link.resolved]
        if known is not None and not has_anchor(_anchor(link), known):
            unintended.append(replace(link, confidence=MISSING_ANCHOR))
    return unintended


def _anchor(link: Link) -> str:
    return _split_target(link.raw)[1] or ""


def _is_heading_link(link: Link) -> bool:
    # ``[[page#Heading]]`` and ``@./file`` are not links on GitHub: the first
    # one names the heading by its text, the second one has no anchors.
    return (
        link.kind in ("markdown", "ref")
        and link.resolved is not None
        and is_markdown(link.resolved)
        and bool(anchor := _anchor(link))
        and names_heading(anchor)
    )


def _anchors_in(tree: Snapshot, path: str) -> frozenset[str] | None:
    text = tree.read_text(path)
    return None if text is None else anchors_of(text)


def _verdict_finding(tree: Snapshot, link: Link, status: str, confidence: str) -> Finding:
    finding = _finding(link, status=status, confidence=confidence, suggested=())
    if status != MISSING_ANCHOR or link.resolved is None:
        return finding
    # Shown only: which heading took the place of the old one is a guess.
    similar = similar_anchors(_anchor(link), _anchors_in(tree, link.resolved) or ())
    return replace(finding, suggested=tuple(f"{link.resolved}#{anchor}" for anchor in similar))


def _under(paths: Iterable[str], scopes: Sequence[str]) -> list[str]:
    return [path for path in paths if is_under(path, scopes)]


def is_script_noise(raw: str) -> bool:
    if any(char in SCRIPT_NOISE_CHARS for char in raw):
        return True
    # Escapes and regex fragments ("^\\", "\\d+", "./AGENTS.md\\n") carry a backslash.
    if "\\" in raw:
        return True
    # Code such as ``FORMATTERS[fmt](results)`` yields a bare word with neither
    # a directory separator nor an extension; scripts rarely link that way.
    return "/" not in raw and "." not in raw


def _verdicts(tree: Snapshot, links: Sequence[Link]) -> dict[Link, tuple[str, str]]:
    """(status, confidence) of the links that need no search for candidates.

    Those are the external ones, which cannot be called broken, and the broken
    ones whose file is known to exist: a ``git add`` or the heading is missing.
    """
    verdicts: dict[Link, tuple[str, str]] = {}
    absent: dict[Link, list[tuple[Snapshot, str]]] = {}
    for link in links:
        if link.confidence == MISSING_ANCHOR:
            verdicts[link] = (MISSING_ANCHOR, MISSING_ANCHOR)
            continue
        if tree.reads_disk and _exists_on_disk(
            tree.root, link.raw, written_from(link.source, link.kind)
        ):
            verdicts[link] = (EXTERNAL, ON_DISK)
            continue
        places, reason = _places(tree, link)
        if any(place.has(path) for place, path in places):
            reason = OTHER_REPOSITORY
        if reason is not None:
            verdicts[link] = (EXTERNAL, reason)
        else:
            absent[link] = places
    # A generated file is absent from a fresh clone and from CI. Asking git
    # about the rules gives the same answer there as where the file exists.
    asked: dict[Snapshot, set[str]] = {}
    for places in absent.values():
        for place, path in places:
            asked.setdefault(place, set()).add(path)
    ignored = {place: place.ignored(paths) for place, paths in asked.items()}
    for link, places in absent.items():
        if any(path in ignored[place] for place, path in places):
            verdicts[link] = (EXTERNAL, IGNORED)
        elif any(_only_in_newer_commit(tree, place, path) for place, path in places):
            verdicts[link] = (STALE_POINTER, STALE_POINTER)
        elif any(
            place.is_index and os.path.exists(abs_path(place.root, path)) for place, path in places
        ):
            verdicts[link] = (UNTRACKED, UNTRACKED)
    return verdicts


def _only_in_newer_commit(tree: Snapshot, place: Snapshot, path: str) -> bool:
    """Whether ``place`` is a submodule whose checked-out commit has the path."""
    if place is tree or place is tree.parent or not isinstance(place, GitTree) or place.is_index:
        return False
    head = place.head()
    return head is not None and head.has(path)


def find_elsewhere(tree: Snapshot, link: Link) -> tuple[Snapshot, str] | None:
    """The other repository the link leads into, and the file or directory there."""
    for place, path in _places(tree, link)[0]:
        hit = path if not path else _lookup_cascade(path, "", place.files)
        if hit is not None:
            return place, hit
    return None


def _places(tree: Snapshot, link: Link) -> tuple[list[tuple[Snapshot, str]], str | None]:
    """Where the written path may lead: repositories, and paths inside them.

    Source-relative first, then root-relative, each also with ``IMPLIED_SUFFIX`` appended.
    The second value is set when one of them cannot be looked up from here: it
    is the reason to call the link external if the others do not have it.
    """
    path_part, _anchor = _split_target(link.raw)
    if not path_part:
        return [], None
    top, base = _climb(tree, _parent(written_from(link.source, link.kind)), path_part)
    if _join(base, path_part) is None:
        return [], _outside_reason(tree, top, link)
    variants = [path_part]
    if not PurePosixPath(path_part).suffix:
        variants.append(f"{path_part.rstrip('/')}{IMPLIED_SUFFIX}")
    places: list[tuple[Snapshot, str]] = []
    reason: str | None = None
    for start, start_dir in ((top, base), (tree, "")):
        for variant in variants:
            path = _join(start_dir, variant)
            if path is None:
                continue
            place = _descend(tree, start, path)
            if place is None:
                reason = NO_SUBMODULE
            else:
                places.append(place)
    return places, reason


def _climb(tree: Snapshot, source_dir: str, path_part: str) -> tuple[Snapshot, str]:
    """Go up to parent repositories until the written path stays inside the root.

    Returns the repository reached and the link's source directory as seen from
    it. With no parent left, the path may still lead outside.
    """
    top, base = tree, source_dir
    while _join(base, path_part) is None and top.parent is not None:
        base = f"{top.prefix}/{base}" if base else top.prefix
        top = top.parent
    return top, base


def _outside_reason(tree: Snapshot, top: Snapshot, link: Link) -> str | None:
    """Why a path leading outside every known repository is called external.

    ``None`` means there is no such reason.
    """
    if not top.disk_outside:
        return OUTSIDE
    if _exists_on_disk(tree.root, link.raw, written_from(link.source, link.kind)):
        return ON_DISK
    return None if top.has_superproject else OUTSIDE


def _descend(origin: Snapshot, tree: Snapshot, path: str) -> tuple[Snapshot, str] | None:
    """Follow ``path`` into submodules; ``None`` when one is not available."""
    while (above := tree.gitlink_above(path)) is not None:
        if tree is origin.parent and above == origin.prefix:
            # Back into the repository being checked: as it is, not as recorded.
            inner: Snapshot | None = origin
        else:
            inner = tree.submodule(above)
        if inner is None:
            return None
        tree, path = inner, path[len(above) + 1 :]
    return tree, path


def _exists_on_disk(root: Path, raw: str, source: str) -> bool:
    """Whether the written path names a file or directory on disk.

    Tries the resolver's ``written_bases`` and ``written_variants``, but joins
    OS paths so ``..`` may leave the root.
    """
    path_part, _anchor = _split_target(raw)
    rel_parts = [part for part in path_part.split("/") if part]
    if not rel_parts:
        return False
    bases = [abs_path(root, base) for base in written_bases(path_part, _parent(source))]
    variants = [variant.split("/") for variant in written_variants("/".join(rel_parts))]
    for base in bases:
        for parts in variants:
            try:
                if os.path.exists(os.path.normpath(os.path.join(base, *parts))):
                    return True
            except (OSError, ValueError):
                continue
    return False


@dataclass(frozen=True)
class RenameDestinations:
    """Rename destinations (staged or committed) that still exist.

    ``exact`` holds renames whose old path equals the link's old path.
    ``basename`` holds renames that only share the basename; they are hints,
    not proof, so they are never applied automatically.
    """

    exact: tuple[str, ...] = ()
    basename: tuple[str, ...] = ()


MAX_RENAME_CHAIN = 64

_STAGED_RENAMES = ("diff", "--cached", "-M", "--diff-filter=R", "--name-status")
_COMMITTED_RENAMES = ("log", "--diff-filter=R", "-M", "--name-status", "--pretty=format:")


class RenameIndex:
    """The repository's renames, read from git at most once per run.

    Nothing is read until the first lookup, so a run without broken links
    never calls git. Pairs are kept newest first: staged renames (a move made
    with ``git mv`` but not committed yet is the latest fact), then committed
    renames in ``git log`` order. A destination that no longer exists is
    followed through later renames (A→B, then B→C gives C).
    """

    def __init__(
        self, root: Path, current_files: Container[str], *, commit: str | None = None
    ) -> None:
        self._root = root
        # Read history up to this commit instead of HEAD and what is staged.
        self._commit = commit
        self._current = current_files
        self._pairs: list[tuple[str, str]] | None = None
        self._by_src: dict[str, list[int]] = {}
        self._by_name: dict[str, list[int]] = {}

    def lookup(self, *, basename: str, old_path: str | None) -> RenameDestinations:
        if not basename:
            return RenameDestinations()
        pairs = self._load()
        if not pairs:
            return RenameDestinations()
        if old_path:
            exact = _unique_keep_order(
                dest for index in self._by_src.get(old_path, ()) for dest in self._final(index)
            )
            if exact:
                return RenameDestinations(exact=tuple(exact))
        return RenameDestinations(
            basename=tuple(
                _unique_keep_order(
                    dest for index in self._by_name.get(basename, ()) for dest in self._final(index)
                )
            )
        )

    def _final(self, start: int) -> list[str]:
        """Existing destinations reached from pair ``start``.

        Only renames newer than the current one (smaller index) are followed,
        so an unrelated older rename that reused a path is not a link in the
        chain, and the walk always ends. The depth cap bounds pathological
        histories.
        """
        assert self._pairs is not None
        out: list[str] = []
        stack = [(start, 0)]
        seen: set[int] = set()
        while stack:
            index, depth = stack.pop()
            if index in seen:
                continue
            seen.add(index)
            dest = self._pairs[index][1]
            if dest in self._current:
                out.append(dest)
                continue
            if depth >= MAX_RENAME_CHAIN:
                continue
            newer = [later for later in self._by_src.get(dest, ()) if later < index]
            # The stack is LIFO; push the oldest first so the newest is tried first.
            stack.extend((later, depth + 1) for later in reversed(newer))
        return out

    def _load(self) -> list[tuple[str, str]]:
        if self._pairs is not None:
            return self._pairs
        pairs: list[tuple[str, str]] = []
        if (self._root / ".git").exists():
            if self._commit is None:
                pairs.extend(self._git_pairs(_STAGED_RENAMES))
                pairs.extend(self._git_pairs(_COMMITTED_RENAMES))
            else:
                pairs.extend(self._git_pairs((*_COMMITTED_RENAMES, self._commit)))
        for index, (src, dest) in enumerate(pairs):
            self._by_src.setdefault(src, []).append(index)
            for name in {PurePosixPath(src).name, PurePosixPath(dest).name}:
                self._by_name.setdefault(name, []).append(index)
        self._pairs = pairs
        return pairs

    def _git_pairs(self, args: tuple[str, ...]) -> list[tuple[str, str]]:
        # core.quotepath=false keeps non-ASCII paths (Japanese file names)
        # verbatim instead of octal-escaped and quoted.
        result = run_git(self._root, "-c", "core.quotepath=false", *args)
        if result.returncode != 0:
            return []
        pairs: list[tuple[str, str]] = []
        for line in result.stdout.decode("utf-8", errors="replace").splitlines():
            parsed = _parse_rename_line(line)
            if parsed is not None:
                pairs.append(parsed)
        return pairs


def finding_to_dict(finding: Finding) -> dict[str, object]:
    return {
        "source": finding.source,
        "line": finding.line,
        "raw": finding.raw,
        "kind": finding.kind,
        "status": finding.status,
        "confidence": finding.confidence,
        "suggested": list(finding.suggested),
        "replacement": finding.replacement,
    }


def findings_to_json(findings: Iterable[Finding], *, external: int) -> dict[str, object]:
    return {"findings": [finding_to_dict(finding) for finding in findings], "external": external}


def git_rename_destinations(
    root: Path,
    *,
    basename: str,
    old_path: str | None,
    current_files: Container[str],
) -> RenameDestinations:
    """One-off lookup; ``check``/``fix`` share a :class:`RenameIndex` instead."""
    return RenameIndex(root, current_files).lookup(basename=basename, old_path=old_path)


def rewrite_raw(original_raw: str, target: str, source: str) -> str:
    path_part, anchor = _split_target(original_raw)
    if path_part.startswith("./") or path_part.startswith("../"):
        new_path = posix_relpath(target, _parent(source))
    else:
        new_path = target
    if anchor:
        return f"{new_path}#{anchor}"
    return new_path


def is_intended_resolution(link: Link) -> bool:
    """A link needs attention unless the written path itself is right.

    Non-exact resolutions (``unique-suffix`` / ``unique-basename``) only work
    because the resolver guessed, so they are reported. Wiki links are the
    exception: ``[[name]]`` means "the page called name", so a unique basename
    is their intended resolution.
    """
    return link.confidence == EXACT or (link.kind == "wiki" and link.confidence == UNIQUE_BASENAME)


def _suggest(link: Link, files: FileIndex, renames: RenameIndex) -> Finding:
    # A basename hit that shares no directory name with the link is a
    # coincidence (another README.md, another SKILL.md), not a candidate.
    if (
        link.resolved is not None
        and link.confidence != UNRESOLVED
        and (link.confidence != UNIQUE_BASENAME or narrow_candidates(link.raw, [link.resolved]))
    ):
        return _finding(
            link,
            status=SUGGESTED,
            confidence=link.confidence,
            suggested=(link.resolved,),
        )
    candidates = narrow_candidates(link.raw, fallback_candidates(link.raw, files))
    renamed = _rename_destinations(link, renames, has_candidates=bool(candidates))
    for destinations, confidence in (
        (renamed.exact, GIT_RENAME),
        (tuple(narrow_candidates(link.raw, renamed.basename)), GIT_RENAME_BASENAME),
        # Only basename hits can be narrowed down to one (suffix hits always
        # contain the link's directory names), and a basename guess is never
        # applied automatically.
        (tuple(candidates), UNIQUE_BASENAME),
    ):
        finding = _finding_for_candidates(link, destinations, confidence)
        if finding is not None:
            return finding
    return _finding(link, status=UNRESOLVED, confidence=UNRESOLVED, suggested=())


def _rename_destinations(
    link: Link, renames: RenameIndex, *, has_candidates: bool
) -> RenameDestinations:
    path_part, _anchor = _split_target(link.raw)
    basename = PurePosixPath(path_part).name if path_part else ""
    source_dir = _parent(written_from(link.source, link.kind))
    old_path = _join(source_dir, path_part) if path_part else None
    if old_path:
        return renames.lookup(basename=basename, old_path=old_path)
    if has_candidates:
        return RenameDestinations()
    return renames.lookup(basename=basename, old_path=None)


def _finding_for_candidates(
    link: Link, candidates: tuple[str, ...], confidence: str
) -> Finding | None:
    if not candidates:
        return None
    if len(candidates) > 1:
        return _finding(link, status=AMBIGUOUS, confidence=AMBIGUOUS, suggested=candidates)
    return _finding(link, status=SUGGESTED, confidence=confidence, suggested=candidates)


def _finding(
    link: Link,
    *,
    status: str,
    confidence: str,
    suggested: tuple[str, ...],
) -> Finding:
    replacement = None
    if len(suggested) == 1:
        replacement = rewrite_raw(link.raw, suggested[0], written_from(link.source, link.kind))
        if link.kind == FRONTMATTER and not is_safe_replacement(link.raw, replacement):
            replacement = None
    return Finding(
        source=link.source,
        raw=link.raw,
        kind=link.kind,
        line=link.line,
        status=status,
        confidence=confidence,
        suggested=suggested,
        replacement=replacement,
    )


def _parse_rename_line(line: str) -> tuple[str, str] | None:
    if not line or not line.startswith("R") or "\t" not in line:
        return None
    parts = line.split("\t")
    if len(parts) < 3:
        return None
    src = parts[1].replace("\\", "/")
    dest = parts[2].replace("\\", "/")
    if not src or not dest:
        return None
    return src, dest


def _unique_keep_order(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        out.append(value)
    return out


def posix_relpath(target: str, start_dir: str) -> str:
    start_parts = [part for part in start_dir.split("/") if part not in ("", ".")]
    target_parts = [part for part in target.split("/") if part not in ("", ".")]
    common = 0
    for left, right in zip(start_parts, target_parts, strict=False):
        if left != right:
            break
        common += 1
    ups = [".."] * (len(start_parts) - common)
    downs = target_parts[common:]
    parts = ups + downs
    if not parts:
        return "."
    rel = "/".join(parts)
    if not rel.startswith(".."):
        return f"./{rel}"
    return rel
