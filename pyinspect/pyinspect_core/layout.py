"""Find import roots, typing status, and test directories in an unpacked wheel."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

STUBS_SUFFIX = "-stubs"
TEST_DIR_NAMES = frozenset({"tests", "test"})
_METADATA_SUFFIXES = (".dist-info", ".data")


@dataclass(frozen=True)
class Root:
    """A package directory or a top-level single-file module."""

    parts: tuple[str, ...]  # relative to the tree; a module has no file suffix
    entry: Path
    is_package: bool

    @property
    def name(self) -> str:
        return ".".join(self.parts)

    @property
    def is_stubs(self) -> bool:
        return any(part.endswith(STUBS_SUFFIX) for part in self.parts)

    @property
    def is_private(self) -> bool:
        return any(part.startswith("_") for part in self.parts)

    @property
    def is_test(self) -> bool:
        return any(part in TEST_DIR_NAMES for part in self.parts)

    @property
    def is_importable(self) -> bool:
        return self.entry.suffix == ".py" and not self.is_stubs


def _entry_file(directory: Path, stem: str) -> Path | None:
    """Prefer the implementation over the stub when both ship."""
    for suffix in (".py", ".pyi"):
        path = directory / f"{stem}{suffix}"
        if path.is_file():
            return path
    return None


def _iter_packages(directory: Path, parts: tuple[str, ...]) -> Iterator[Root]:
    for child in sorted(p for p in directory.iterdir() if p.is_dir()):
        if not parts and child.name.endswith(_METADATA_SUFFIXES):
            continue
        child_parts = (*parts, child.name)
        entry = _entry_file(child, "__init__")
        if entry is not None:
            yield Root(child_parts, entry, is_package=True)
        else:
            # No __init__: possibly a namespace package, so look below it.
            yield from _iter_packages(child, child_parts)


def _iter_modules(tree_root: Path) -> Iterator[Root]:
    stems = {p.stem for p in tree_root.iterdir() if p.is_file() and p.suffix in (".py", ".pyi")}
    for stem in sorted(stems):
        entry = _entry_file(tree_root, stem)
        if entry is not None:
            yield Root((stem,), entry, is_package=False)


def find_roots(tree_root: Path) -> list[Root]:
    """Packages then modules, by name.

    Test and ``_``-prefixed roots are returned only when nothing else ships.
    """
    if not tree_root.is_dir():
        return []
    roots = [*_iter_packages(tree_root, ()), *_iter_modules(tree_root)]
    roots = [r for r in roots if not r.is_test] or roots
    return [r for r in roots if not r.is_private] or roots


def _typed_status(tree_root: Path, root: Root) -> str:
    # PEP 561: a namespace portion may carry the marker at or above the package.
    if root.is_package:
        directory = root.entry.parent
        while directory != tree_root:
            marker = directory / "py.typed"
            if marker.is_file():
                lines = marker.read_text(encoding="utf-8", errors="replace").splitlines()
                return "partial" if "partial" in (line.strip() for line in lines) else "yes"
            directory = directory.parent
    return "yes" if root.is_stubs else "no"


def typed_summary(tree_root: Path, roots: list[Root]) -> str:
    """One status, or one per root when they differ."""
    if not roots:
        return "(unknown)"
    statuses = [(root.name, _typed_status(tree_root, root)) for root in roots]
    if len({status for _name, status in statuses}) == 1:
        return statuses[0][1]
    return ", ".join(f"{name}: {status}" for name, status in statuses)


def collapsible_test_dir(parts: tuple[str, ...], roots: list[Root]) -> tuple[str, ...] | None:
    """Outermost test directory containing the file ``parts``, if it should be folded.

    A directory that is a selected package root, or leads to one, is kept.
    """
    for end in range(1, len(parts)):
        prefix = parts[:end]
        if prefix[-1] in TEST_DIR_NAMES and not any(
            root.is_package and root.parts[:end] == prefix for root in roots
        ):
            return prefix
    return None
