from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .config import Config
from .extract import extract_links
from .resolve import EXACT, ResolvedLink, resolve_link, written_from
from .snapshot import Snapshot

TEXT_EXTENSIONS = {".md", ".mdc", ".txt", ".rst"}
SCRIPT_EXTENSIONS = {
    ".py",
    ".pyi",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".sh",
    ".bash",
    ".zsh",
    ".ps1",
    ".bat",
    ".cmd",
    ".rb",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".kts",
    ".php",
    ".lua",
    ".r",
    ".pl",
    ".pm",
}
SCRIPT_BASENAMES = frozenset({"justfile", "makefile"})


def find_repo_root(start: Path) -> Path | None:
    current = start.resolve()
    for path in [current, *current.parents]:
        if (path / ".git").exists():
            return path
    return None


def is_text_file(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in TEXT_EXTENSIONS


def is_script_file(path: str) -> bool:
    posix = PurePosixPath(path)
    suffix = posix.suffix.lower()
    if suffix in TEXT_EXTENSIONS:
        return False
    if suffix in SCRIPT_EXTENSIONS:
        return True
    return posix.name.lower() in SCRIPT_BASENAMES


@dataclass(frozen=True)
class Link:
    """One link as written in ``source``, with what it resolves to now."""

    source: str
    raw: str
    kind: str
    line: int
    resolved: str | None
    confidence: str


def document_paths(tree: Snapshot, config: Config) -> list[str]:
    return sorted(path for path in config.sources(tree.files) if is_text_file(path))


def script_paths(tree: Snapshot, config: Config) -> list[str]:
    return sorted(
        path for path in tree.files if is_script_file(path) and not config.excludes_script(path)
    )


def is_under(path: str, scopes: Iterable[str]) -> bool:
    """Whether ``path`` is one of ``scopes`` or inside one (``""`` is the root)."""
    return any(not scope or path == scope or path.startswith(f"{scope}/") for scope in scopes)


def scan_links(tree: Snapshot, config: Config, sources: Iterable[str]) -> list[Link]:
    """Links in ``sources``, in file order.

    They resolve against every file in the tree, excluded or not: a link to an
    excluded document is still a correct link.
    """
    links: list[Link] = []
    sources = list(sources)
    tree.load(sources)
    for source in sources:
        text = tree.read_text(source)
        if text is None:
            continue
        keys = config.frontmatter_keys if is_text_file(source) else ()
        for found in extract_links(text, keys):
            if found.raw.startswith("#"):
                hit = ResolvedLink(resolved=source, confidence=EXACT, anchor=found.raw[1:])
            else:
                hit = resolve_link(found.raw, written_from(source, found.kind), tree.files)
            links.append(
                Link(
                    source=source,
                    raw=found.raw,
                    kind=found.kind,
                    line=found.line,
                    resolved=hit.resolved,
                    confidence=hit.confidence,
                )
            )
    return links
