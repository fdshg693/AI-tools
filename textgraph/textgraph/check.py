from __future__ import annotations

import json
import os
import subprocess
from collections import Counter
from collections.abc import Container, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .config import Config
from .resolve import (
    EXACT,
    GIT_RENAME,
    GIT_RENAME_BASENAME,
    UNIQUE_BASENAME,
    UNIQUE_SUFFIX,
    UNRESOLVED,
    FileIndex,
    _join,
    _parent,
    _split_target,
    fallback_candidates,
    narrow_candidates,
)
from .scan import Link, document_paths, is_under, scan_links, script_paths
from .snapshot import WorkTree, abs_path

APPLYABLE = frozenset({UNIQUE_SUFFIX, GIT_RENAME})
AMBIGUOUS = "ambiguous"
SUGGESTED = "suggested"
EXTERNAL = "external"
# Why a link is external: it exists on disk, it is a gitignored file that has
# not been generated here, or it leaves a repository whose parent is unknown.
ON_DISK = "on-disk"
IGNORED = "ignored"
OUTSIDE = "outside-root"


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


# A raw path with any of these characters in a script is a template or a code
# fragment (f"{name}.md", "[x](...)" in a regex, "$HOME/...", "*.md"), not a
# link someone wrote to a file. ``is_script_noise`` also drops raws with a
# backslash and raws with neither "/" nor ".". Documents keep reporting all of
# them: there such a link is a real typo.
SCRIPT_NOISE_CHARS = frozenset("{}[]$*")


def find_broken_links(
    tree: WorkTree, config: Config, *, scripts: bool = False, under: Sequence[str] = ("",)
) -> list[Finding]:
    """Links that do not name an existing file as written.

    ``under`` limits which files are read for links. Targets are always looked
    up in the whole tree.
    """
    links = scan_links(tree, _under(document_paths(tree, config), under))
    if scripts:
        links.extend(
            link
            for link in scan_links(tree, _under(script_paths(tree, config), under))
            if not is_script_noise(link.raw)
        )
    broken = [
        link
        for link in links
        if not _is_intended_resolution(link)
        and not config.ignores_target(_split_target(link.raw)[0])
    ]
    external = _external_reasons(tree, broken)
    renames = RenameIndex(tree.root, tree.files)
    findings = [
        _finding(link, status=EXTERNAL, confidence=external[link], suggested=())
        if link in external
        else _suggest(link, tree.files, renames)
        for link in broken
    ]
    findings.sort(key=lambda item: (item.source, item.line, item.raw))
    return findings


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


def _external_reasons(tree: WorkTree, links: Sequence[Link]) -> dict[Link, str]:
    """The links that cannot be called broken, with the reason for each.

    They get no candidates and are never rewritten.
    """
    reasons: dict[Link, str] = {}
    missing: dict[Link, list[str]] = {}
    for link in links:
        if _exists_on_disk(tree.root, link.raw, link.source):
            reasons[link] = ON_DISK
        elif _leaves_root(link) and not tree.has_superproject:
            reasons[link] = OUTSIDE
        else:
            missing[link] = _written_paths(link)
    # A generated file is absent from a fresh clone and from CI. Asking git
    # about the rules gives the same answer there as where the file exists.
    ignored = tree.ignored(path for paths in missing.values() for path in paths)
    for link, paths in missing.items():
        if any(path in ignored for path in paths):
            reasons[link] = IGNORED
    return reasons


def _leaves_root(link: Link) -> bool:
    path_part, _anchor = _split_target(link.raw)
    return bool(path_part) and _join(_parent(link.source), path_part) is None


def _written_paths(link: Link) -> list[str]:
    """Repository paths the link may name: source-relative, then root-relative."""
    path_part, _anchor = _split_target(link.raw)
    variants = [path_part]
    if path_part and not PurePosixPath(path_part).suffix:
        variants.append(f"{path_part.rstrip('/')}.md")
    joined = (_join(base, variant) for base in (_parent(link.source), "") for variant in variants)
    return [path for path in joined if path]


def _exists_on_disk(root: Path, raw: str, source: str) -> bool:
    """Whether the written path names a file or directory on disk.

    Mirrors the exact steps of the resolver (source-relative, then
    root-relative, each also with ``.md`` appended when there is no
    extension), but joins OS paths so ``..`` may leave the root.
    """
    path_part, _anchor = _split_target(raw)
    rel_parts = [part for part in path_part.split("/") if part]
    if not rel_parts:
        return False
    bases: list[Path] = []
    if not path_part.startswith("/"):
        source_dir = _parent(source)
        bases.append(abs_path(root, source_dir) if source_dir else root)
    bases.append(root)
    variants = [rel_parts]
    if not PurePosixPath(path_part).suffix:
        variants.append([*rel_parts[:-1], f"{rel_parts[-1]}.md"])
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

    def __init__(self, root: Path, current_files: Container[str]) -> None:
        self._root = root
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
            pairs.extend(self._git_pairs(_STAGED_RENAMES))
            pairs.extend(self._git_pairs(_COMMITTED_RENAMES))
        for index, (src, dest) in enumerate(pairs):
            self._by_src.setdefault(src, []).append(index)
            for name in {PurePosixPath(src).name, PurePosixPath(dest).name}:
                self._by_name.setdefault(name, []).append(index)
        self._pairs = pairs
        return pairs

    def _git_pairs(self, args: tuple[str, ...]) -> list[tuple[str, str]]:
        # core.quotepath=false keeps non-ASCII paths (Japanese file names)
        # verbatim instead of octal-escaped and quoted.
        result = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=self._root,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            return []
        pairs: list[tuple[str, str]] = []
        for line in result.stdout.decode("utf-8", errors="replace").splitlines():
            parsed = _parse_rename_line(line)
            if parsed is not None:
                pairs.append(parsed)
        return pairs


class BaselineError(ValueError):
    """The baseline file is unreadable or not a ``check --json`` output."""


BASELINE_KEYS = ("source", "raw", "status")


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


def load_baseline(path: Path) -> list[tuple[str, str, str]]:
    """Read a ``check --json`` output and return its comparison keys.

    The key is ``(source, raw, status)``; line numbers shift with edits and
    candidates change with the resolver, so neither is compared.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise BaselineError(f"failed to read baseline {path}: {exc}") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BaselineError(f"invalid baseline {path}: {exc}") from exc
    findings = data.get("findings") if isinstance(data, dict) else None
    if not isinstance(findings, list):
        raise BaselineError(f"invalid baseline {path}: expected the output of `check --json`")
    keys: list[tuple[str, str, str]] = []
    for index, item in enumerate(findings):
        if not isinstance(item, dict) or not all(
            isinstance(item.get(key), str) for key in BASELINE_KEYS
        ):
            raise BaselineError(
                f"invalid baseline {path}: findings[{index}] needs string "
                + ", ".join(BASELINE_KEYS)
            )
        keys.append((item["source"], item["raw"], item["status"]))
    return keys


@dataclass(frozen=True)
class BaselineDiff:
    new: tuple[Finding, ...]
    resolved: int


def compare_baseline(
    tree: WorkTree, findings: Sequence[Finding], baseline: Iterable[tuple[str, str, str]]
) -> BaselineDiff:
    """Findings that are not in the baseline, compared by count per key.

    A baseline source that no longer exists is read as its current path when
    the renames (staged or committed) lead to exactly one current file, so a
    moved file's findings are not new. Otherwise it stays as written and its
    findings count as resolved.
    """
    keys = list(baseline)
    current = tree.files
    renames = RenameIndex(tree.root, current)
    moved: dict[str, str] = {}
    remaining: Counter[tuple[str, str, str]] = Counter()
    for source, raw, status in keys:
        if source not in current:
            if source not in moved:
                hit = renames.lookup(basename=PurePosixPath(source).name, old_path=source)
                moved[source] = hit.exact[0] if len(hit.exact) == 1 else source
            source = moved[source]
        remaining[(source, raw, status)] += 1
    new: list[Finding] = []
    for finding in findings:
        key = (finding.source, finding.raw, finding.status)
        if remaining[key] > 0:
            remaining[key] -= 1
        else:
            new.append(finding)
    return BaselineDiff(new=tuple(new), resolved=sum(remaining.values()))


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
        new_path = _posix_relpath(target, _parent(source))
    else:
        new_path = target
    if anchor:
        return f"{new_path}#{anchor}"
    return new_path


def _is_intended_resolution(link: Link) -> bool:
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
    path_part, _anchor = _split_target(link.raw)
    basename = PurePosixPath(path_part).name if path_part else ""
    ambiguous = narrow_candidates(link.raw, fallback_candidates(link.raw, files))
    old_path = _join(_parent(link.source), path_part) if path_part else None
    if old_path:
        renamed = renames.lookup(basename=basename, old_path=old_path)
    elif not ambiguous:
        renamed = renames.lookup(basename=basename, old_path=None)
    else:
        renamed = RenameDestinations()
    for destinations, confidence in (
        (renamed.exact, GIT_RENAME),
        (tuple(narrow_candidates(link.raw, renamed.basename)), GIT_RENAME_BASENAME),
    ):
        if len(destinations) == 1:
            return _finding(
                link,
                status=SUGGESTED,
                confidence=confidence,
                suggested=destinations,
            )
        if len(destinations) > 1:
            return _finding(
                link,
                status=AMBIGUOUS,
                confidence=AMBIGUOUS,
                suggested=destinations,
            )
    if len(ambiguous) == 1:
        # Only basename hits can be narrowed down to one (suffix hits always
        # contain the link's directory names), and a basename guess is never
        # applied automatically.
        return _finding(
            link,
            status=SUGGESTED,
            confidence=UNIQUE_BASENAME,
            suggested=tuple(ambiguous),
        )
    if len(ambiguous) > 1:
        return _finding(
            link,
            status=AMBIGUOUS,
            confidence=AMBIGUOUS,
            suggested=tuple(ambiguous),
        )
    return _finding(
        link,
        status=UNRESOLVED,
        confidence=UNRESOLVED,
        suggested=(),
    )


def _finding(
    link: Link,
    *,
    status: str,
    confidence: str,
    suggested: tuple[str, ...],
) -> Finding:
    replacement = None
    if len(suggested) == 1:
        replacement = rewrite_raw(link.raw, suggested[0], link.source)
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


def _posix_relpath(target: str, start_dir: str) -> str:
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
