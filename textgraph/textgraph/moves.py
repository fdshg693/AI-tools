"""Following a link through the moves of a change, instead of guessing.

The commit before the change says which file a link led to. The change says
where that file, and the file holding the link, are now.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from .check import AMBIGUOUS, MOVED, SUGGESTED, Finding, posix_relpath
from .frontmatter import is_safe_replacement
from .resolve import (
    EXACT,
    FRONTMATTER,
    IMPLIED_SUFFIX,
    UNRESOLVED,
    FileIndex,
    _join,
    _parent,
    _split_target,
    resolve_link,
    written_from,
)
from .scope import Scope

# Written into a Markdown link as it is, any of these would end the target.
_NEEDS_BRACKETS = frozenset(" ()<>")


@dataclass(frozen=True)
class _Target:
    path: str
    # Written from the root ("docs/a.md" in "sub/x.md"), not from the source.
    from_root: bool


def with_moves(scope: Scope, findings: Sequence[Finding]) -> list[Finding]:
    """Replace the guessed candidates by the known one where files were moved."""
    guessed = (SUGGESTED, AMBIGUOUS, UNRESOLVED)
    if scope.before is None or not any(finding.status in guessed for finding in findings):
        return list(findings)
    moved = scope.changes.moved
    if not moved:
        return list(findings)
    destinations = {old: new for new, old in moved.items()}
    return [
        _follow(scope, finding, destinations) if finding.status in guessed else finding
        for finding in findings
    ]


def _follow(scope: Scope, finding: Finding, destinations: Mapping[str, str]) -> Finding:
    assert scope.before is not None
    files = scope.before.files
    source = finding.source
    origin = source if source in files else scope.changes.moved.get(source)
    path_part, anchor = _split_target(finding.raw)
    if origin is None or not path_part:
        return finding
    old = _old_target(scope, path_part, written_from(origin, finding.kind))
    if old is None:
        return finding
    new = _new_path(scope, old.path, destinations)
    if new is None:
        return finding
    written = _write(path_part, new, written_from(source, finding.kind), old)
    if anchor:
        written += f"#{anchor}"
    if finding.raw.startswith("@"):
        written = f"@{written}"
    replacement = written if _is_safe(scope, finding, written, new, old) else None
    return replace(
        finding, status=SUGGESTED, confidence=MOVED, suggested=(new,), replacement=replacement
    )


def _old_target(scope: Scope, path_part: str, origin: str) -> _Target | None:
    """The file or directory the link led to before the change, as written.

    ``guide`` for ``guide.md`` and ``docs`` for ``docs/README.md`` stay so.
    """
    assert scope.before is not None
    files = scope.before.files
    from_source = None if path_part.startswith("/") else _join(_parent(origin), path_part)
    for path, from_root in ((from_source, False), (_join("", path_part), True)):
        if path and _hits(path, files):
            return _Target(path, from_root)
    if not scope.after.reads_disk or path_part.startswith("/"):
        return None
    # In a submodule, generated, or outside the repository: such a target did
    # not take part in the change, so it still is where it was.
    outside = "/".join(part for part in (_parent(origin), path_part) if part)
    path = os.path.normpath(outside).replace("\\", "/")
    if path != "." and os.path.exists(os.path.join(scope.after.root, path)):
        return _Target(path, False)
    return None


def _hits(path: str, files: FileIndex) -> bool:
    return path in files or path in files.dirs or f"{path}{IMPLIED_SUFFIX}" in files


def _new_path(scope: Scope, old: str, destinations: Mapping[str, str]) -> str | None:
    """Where ``old`` is now; ``None`` when it was deleted or split up."""
    assert scope.before is not None
    before, after = scope.before.files, scope.after.files
    if old in before:
        return old if old in after else destinations.get(old)
    page = f"{old}{IMPLIED_SUFFIX}"
    if page in before:
        new = page if page in after else destinations.get(page)
        return None if new is None else new.removesuffix(IMPLIED_SUFFIX)
    if old not in before.dirs or old in after.dirs:
        return old
    # A directory moved when everything that was moved out of it kept its
    # place below one new directory.
    homes: set[str] = set()
    for path, new in destinations.items():
        if path.startswith(f"{old}/"):
            inner = path[len(old) :]
            if not new.endswith(inner):
                return None
            homes.add(new[: -len(inner)])
    return homes.pop() if len(homes) == 1 else None


def _write(path_part: str, new: str, source: str, old: _Target) -> str:
    """``new`` in the style the link was written in."""
    if old.from_root:
        written = f"/{new}" if path_part.startswith("/") else new
        if path_part.startswith("./"):
            written = f"./{written}"
    else:
        written = posix_relpath(new, _parent(source))
        if not path_part.startswith(("./", "../")):
            written = written.removeprefix("./")
    return f"{written}/" if path_part.endswith("/") else written


def _is_safe(scope: Scope, finding: Finding, written: str, new: str, old: _Target) -> bool:
    if finding.kind == FRONTMATTER:
        # It is read from the root only, and ends where YAML says.
        return is_safe_replacement(finding.raw, written)
    if finding.kind != "wiki" and _NEEDS_BRACKETS & (set(written) - set(finding.raw)):
        return False
    if not old.from_root:
        return True
    # Read from the source first, the same words may name another file.
    hit = resolve_link(written, finding.source, scope.after.files)
    expected = resolve_link(f"/{new}", finding.source, scope.after.files)
    return hit.confidence == EXACT and hit.resolved == expected.resolved
