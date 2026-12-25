"""Rewriting broken links in place: the dry-run hunks and ``fix --apply``."""

from __future__ import annotations

from pathlib import Path

from .check import Finding
from .extract import replace_link_dest
from .snapshot import abs_path


def preview_hunks(root: Path, findings: list[Finding]) -> list[str]:
    hunks: list[str] = []
    for finding in findings:
        line = _read_line(root, finding.source, finding.line)
        if line is None or finding.replacement is None:
            continue
        patched = replace_raw_in_line(line, finding.raw, finding.replacement, finding.kind)
        if patched is None:
            continue
        hunks.append(
            "\n".join(
                (
                    f"--- {finding.source}:{finding.line}",
                    f"- {_display_line(line)}",
                    f"+ {_display_line(patched)}",
                )
            )
        )
    return hunks


def apply_findings(root: Path, findings: list[Finding]) -> list[Finding]:
    failed: list[Finding] = []
    by_source: dict[str, list[Finding]] = {}
    for finding in findings:
        by_source.setdefault(finding.source, []).append(finding)
    for source in sorted(by_source):
        path = abs_path(root, source)
        try:
            text = _read_raw_text(path)
        except OSError as exc:
            raise OSError(f"failed to read {source}: {exc}") from exc
        lines = _split_lines_keepends(text)
        unapplied = _patch_lines(lines, by_source[source])
        failed.extend(unapplied)
        if len(unapplied) < len(by_source[source]):
            try:
                path.write_text("".join(lines), encoding="utf-8", newline="")
            except OSError as exc:
                raise OSError(f"failed to write {source}: {exc}") from exc
    return failed


def _patch_lines(lines: list[str], findings: list[Finding]) -> list[Finding]:
    """Rewrite ``lines`` in place and return the findings that could not be applied."""
    failed: list[Finding] = []
    for finding in findings:
        idx = finding.line - 1
        if idx < 0 or idx >= len(lines) or finding.replacement is None:
            failed.append(finding)
            continue
        patched = replace_raw_in_line(lines[idx], finding.raw, finding.replacement, finding.kind)
        if patched is None:
            failed.append(finding)
            continue
        lines[idx] = patched
    return failed


def replace_raw_in_line(line: str, raw: str, new: str, kind: str) -> str | None:
    body, ending = _split_keepends(line)
    replaced = replace_link_dest(body, raw, new, kind)
    if replaced is None:
        return None
    return replaced + ending


def _split_keepends(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n") or line.endswith("\r"):
        return line[:-1], line[-1]
    return line, ""


def _display_line(line: str) -> str:
    body, _ending = _split_keepends(line)
    return body


def _read_line(root: Path, source: str, line: int) -> str | None:
    path = abs_path(root, source)
    try:
        text = _read_raw_text(path)
    except OSError:
        return None
    lines = _split_lines_keepends(text)
    if line < 1 or line > len(lines):
        return None
    return lines[line - 1]


def _read_raw_text(path: Path) -> str:
    # newline="" keeps CRLF / mixed endings intact (Path.read_text has no
    # newline argument before Python 3.13).
    with path.open(encoding="utf-8", newline="") as handle:
        return handle.read()


def _split_lines_keepends(text: str) -> list[str]:
    # Split on "\n" only, matching extract._line_at. str.splitlines would also
    # break on a lone "\r", "\v", U+2028 etc. and shift line numbers.
    lines = text.split("\n")
    out = [line + "\n" for line in lines[:-1]]
    if lines[-1]:
        out.append(lines[-1])
    return out
