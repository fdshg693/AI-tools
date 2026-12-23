from __future__ import annotations

import json

from vscode_profiles.errors import CliError


def loads(text: str) -> object:
    if text.startswith("\ufeff"):
        text = text[1:]
    try:
        return json.loads(_strip_jsonc(text))
    except json.JSONDecodeError as exc:
        raise CliError(f"invalid JSON: {exc}") from exc


def _strip_jsonc(text: str) -> str:
    return _strip_trailing_commas(_strip_comments(text))


def _string_end(text: str, start: int) -> int:
    i = start + 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == '"':
            return i + 1
        else:
            i += 1
    return len(text)


def _comment_end(text: str, start: int) -> int | None:
    if text.startswith("//", start):
        i = start + 2
        while i < len(text) and text[i] not in "\r\n":
            i += 1
        return i
    if text.startswith("/*", start):
        close = text.find("*/", start + 2)
        if close == -1:
            raise CliError("unterminated block comment")
        return close + 2
    return None


def _strip_comments(text: str) -> str:
    out: list[str] = []
    i = 0
    length = len(text)
    while i < length:
        char = text[i]
        if char == '"':
            end = _string_end(text, i)
            out.append(text[i:end])
            i = end
            continue
        end = _comment_end(text, i)
        if end is not None:
            i = end
            continue
        out.append(char)
        i += 1
    return "".join(out)


def _strip_trailing_commas(text: str) -> str:
    out: list[str] = []
    i = 0
    length = len(text)
    while i < length:
        char = text[i]
        if char == '"':
            end = _string_end(text, i)
            out.append(text[i:end])
            i = end
            continue
        if char == ",":
            j = i + 1
            while j < length and text[j] in " \t\r\n":
                j += 1
            if j < length and text[j] in "}]":
                i += 1
                continue
        out.append(char)
        i += 1
    return "".join(out)
