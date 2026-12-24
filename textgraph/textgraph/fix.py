"""Rewriting broken links in place: the dry-run hunks and ``fix --apply``."""

from __future__ import annotations

from pathlib import Path

from .check import Finding
from .snapshot import abs_path


# What can follow a link target on its line.
_RAW_END = frozenset(" \t\r)>]|")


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
        changed = False
        for finding in by_source[source]:
            idx = finding.line - 1
            if idx < 0 or idx >= len(lines) or finding.replacement is None:
                failed.append(finding)
                continue
            patched = replace_raw_in_line(
                lines[idx], finding.raw, finding.replacement, finding.kind
            )
            if patched is None:
                failed.append(finding)
                continue
            lines[idx] = patched
            changed = True
        if changed:
            try:
                path.write_text("".join(lines), encoding="utf-8", newline="")
            except OSError as exc:
                raise OSError(f"failed to write {source}: {exc}") from exc
    return failed


def replace_raw_in_line(line: str, raw: str, new: str, kind: str) -> str | None:
    body, ending = _split_keepends(line)
    replaced = _replace_body(body, raw, new, kind)
    if replaced is None:
        return None
    return replaced + ending


def _replace_body(body: str, raw: str, new: str, kind: str) -> str | None:
    needles: list[tuple[str, str]] = []
    if kind in {"markdown", "image"}:
        needles.extend(
            (
                (f"]({raw}", f"]({new}"),
                (f"](<{raw}>", f"](<{new}>"),
            )
        )
    elif kind == "wiki":
        needles.append((f"[[{raw}", f"[[{new}"))
    elif kind == "at":
        needles.append((f"@{raw}", f"@{new}"))
    elif kind == "ref":
        needles.extend(
            (
                (f"]: {raw}", f"]: {new}"),
                (f"]:{raw}", f"]:{new}"),
                (f"]: <{raw}>", f"]: <{new}>"),
            )
        )
    needles.append((raw, new))
    for needle, repl in needles:
        index = body.find(needle)
        while index != -1:
            end = index + len(needle)
            # "a.md" must not match the start of "a.md#x" or "a.mdx".
            if needle.endswith(">") or end == len(body) or body[end] in _RAW_END:
                return body[:index] + repl + body[end:]
            index = body.find(needle, index + 1)
    return None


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
