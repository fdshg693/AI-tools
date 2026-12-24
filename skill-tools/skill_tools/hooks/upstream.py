"""Carry a fix made to an installed hook file back to the sources it was built from.

A distributed hook file is a build output: ``generated/<agent>/<file>`` is
assembled from several modules (scenarios, adapters, common code) by
agent-tooling's builder. A change made at the install location is diffed
against the generated file (S), and each hunk is moved through the
sourcemap to the source lines it came from. The result is only trusted when
the rebuilt generated file equals the installed one; the caller checks that.

Nothing here touches the disk except ``apply_source_edits`` and
``run_command``; planning works on text.
"""

from __future__ import annotations

import difflib
import shlex
import shutil
import subprocess
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ..install.upstream import _Undo, _write_atomically, source_file_path
from ..models import InstallError
from .sourcemap import FileMap

CONTEXT_SEARCH = 5
"""How far (in lines) from the mapped position a hunk's old lines are searched for."""


@dataclass(frozen=True)
class SourceEdit:
    """Replace ``old`` at line index ``start`` (0-based) of ``source`` with ``new``."""

    source: PurePosixPath
    start: int
    old: tuple[str, ...]
    new: tuple[str, ...]

    @property
    def end(self) -> int:
        return self.start + len(self.old)

    def describe(self) -> str:
        if not self.old:
            return f"{self.source}: insert {len(self.new)} line(s) after line {self.start}"
        last = self.start + len(self.old)
        span = f"line {last}" if len(self.old) == 1 else f"lines {self.start + 1}-{last}"
        return f"{self.source}: {span}"


@dataclass(frozen=True)
class Hunk:
    """A change from S to L: generated lines ``i1``..``i2`` (0-based, end exclusive)."""

    i1: int
    i2: int
    j1: int
    j2: int

    def describe(self) -> str:
        if self.i1 == self.i2:
            return f"insertion after generated line {self.i1}"
        if self.i2 - self.i1 == 1:
            return f"generated line {self.i1 + 1}"
        return f"generated lines {self.i1 + 1}-{self.i2}"


@dataclass(frozen=True)
class Unmapped:
    hunk: Hunk
    reason: str


@dataclass
class MappedChange:
    edits: list[SourceEdit]
    unmapped: list[Unmapped]


def lines(text: str) -> list[str]:
    return text.splitlines(keepends=True)


def diff_hunks(old: Sequence[str], new: Sequence[str]) -> list[Hunk]:
    matcher = difflib.SequenceMatcher(None, list(old), list(new), autojunk=False)
    return [Hunk(i1, i2, j1, j2) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"]


def _split_at_segments(hunk: Hunk, file_map: FileMap) -> list[Hunk]:
    """Split a line-for-line replacement that crosses segment boundaries into one per segment.

    The differ merges neighbouring changed lines into one hunk even when they
    come from different source files. When as many lines come in as go out,
    each line pairs with the one it replaces, so the hunk can be cut where the
    segments change. Other hunks are returned as they are.
    """

    if hunk.i2 - hunk.i1 != hunk.j2 - hunk.j1 or hunk.i2 - hunk.i1 < 2:
        return [hunk]
    parts: list[Hunk] = []
    start = hunk.i1
    while start < hunk.i2:
        segment = file_map.segment_at(start + 1)
        end = hunk.i2 if segment is None else min(hunk.i2, segment.end)
        offset = start - hunk.i1
        parts.append(Hunk(start, end, hunk.j1 + offset, hunk.j1 + offset + (end - start)))
        start = end
    return parts


def _locate(
    source_lines: Sequence[str],
    guess: int,
    old: Sequence[str],
    before: str | None,
    after: str | None,
) -> int | None:
    """Where ``old`` (with the given neighbours) is in the source, near ``guess``.

    For an insertion ``old`` is empty and a neighbour line pins the place.
    """

    def fits(position: int) -> bool:
        if position < 0 or position + len(old) > len(source_lines):
            return False
        if list(source_lines[position : position + len(old)]) != list(old):
            return False
        if before is not None and (position == 0 or source_lines[position - 1] != before):
            return False
        if after is not None and (
            position + len(old) >= len(source_lines) or source_lines[position + len(old)] != after
        ):
            return False
        return True

    for distance in range(CONTEXT_SEARCH + 1):
        for position in dict.fromkeys((guess - distance, guess + distance)):
            if fits(position):
                return position
    return None


def map_change(
    generated: Sequence[str],
    installed: Sequence[str],
    file_map: FileMap | None,
    read_source: Callable[[PurePosixPath], list[str] | None],
) -> MappedChange:
    """Move every hunk of generated -> installed onto the source lines it came from.

    A hunk maps only when all the generated lines it replaces lie in one
    segment that copies source lines; an insertion goes after the mapped line
    before it (or before the mapped line after it). The replaced lines (or the
    neighbour, for an insertion) must still read the same in the source,
    allowing a few lines of drift.
    """

    result = MappedChange([], [])
    hunks = diff_hunks(generated, installed)
    if file_map is not None:
        hunks = [part for hunk in hunks for part in _split_at_segments(hunk, file_map)]
    for hunk in hunks:
        if file_map is None:
            result.unmapped.append(Unmapped(hunk, "no sourcemap for this file"))
            continue
        new = tuple(installed[hunk.j1 : hunk.j2])
        old = tuple(generated[hunk.i1 : hunk.i2])
        before: str | None = None
        after: str | None = None
        if hunk.i1 < hunk.i2:
            segment = file_map.segment_at(hunk.i1 + 1)
            if segment is None or not segment.mapped:
                kind = "outside the map" if segment is None else segment.kind
                result.unmapped.append(Unmapped(hunk, f"written by the builder ({kind})"))
                continue
            if segment.end < hunk.i2:
                result.unmapped.append(Unmapped(hunk, "spans more than one source region"))
                continue
            guess = segment.source_line(hunk.i1 + 1) - 1
        else:
            previous = file_map.segment_at(hunk.i1) if hunk.i1 >= 1 else None
            following = file_map.segment_at(hunk.i1 + 1)
            if previous is not None and previous.mapped:
                segment = previous
                guess = previous.source_line(hunk.i1)
                before = generated[hunk.i1 - 1]
            elif following is not None and following.mapped:
                segment = following
                guess = following.source_line(hunk.i1 + 1) - 1
                after = generated[hunk.i1]
            else:
                result.unmapped.append(Unmapped(hunk, "inserted between builder-written lines"))
                continue
        source_lines = read_source(segment.source)
        if source_lines is None:
            result.unmapped.append(Unmapped(hunk, f"source file is missing: {segment.source}"))
            continue
        position = _locate(source_lines, guess, old, before, after)
        if position is None:
            result.unmapped.append(
                Unmapped(hunk, f"{segment.source} no longer has these lines near line {guess + 1}")
            )
            continue
        result.edits.append(SourceEdit(segment.source, position, old, new))
    return result


def combine_edits(edits: Iterable[SourceEdit]) -> dict[PurePosixPath, list[SourceEdit]]:
    """Group edits per source file; the same edit twice (two agents' copies) counts once.

    Two different edits that touch the same source lines cannot both be
    applied: InstallError.
    """

    grouped: dict[PurePosixPath, list[SourceEdit]] = {}
    for edit in edits:
        items = grouped.setdefault(edit.source, [])
        if edit not in items:
            items.append(edit)
    for source, items in grouped.items():
        items.sort(key=lambda edit: (edit.start, edit.end))
        for first, second in zip(items, items[1:]):
            overlapping = second.start < first.end or (
                second.start == first.start and (not first.old or not second.old)
            )
            if overlapping:
                raise InstallError(
                    f"two installed copies change {source} near line {second.start + 1} "
                    "differently; make the copies agree, or pass --patch"
                )
    return grouped


def apply_edits(source_lines: Sequence[str], edits: Sequence[SourceEdit]) -> list[str]:
    """The source lines with ``edits`` (from ``combine_edits``, non-overlapping) applied."""

    result = list(source_lines)
    for edit in sorted(edits, key=lambda item: item.start, reverse=True):
        result[edit.start : edit.end] = list(edit.new)
    return result


def partial_text(generated: Sequence[str], installed: Sequence[str], hunks: Sequence[Hunk]) -> str:
    """The generated file with only ``hunks`` applied (for a --patch of unmapped hunks)."""

    result = list(generated)
    for hunk in sorted(hunks, key=lambda item: item.i1, reverse=True):
        result[hunk.i1 : hunk.i2] = list(installed[hunk.j1 : hunk.j2])
    return "".join(result)


def apply_source_edits(root: Path, contents: dict[PurePosixPath, bytes], undo: _Undo) -> list[Path]:
    """Write the new source files (saved to ``undo`` first); returns the paths written."""

    written: list[Path] = []
    for relative, content in contents.items():
        path = source_file_path(root, root, relative.as_posix())
        undo.save(path)
        _write_atomically(path, content)
        written.append(path)
    return written


@dataclass(frozen=True)
class CommandResult:
    ok: bool
    output: str


def command_available(command: str) -> str | None:
    """The program ``command`` starts with when it is not on PATH (else None)."""

    try:
        words = shlex.split(command)
    except ValueError:
        return command
    if not words:
        return command
    return None if shutil.which(words[0]) is not None else words[0]


def run_command(command: str, cwd: Path) -> CommandResult:
    """Run ``command`` through the shell in ``cwd``; the output is kept for an error message."""

    try:
        completed = subprocess.run(
            command,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        return CommandResult(False, str(exc))
    output = (completed.stdout or "") + (completed.stderr or "")
    return CommandResult(completed.returncode == 0, output)


def uncommitted(directory: Path) -> list[str] | None:
    """Uncommitted paths under ``directory`` per git; None when git cannot tell."""

    try:
        completed = subprocess.run(
            ["git", "-C", str(directory), "status", "--porcelain", "--", "."],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return [line[3:] for line in completed.stdout.splitlines() if line.strip()]
