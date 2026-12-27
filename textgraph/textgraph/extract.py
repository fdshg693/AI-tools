from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass

from .anchors import lines_outside_fences
from .frontmatter import frontmatter_values, replace_frontmatter_value
from .resolve import FRONTMATTER

_INLINE = re.compile(
    r"(?P<img>!)?\[(?:[^\]]*)\]\(\s*(?P<dest><[^>]+>|[^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)"
)
_REF = re.compile(
    r"^[ \t]{0,3}\[[^\]]+\]:[ \t]+(?P<dest><[^>]+>|\S+)",
    re.MULTILINE,
)
_WIKI = re.compile(r"\[\[(?P<dest>[^\]|]+)(?:\|[^\]]*)?\]\]")
_AT = re.compile(r"@(?P<dest>\.\./|\./)(?P<rest>[^\s]+)")
# The write-side view of the syntax _INLINE / _REF / _WIKI / _AT read: the
# (prefix, suffix) pairs around a destination, in the order to try them.
_LINK_AFFIXES: dict[str, tuple[tuple[str, str], ...]] = {
    "markdown": (("](", ""), ("](<", ">")),
    "image": (("](", ""), ("](<", ">")),
    "wiki": (("[[", ""),),
    "at": (("@", ""),),
    "ref": (("]: ", ""), ("]:", ""), ("]: <", ">")),
}
# What can follow a link target on its line.
_RAW_END = frozenset(" \t\r)>]|")
# "http(s)://" and the ASCII characters a URL may have: text in another script
# right after a URL is not part of it.
_URL = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
_BRACKETS = {")": "(", "]": "["}
# Punctuation and emphasis after a URL, which could also be its last characters.
_AFTER_URL = ".,;:!?'\"*_~"
# A blank line (whitespace only) ends the paragraph; code spans never cross it.
_BLANK_LINE = re.compile(r"\n[ \t\r\f\v]*\n")

_REMOTE_PREFIXES = (
    "http://",
    "https://",
    "mailto:",
    "data:",
    "javascript:",
    "ftp://",
)


@dataclass(frozen=True)
class ExtractedLink:
    raw: str
    kind: str
    line: int


@dataclass(frozen=True)
class ExtractedUrl:
    """A URL as it is requested: without its ``#fragment``."""

    url: str
    line: int


def extract_links(text: str, frontmatter_keys: Collection[str] = ()) -> list[ExtractedLink]:
    """Every local link, and the paths under ``frontmatter_keys`` in the front matter."""
    masked = _mask_code(text)
    occupied: list[tuple[int, int]] = []
    found: list[tuple[int, ExtractedLink]] = []

    for match, kind, dest in _bracket_links(masked):
        occupied.append(match.span())
        found.append(
            (match.start(), ExtractedLink(raw=dest, kind=kind, line=_line_at(text, match.start())))
        )

    for match in _AT.finditer(masked):
        if _overlaps(match.span(), occupied):
            continue
        dest = match.group("dest") + match.group("rest")
        if _clean_dest(dest) is None:
            continue
        found.append(
            (match.start(), ExtractedLink(raw=dest, kind="at", line=_line_at(text, match.start())))
        )

    for start, value in frontmatter_values(text, frontmatter_keys):
        # "[[page]]", "[text](path)" and "@./path" are links already.
        if any(pattern.search(value) for pattern in (_INLINE, _WIKI, _AT)):
            continue
        dest = _clean_dest(value)
        if dest is not None:
            link = ExtractedLink(raw=dest, kind=FRONTMATTER, line=_line_at(text, start))
            found.append((start, link))

    found.sort(key=lambda item: item[0])
    return [link for _, link in found]


def extract_urls(text: str) -> list[ExtractedUrl]:
    """Every http(s) URL outside code and the front matter, linked or bare."""
    if "://" not in text:
        return []
    masked = _mask_code_spans("\n".join(lines_outside_fences(text)))
    found: list[ExtractedUrl] = []
    pos = 0
    while match := _URL.search(masked, pos):
        url = _trim_url(match.group())
        # Go on right after the URL: in "[![x](https://a)](https://b)" the
        # characters between the two could belong to a URL as well.
        pos = match.start() + len(url)
        found.append(ExtractedUrl(url.split("#", 1)[0], _line_at(masked, match.start())))
    return found


def _trim_url(text: str) -> str:
    """Cut ``text`` at the first bracket without a partner, then drop punctuation."""
    opened: list[int] = []
    end = len(text)
    for index, char in enumerate(text):
        if char in "([":
            opened.append(index)
        elif char in _BRACKETS:
            if not opened or text[opened[-1]] != _BRACKETS[char]:
                end = index
                break
            opened.pop()
    if opened:
        end = opened[0]
    # Never shorter than "https://", so the search always moves on.
    scheme = text.index("://") + 3
    return text[:scheme] + text[scheme:end].rstrip(_AFTER_URL)


def _bracket_links(masked: str) -> Iterator[tuple[re.Match[str], str, str]]:
    """Yield (match, kind, dest) for local `[...]` links: inline, image, ref, wiki."""
    for pattern, plain_kind in ((_INLINE, "markdown"), (_REF, "ref"), (_WIKI, "wiki")):
        for match in pattern.finditer(masked):
            dest = _clean_dest(match.group("dest"), same_file=pattern is not _WIKI)
            if dest is None:
                continue
            kind = "image" if match.groupdict().get("img") else plain_kind
            yield match, kind, dest


def replace_link_dest(body: str, raw: str, new: str, kind: str) -> str | None:
    """Replace the first ``raw`` written in ``kind``'s syntax, else the first bare ``raw``."""
    if kind == FRONTMATTER:
        return replace_frontmatter_value(body, raw, new)
    needles = [
        (prefix + raw + suffix, prefix + new + suffix)
        for prefix, suffix in _LINK_AFFIXES.get(kind, ())
    ]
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


def _line_at(text: str, offset: int) -> int:
    return text[:offset].count("\n") + 1


def _clean_dest(dest: str, *, same_file: bool = False) -> str | None:
    """The link target, or ``None`` for one that is not a local file.

    ``same_file`` keeps ``#heading``, which leads to the document itself.
    """
    dest = dest.strip()
    if dest.startswith("<") and dest.endswith(">") and len(dest) >= 2:
        dest = dest[1:-1].strip()
    path, anchor = _split_anchor(dest)
    if not path:
        return dest if same_file and anchor else None
    lowered = path.lower()
    if lowered.startswith(_REMOTE_PREFIXES):
        return None
    return dest


def _split_anchor(raw: str) -> tuple[str, str | None]:
    if raw.startswith("#"):
        return "", raw[1:] or None
    if "#" in raw:
        path, anchor = raw.split("#", 1)
        return path, anchor
    return raw, None


def _overlaps(span: tuple[int, int], occupied: list[tuple[int, int]]) -> bool:
    start, end = span
    return any(start < other_end and end > other_start for other_start, other_end in occupied)


def _fence_at(text: str, index: int) -> bool:
    pos = index
    spaces = 0
    while pos < len(text) and text[pos] == " " and spaces < 3:
        pos += 1
        spaces += 1
    return text.startswith("```", pos)


def _mask_until_newline(chars: list[str], text: str, index: int) -> int:
    pos = index
    while pos < len(text) and text[pos] != "\n":
        chars[pos] = " "
        pos += 1
    if pos < len(text) and text[pos] == "\n":
        return pos + 1
    return pos


def _mask_fenced_block(chars: list[str], text: str, start: int) -> int:
    pos = _mask_until_newline(chars, text, start)
    while pos < len(text):
        closing = _fence_at(text, pos)
        pos = _mask_until_newline(chars, text, pos)
        if closing:
            break
    return pos


def _mask_code_span(chars: list[str], text: str, start: int) -> int:
    # CommonMark code span: a run of n backticks closes only at a run of
    # exactly n. Without a closer the whole opening run is literal text.
    width = _backtick_run(text, start)
    close = _find_closing_run(text, start + width, width)
    if close == -1:
        return start + width
    end = close + width
    for pos in range(start, end):
        if chars[pos] != "\n":
            chars[pos] = " "
    return end


def _mask_code(text: str) -> str:
    chars = list(text)
    i = 0
    line_start = True
    while i < len(text):
        if line_start and _fence_at(text, i):
            i = _mask_fenced_block(chars, text, i)
            line_start = True
        elif text[i] == "`":
            i = _mask_code_span(chars, text, i)
            line_start = False
        else:
            line_start = text[i] == "\n"
            i += 1
    return "".join(chars)


def _mask_code_spans(text: str) -> str:
    """Blank the code spans of a text that has no fenced code left."""
    chars = list(text)
    pos = text.find("`")
    while pos != -1:
        pos = text.find("`", _mask_code_span(chars, text, pos))
    return "".join(chars)


def _backtick_run(text: str, start: int) -> int:
    end = start
    while end < len(text) and text[end] == "`":
        end += 1
    return end - start


def _find_closing_run(text: str, start: int, width: int) -> int:
    # Search only up to the end of the paragraph, so one stray backtick cannot
    # pair with a far-away one and hide every link in between.
    blank = _BLANK_LINE.search(text, start)
    end = blank.start() if blank else len(text)
    i = text.find("`", start, end)
    while i != -1:
        run = _backtick_run(text, i)
        if run == width:
            return i
        i = text.find("`", i + run, end)
    return -1
