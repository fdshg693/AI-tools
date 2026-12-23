"""Build ``index.md`` from the release metadata and the unpacked tree."""

from __future__ import annotations

import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from pyinspect_core.config import (
    LARGE_FILE_BYTES,
    LARGE_FILE_LIMIT,
    RECOMMENDED_PATH_LIMIT,
    TREE_ENTRY_LIMIT,
)
from pyinspect_core.layout import Root, collapsible_test_dir, find_roots
from pyinspect_core.pypi import ProjectRelease


IMPORT_HEADING = "\n## Import\n"


class TreeEntry(NamedTuple):
    name: str
    size: int
    collapsed_files: int = 0  # > 0: a folded directory; ``size`` is its total


def extract_wheel(wheel_path: Path, dest: Path) -> None:
    """Open the wheel as a zip. Never run setup.py."""
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(wheel_path) as zf:
        zf.extractall(dest)


def _posix_rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def iter_tree_entries(tree_root: Path, cache_root: Path) -> list[TreeEntry]:
    if not tree_root.is_dir():
        return []
    entries: list[TreeEntry] = []
    for path in sorted(tree_root.rglob("*")):
        if not path.is_file():
            continue
        entries.append(TreeEntry(_posix_rel(path, cache_root), path.stat().st_size))
    return entries


def collapse_tests(
    entries: list[TreeEntry], roots: list[Root], *, prefix: str = ""
) -> list[TreeEntry]:
    """Fold each test directory into one entry, at the position of its first file.

    ``prefix`` is the part of every name that precedes the tree-relative path.
    """
    folded: dict[str, TreeEntry] = {}
    for entry in entries:
        parts = tuple(entry.name.removeprefix(prefix).split("/"))
        test_dir = collapsible_test_dir(parts, roots)
        if test_dir is None:
            folded[entry.name] = entry
            continue
        name = f"{prefix}{'/'.join(test_dir)}/"
        previous = folded.get(name, TreeEntry(name, 0))
        folded[name] = TreeEntry(name, previous.size + entry.size, previous.collapsed_files + 1)
    return list(folded.values())


def format_file_tree(entries: list[TreeEntry], *, limit: int = TREE_ENTRY_LIMIT) -> list[str]:
    if not entries:
        return ["- (none)"]
    lines = [
        f"- {entry.name} (collapsed: {entry.collapsed_files} files, {entry.size} bytes)"
        if entry.collapsed_files
        else f"- {entry.name} ({entry.size} bytes)"
        for entry in entries[:limit]
    ]
    if len(entries) > limit:
        lines.append(f"- (truncated: showing {limit} of {len(entries)} entries)")
    return lines


def format_large_files(entries: list[TreeEntry]) -> list[str]:
    """Largest Python sources first. Pass collapsed entries so tests stay out."""
    large = [
        entry
        for entry in entries
        if not entry.collapsed_files
        and entry.size >= LARGE_FILE_BYTES
        and entry.name.endswith((".py", ".pyi"))
    ]
    large.sort(key=lambda entry: (-entry.size, entry.name))
    return [f"- {entry.name} ({entry.size} bytes)" for entry in large[:LARGE_FILE_LIMIT]] or [
        "- (none)"
    ]


def recommended_paths(tree_root: Path, cache_root: Path) -> list[str]:
    """Deterministic entry points, max 8, no interpretation text."""
    if not tree_root.is_dir():
        return []

    found: list[Path] = []

    readmes = sorted(
        p for p in tree_root.iterdir() if p.is_file() and p.name.upper().startswith("README")
    )
    found.extend(readmes)

    inits = [root.entry for root in find_roots(tree_root)]

    metas = sorted(tree_root.glob("*.dist-info/METADATA"))
    if not metas:
        metas = [p for p in [tree_root / "PKG-INFO"] if p.is_file()]
    reserved = 1 if metas else 0
    remaining = RECOMMENDED_PATH_LIMIT - len(found) - reserved
    if remaining > 0:
        found.extend(inits[:remaining])
    found.extend(metas)

    unique: list[str] = []
    seen: set[str] = set()
    for path in found:
        rel = _posix_rel(path, cache_root)
        if rel in seen:
            continue
        seen.add(rel)
        unique.append(rel)
        if len(unique) >= RECOMMENDED_PATH_LIMIT:
            break
    return unique


def render_index(
    release: ProjectRelease,
    *,
    state: str,
    reason: str,
    typed: str,
    tree_lines: Iterable[str],
    large_lines: Iterable[str],
    recommended: Iterable[str],
    surface_lines: Iterable[str],
    import_lines: Iterable[str] | None = None,
) -> str:
    requires_dist = release.requires_dist or []
    if requires_dist:
        dist_block = "\n".join(f"  - {item}" for item in requires_dist)
        dist_field = "\n" + dist_block
    else:
        dist_field = " (none)"

    yanked_line = f"- Yanked: {str(release.yanked).lower()}"
    if release.yanked and release.yanked_reason:
        yanked_line += f" ({release.yanked_reason})"

    rec = list(recommended)
    rec_lines = [f"- {path}" for path in rec] if rec else ["- (none)"]

    lines = [
        f"# {release.name} {release.version}",
        "",
        "## Metadata",
        "",
        f"- Name: {release.name}",
        f"- Version: {release.version}",
        f"- Summary: {release.summary or '(none)'}",
        f"- Requires-Python: {release.requires_python or '(none)'}",
        f"- Requires-Dist:{dist_field}",
        f"- Home-page: {release.home_page or '(none)'}",
        yanked_line,
        f"- Typed: {typed}",
        "",
        "## Status",
        "",
        f"- State: {state}",
        f"- Reason: {reason}",
        f"- PyPI checked: {release.checked_at or '(unknown)'}",
        "",
        "## File tree",
        "",
        *tree_lines,
        "",
        "## Large files",
        "",
        *large_lines,
        "",
        "## Recommended paths",
        "",
        *rec_lines,
        "",
        "## Public surface",
        "",
        *surface_lines,
        "",
    ]
    if import_lines is not None:
        lines.extend(["## Import", "", *import_lines, ""])
    return "\n".join(lines)


def upsert_import_section(markdown: str, import_lines: Iterable[str]) -> str:
    body = "\n".join(import_lines)
    block = f"## Import\n\n{body}\n"
    # Match the whole heading line: `### Importer` can appear in the public surface.
    # The old Import section is last, so drop everything after the heading.
    prefix, _sep, _old = markdown.partition(IMPORT_HEADING)
    return prefix.rstrip() + "\n\n" + block
