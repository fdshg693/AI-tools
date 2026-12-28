"""The anchors GitHub gives to the headings of a Markdown document."""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Sequence
from difflib import get_close_matches
from pathlib import PurePosixPath
from urllib.parse import unquote

MARKDOWN_EXTENSIONS = frozenset({".md", ".mdc"})
MAX_SUGGESTIONS = 3

# "#L10", "#L10-L20" and "#L10C5" name lines, "#:~:text=" names a text, and
# browsers go to the start of the page for "#top".
_NOT_A_HEADING = re.compile(r"L\d+(?:C\d+)?(?:-L?\d+(?:C\d+)?)?|:~:.*|top", re.DOTALL)
# Block quote and list markers in front of a block.
_CONTAINER = re.compile(r"[ \t]*(?:>[ \t]?|(?:[-*+]|\d{1,9}[.)])[ \t]+)")
_ATX = re.compile(r" {0,3}#{1,6}(?:[ \t]+(?P<text>.*))?")
_CLOSING_HASHES = re.compile(r"(?:^|[ \t]+)#+[ \t]*$")
_SETEXT = re.compile(r" {0,3}(?:=+|-+)[ \t]*")
_FENCE = re.compile(r"[ \t]*(?P<run>`{3,}|~{3,})(?P<info>.*)")
_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
_HTML_ID = re.compile(
    r"<[A-Za-z][^<>]*?\s(?:id|name)\s*=\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s\"'<>]+))"
)

_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_IMAGE = re.compile(r"!\[[^\]]*\](?:\([^()]*(?:\([^()]*\)[^()]*)*\)|\[[^\]]*\])")
_LINK = re.compile(r"\[([^\]]*)\](?:\([^()]*(?:\([^()]*\)[^()]*)*\)|\[[^\]]*\])")
_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")
_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
# "_" is kept in an anchor, so the ones that mark emphasis have to go first.
_UNDERSCORE_EMPHASIS = re.compile(r"(?<!\w)(_{1,3})(?=\S)(.+?)(?<=\S)\1(?!\w)")
# Private-use characters stand for text that must not be read as markup.
_HOLD = 0xE000


def is_markdown(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in MARKDOWN_EXTENSIONS


def names_heading(anchor: str) -> bool:
    """Whether ``anchor`` is meant to lead to a heading or an HTML ``id``."""
    return _NOT_A_HEADING.fullmatch(anchor) is None


def has_anchor(anchor: str, anchors: Collection[str]) -> bool:
    written = _comparable(unquote(anchor)).removeprefix("user-content-")
    return any(written == _comparable(known) for known in anchors)


def similar_anchors(anchor: str, anchors: Collection[str]) -> tuple[str, ...]:
    """The closest anchors, best first."""
    return tuple(get_close_matches(unquote(anchor).lower(), sorted(anchors), n=MAX_SUGGESTIONS))


def anchors_of(text: str) -> frozenset[str]:
    """Every anchor in the document: headings, and HTML ``id``/``name``."""
    lines = _visible_lines(text)
    anchors: set[str] = set()
    seen: dict[str, int] = {}
    for heading in _headings(lines):
        slug = slugify(heading)
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        anchors.add(f"{slug}-{count}" if count else slug)
    body = _CODE_SPAN.sub("", "\n".join(lines))
    for match in _HTML_ID.finditer(body):
        anchors.add(html.unescape(next(group for group in match.groups() if group)))
    anchors.discard("")
    return frozenset(anchors)


def slugify(heading: str) -> str:
    text = _rendered(heading).strip().lower()
    return "".join("-" if char == " " else char for char in text if char in " -" or _is_word(char))


def _is_word(char: str) -> bool:
    category = unicodedata.category(char)
    return category[0] in "LM" or category in ("Nd", "Nl", "Pc")


def _comparable(anchor: str) -> str:
    # An emoji leaves an invisible variation selector behind. Nobody can see
    # whether the link has it too.
    return unicodedata.normalize("NFC", anchor.replace("\ufe0f", ""))


def _rendered(source: str) -> str:
    """The heading as plain text, without its inline markup."""
    held: list[str] = []

    def hold(text: str) -> str:
        held.append(text)
        return chr(_HOLD + len(held) - 1)

    text = _CODE_SPAN.sub(lambda match: hold(match.group(2)), source)
    text = _ESCAPE.sub(lambda match: hold(match.group(1)), text)
    text = _IMAGE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = html.unescape(_TAG.sub("", text))
    text = _UNDERSCORE_EMPHASIS.sub(r"\2", text)
    for index, original in enumerate(held):
        text = text.replace(chr(_HOLD + index), original)
    return text


def lines_outside_fences(text: str) -> list[str]:
    """The lines with front matter and fenced code blanked out."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").removeprefix("\ufeff").split("\n")
    start = front_matter_length(lines)
    lines[:start] = [""] * start
    return ["" if fenced else line for line, fenced in zip(lines, in_fence(lines), strict=True)]


def front_matter_length(lines: Sequence[str]) -> int:
    """How many lines the front matter takes, with its ``---`` lines."""
    if lines[0].removeprefix("\ufeff").rstrip() == "---":
        for index, line in enumerate(lines[1:], start=1):
            if line.rstrip() in ("---", "..."):
                return index + 1
    return 0


def in_fence(lines: Iterable[str]) -> Iterator[bool]:
    """For each line, whether it belongs to a fenced code block, fences included."""
    fence = ""
    for line in lines:
        match = _FENCE.fullmatch(_inside_containers(line.removeprefix("\ufeff")))
        if fence:
            yield True
            # Closed by at least as many of the same character, alone on a line.
            if match and match["run"].startswith(fence) and not match["info"].strip():
                fence = ""
        elif match and not (match["run"][0] == "`" and "`" in match["info"]):
            fence = match["run"]
            yield True
        else:
            yield False


def _visible_lines(text: str) -> list[str]:
    """The lines with front matter, fenced code and comments blanked out."""
    visible = "\n".join(lines_outside_fences(text))
    return _COMMENT.sub(lambda match: "\n" * match.group().count("\n"), visible).split("\n")


def _inside_containers(line: str) -> str:
    while match := _CONTAINER.match(line):
        line = line[match.end() :]
    return line


def _headings(lines: list[str]) -> list[str]:
    found: list[str] = []
    # The lines of the open paragraph: an underline makes them one heading.
    paragraph: list[str] = []
    # Inside a list item or a block quote "---" is a rule, not an underline.
    in_container = False
    for line in lines:
        if not line.strip():
            paragraph, in_container = [], False
            continue
        if paragraph and _SETEXT.fullmatch(line):
            found.append(" ".join(paragraph))
            paragraph = []
            continue
        inner = _inside_containers(line)
        match = _ATX.fullmatch(inner)
        if match:
            found.append(_CLOSING_HASHES.sub("", match["text"] or "").strip())
            paragraph = []
            continue
        in_container = in_container or inner != line
        if in_container:
            paragraph = []
        elif paragraph or not line.startswith(("    ", "\t")):
            paragraph.append(line.strip())
    return found
