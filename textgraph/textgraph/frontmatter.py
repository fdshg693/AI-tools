"""Paths written as values in the YAML front matter of a document.

Only the subset of YAML that lists of paths are written in is read, so that
textgraph needs no YAML package: a top-level key with one value, a block list
(``- a.md``) or a flow list (``[a.md, b.md]``). Anything else is skipped.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator

_BLOCK = re.compile(r"\ufeff?---[ \t]*\r?\n(?P<body>.*?)^(?:---|\.\.\.)[ \t]*\r?$", re.M | re.S)
_KEY = re.compile(r"^(?P<quote>[\"']?)(?P<key>[^\s\"'#-][^\"'\n]*?)(?P=quote)[ \t]*:(?=\s)", re.M)
_ITEM = re.compile(r"(?P<indent>[ \t]*)-[ \t]+")
_QUOTED = re.compile(r"\"(?P<double>(?:[^\"\\\n]|\\.)*)\"|'(?P<single>(?:[^'\n]|'')*)'")
_PLAIN = re.compile(r"(?:(?![ \t]#)[^\r\n])+")
_PLAIN_IN_FLOW = re.compile(r"(?:(?![ \t]#)[^\r\n,\[\]{}])+")
_REST_OF_LINE = re.compile(r"[ \t]*(?:(?<=[ \t])#[^\n]*)?\r?(?:\n|\Z)")
_FLOW_GAP = re.compile(r"(?:[\s,]|(?<=\s)#[^\n]*)*")
_FLOW_ITEM_END = re.compile(r"(?:\s|(?<=\s)#[^\n]*)*(?=[,\]])")
# What cannot start a plain value: another structure, an alias, a tag, a block
# scalar, or a reserved character.
_NOT_PLAIN = frozenset("[]{}&*!|>%@`,#\"'")
# Any of these may end a plain value, or need an escape in a quoted one.
_NEEDS_CARE = frozenset(",[]{}\"'\\:#")


def frontmatter_values(text: str, keys: Collection[str]) -> list[tuple[int, str]]:
    """(offset in ``text``, value) of the strings under the top-level ``keys``."""
    block = _BLOCK.match(text) if keys else None
    if block is None:
        return []
    start, end = block.span("body")
    found: list[tuple[int, str]] = []
    heads = list(_KEY.finditer(text, start, end))
    for index, head in enumerate(heads):
        if head["key"] in keys:
            stop = heads[index + 1].start() if index + 1 < len(heads) else end
            found += _values(text, head.end(), stop)
    return found


def replace_frontmatter_value(line: str, raw: str, new: str) -> str | None:
    """Replace the first value of ``line`` that is ``raw`` as a whole."""
    pattern = re.compile(
        rf"((?:^|[\[,]|-[ \t]|:[ \t])[ \t]*[\"']?){re.escape(raw)}(?=[\"']?[ \t]*(?:$|[,\]]|[ \t]#))"
    )
    replaced, count = pattern.subn(lambda match: match[1] + new, line, count=1)
    return replaced if count else None


def is_safe_replacement(raw: str, new: str) -> bool:
    """Whether ``new`` can stand where ``raw`` is, without other quotes."""
    return not _NEEDS_CARE & (set(new) - set(raw))


def _values(text: str, pos: int, end: int) -> Iterator[tuple[int, str]]:
    """The values between a key's colon and the next key."""
    rest = _REST_OF_LINE.match(text, pos, end)
    if rest is None:
        pos = _skip_blanks(text, pos, end)
        if text[pos] == "[":
            yield from _flow_values(text, pos + 1, end)
        else:
            yield from _line_value(text, pos, end)
        return
    pos = rest.end()
    indent: str | None = None
    while pos < end:
        item = _ITEM.match(text, pos, end)
        if item is not None and indent in (None, item["indent"]):
            indent = item["indent"]
            yield from _line_value(text, item.end(), end)
        elif indent is None and _REST_OF_LINE.match(text, pos, end) is None:
            # A long flow list may start on the line below its key.
            first = _skip_blanks(text, pos, end)
            if text[first] == "[":
                yield from _flow_values(text, first + 1, end)
            return
        newline = text.find("\n", pos, end)
        pos = end if newline == -1 else newline + 1


def _line_value(text: str, pos: int, end: int) -> Iterator[tuple[int, str]]:
    """The value that takes up the rest of the line."""
    quoted = _QUOTED.match(text, pos, end)
    if quoted is not None:
        if _REST_OF_LINE.match(text, quoted.end(), end) is not None:
            yield pos, _unquoted(quoted)
        return
    plain = _PLAIN.match(text, pos, end)
    if plain is not None:
        yield from _plain_value(plain)


def _flow_values(text: str, pos: int, end: int) -> Iterator[tuple[int, str]]:
    """The values up to the ``]`` of a flow list, which may be lines below."""
    while True:
        gap = _FLOW_GAP.match(text, pos, end)
        pos = gap.end() if gap is not None else pos
        if pos >= end or text[pos] == "]":
            return
        if text[pos] in "[{":
            pos = _after_nested(text, pos, end)
            continue
        quoted = _QUOTED.match(text, pos, end)
        item = quoted or _PLAIN_IN_FLOW.match(text, pos, end)
        if item is None:
            return
        # Without a comma or "]" next, it is the key of a pair or a folded line.
        if _FLOW_ITEM_END.match(text, item.end(), end) is not None:
            if quoted is not None:
                yield pos, _unquoted(quoted)
            else:
                yield from _plain_value(item)
            pos = item.end()
        else:
            while pos < end and text[pos] not in ",]":
                pos += 1


def _after_nested(text: str, pos: int, end: int) -> int:
    depth = 0
    while pos < end:
        quoted = _QUOTED.match(text, pos, end)
        if quoted is not None:
            pos = quoted.end()
            continue
        depth += (text[pos] in "[{") - (text[pos] in "]}")
        pos += 1
        if depth == 0:
            break
    return pos


def _plain_value(match: re.Match[str]) -> Iterator[tuple[int, str]]:
    value = match.group().rstrip()
    # "- name: x" is a mapping and "- - x" a list, not a path.
    if (
        value
        and value[0] not in _NOT_PLAIN
        and ": " not in value
        and not value.endswith(":")
        and not value.startswith("- ")
    ):
        yield match.start(), value


def _unquoted(match: re.Match[str]) -> str:
    if match["single"] is not None:
        return match["single"].replace("''", "'")
    return re.sub(r"\\(.)", r"\1", match["double"])


def _skip_blanks(text: str, pos: int, end: int) -> int:
    while pos < end and text[pos] in " \t":
        pos += 1
    return pos
