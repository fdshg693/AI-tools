"""Compare two cached versions: metadata, files, and public names. No verdicts."""

from __future__ import annotations

import filecmp
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import Version

from pyinspect_core.cache import (
    FETCHED_SDIST,
    FETCHED_WHEEL,
    INDEX_NAME,
    TREE_DIRNAME,
    CacheState,
)
from pyinspect_core.config import (
    DIFF_BYTE_LIMIT,
    DIFF_CLASS_LIMIT,
    DIFF_CONTEXT_CHARS,
    DIFF_FILE_LIMIT,
    DIFF_MEMBER_LIMIT,
    DIFF_NAME_LIMIT,
    DIFF_SIGNATURE_LIMIT,
)
from pyinspect_core.index import iter_tree_entries
from pyinspect_core.layout import collapsible_test_dir, find_roots
from pyinspect_core.pypi import ProjectRelease
from pyinspect_core.surface import (
    Match,
    Member,
    PublicName,
    SourceTree,
    Surface,
    format_name,
    gc_paused,
)

DIFF_DIRNAME = "diff"


@dataclass(frozen=True)
class Side:
    """One version in the cache."""

    directory: Path
    release: ProjectRelease
    state: CacheState

    @property
    def version(self) -> str:
        return self.release.version

    @property
    def tree_root(self) -> Path:
        return self.directory / TREE_DIRNAME


@dataclass(frozen=True)
class _File:
    path: Path
    size: int
    is_test: bool


def _limited(lines: list[str], limit: int) -> list[str]:
    if len(lines) <= limit:
        return lines
    return [*lines[:limit], f"- (truncated: showing {limit} of {len(lines)})"]


def _group(title: str, lines: list[str], limit: int) -> list[str]:
    """A counted heading and its lines; nothing when there are none."""
    return [f"#### {title} ({len(lines)})", "", *_limited(lines, limit), ""] if lines else []


@dataclass(frozen=True)
class _Entry:
    name: str
    text: str  # location and signature included


@dataclass
class _Listing:
    """A list that keeps every name but gives up details when the file gets too large."""

    title: str
    entries: list[_Entry]
    limit: int
    priority: int  # lower keeps its details first
    detailed: int = 0  # how many entries from the top are written in full

    @property
    def shown(self) -> list[_Entry]:
        return self.entries[: self.limit]

    def lines(self) -> list[str]:
        lines = [
            entry.text if i < self.detailed else f"- {entry.name}"
            for i, entry in enumerate(self.entries)
        ]
        grouped = _group(self.title, lines, self.limit)
        if self.detailed < len(self.shown):
            grouped[2:2] = [
                f"Details of the first {self.detailed} only, to keep this file small. "
                "Look up the others with `--symbol` in each version.",
                "",
            ]
        return grouped


def _listing(title: str, entries: list[_Entry], limit: int, priority: int) -> list[_Listing]:
    return [_Listing(title, entries, limit, priority)] if entries else []


_Block = str | _Listing


def _render(blocks: list[_Block]) -> str:
    lines: list[str] = []
    for block in blocks:
        lines.extend([block] if isinstance(block, str) else block.lines())
    return "\n".join(lines)


def _fit(blocks: list[_Block]) -> str:
    """The text with as many details as ``DIFF_BYTE_LIMIT`` allows. Names alone can exceed it."""
    listings = [block for block in blocks if isinstance(block, _Listing)]
    for listing in listings:
        listing.detailed = len(listing.shown)
    text = _render(blocks)
    if len(text.encode()) <= DIFF_BYTE_LIMIT:
        return text
    for listing in listings:
        listing.detailed = 0
    # The counts of detailed entries can grow by two digits each.
    left = DIFF_BYTE_LIMIT - len(_render(blocks).encode()) - 2 * len(listings)
    for listing in sorted(listings, key=lambda item: item.priority):
        for entry in listing.shown:
            left -= len(entry.text.encode()) - len(f"- {entry.name}".encode())
            if left < 0:
                return _render(blocks)
            listing.detailed += 1
    return _render(blocks)


# Notes


def _wheel_tag(filename: str) -> str:
    return "-".join(filename.removesuffix(".whl").split("-")[-3:])


def _notes(old: Side, new: Side) -> list[str]:
    notes: list[str] = []
    for side in (old, new):
        if not side.state.is_fetched:
            notes.append(
                f"{side.version} has no files here ({side.state.reason}), so only the metadata "
                "is compared. Its index has the reason."
            )
        if side.state.status != FETCHED_WHEEL and not side.release.requires_dist:
            notes.append(
                f"PyPI lists no dependencies for {side.version}. Without a wheel, "
                "that can also mean they were not recorded."
            )
    if not (old.state.is_fetched and new.state.is_fetched):
        return notes
    if old.state.status != new.state.status:
        sdist, wheel = (old, new) if old.state.status == FETCHED_SDIST else (new, old)
        notes.append(
            f"{sdist.version} is an sdist and {wheel.version} is a wheel. Their layouts differ, "
            "so files and names can be listed without a change in the package."
        )
    elif old.state.status == FETCHED_WHEEL:
        tags = [_wheel_tag(side.state.read_wheel or "") for side in (old, new)]
        if tags[0] != tags[1] and not all(tag.endswith("-none-any") for tag in tags):
            notes.append(
                f"The wheels are for different environments ({tags[0]} and {tags[1]}), "
                "so files can differ for that reason alone."
            )
    return notes


# Metadata


def _requirement(text: str) -> Requirement | str:
    """Compares equal across spellings such as ``a (>=1)`` and ``A>=1``."""
    try:
        return Requirement(text)
    except InvalidRequirement:
        return text


def _same_specifier(old: str | None, new: str | None) -> bool:
    try:
        return SpecifierSet(old or "") == SpecifierSet(new or "")
    except InvalidSpecifier:
        return old == new


def _metadata_lines(old: ProjectRelease, new: ProjectRelease) -> list[str]:
    before, after = old.requires_python or "(none)", new.requires_python or "(none)"
    same = _same_specifier(old.requires_python, new.requires_python)
    lines = [f"- Requires-Python: {f'{after} (unchanged)' if same else f'{before} -> {after}'}"]
    old_items = {_requirement(text): text for text in old.requires_dist}
    new_items = {_requirement(text): text for text in new.requires_dist}
    removed = [f"  - removed: {text}" for key, text in old_items.items() if key not in new_items]
    added = [f"  - added: {text}" for key, text in new_items.items() if key not in old_items]
    if removed or added:
        return [*lines, "- Requires-Dist:", *removed, *added]
    return [*lines, f"- Requires-Dist: unchanged ({len(new_items)})"]


# Files


def _file_key(name: str) -> str | None:
    """The name to compare by, or None for generated metadata, which always changes."""
    parts = name.split("/")
    if parts[0].endswith(".dist-info") or name == "PKG-INFO":
        return None
    if any(part.endswith(".egg-info") for part in parts):
        return None
    if parts[0].endswith(".data"):
        # The directory name contains the version.
        return "/".join(("*.data", *parts[1:]))
    return name


def _files(tree_root: Path) -> dict[str, _File]:
    roots = find_roots(tree_root)
    found: dict[str, _File] = {}
    for entry in iter_tree_entries(tree_root, tree_root):
        key = _file_key(entry.name)
        if key is not None:
            is_test = collapsible_test_dir(tuple(entry.name.split("/")), roots) is not None
            found[key] = _File(tree_root / entry.name, entry.size, is_test)
    return found


def _is_changed(old: _File, new: _File) -> bool:
    return old.size != new.size or not filecmp.cmp(old.path, new.path, shallow=False)


def _file_lines(old: Side, new: Side) -> list[str]:
    before, after = _files(old.tree_root), _files(new.tree_root)
    groups: dict[str, list[str]] = {"Added": [], "Removed": [], "Changed": []}
    tests = dict.fromkeys(groups, 0)
    for key in sorted(before.keys() | after.keys()):
        a, b = before.get(key), after.get(key)
        if a is None and b is not None:
            kind, detail = "Added", f"{b.size} bytes"
        elif b is None and a is not None:
            kind, detail = "Removed", f"{a.size} bytes"
        elif a is not None and b is not None and _is_changed(a, b):
            kind, detail = "Changed", f"{a.size} -> {b.size} bytes"
        else:
            continue
        if any(item is not None and item.is_test for item in (a, b)):
            tests[kind] += 1
        else:
            groups[kind].append(f"- {key} ({detail})")
    lines: list[str] = []
    for kind, items in groups.items():
        lines.extend(_group(kind, items, DIFF_FILE_LIMIT))
    if any(tests.values()):
        counts = ", ".join(f"{count} {kind.lower()}" for kind, count in tests.items())
        lines.extend([f"- Files in test directories: {counts}", ""])
    return lines or ["- No differences", ""]


# Public names


def _excerpts(old: str, new: str) -> tuple[str, str]:
    """Both texts, or when one is too long, the part where they start to differ."""
    if max(len(old), len(new)) <= DIFF_SIGNATURE_LIMIT:
        return old, new
    common = next(
        (i for i, (a, b) in enumerate(zip(old, new, strict=False)) if a != b),
        min(len(old), len(new)),
    )
    start = max(common - DIFF_CONTEXT_CHARS, 0)
    end = start + DIFF_SIGNATURE_LIMIT

    def cut(text: str) -> str:
        head, tail = "..." if start else "", "..." if len(text) > end else ""
        return f"{head}{text[start:end]}{tail}"

    return cut(old), cut(new)


def _location(item: PublicName) -> str:
    target = item.target
    if target.definition is None:
        return f"{target.path} " if target.path else ""
    return f"{target.path}:{target.definition.line}-{target.definition.end_line} "


def _basis(surface: Surface) -> str:
    source = "`__all__`" if surface.from_all else "definitions and re-exports"
    return f"{len(surface.names)} from {source}"


def _changed_line(
    versions: tuple[str, str], items: tuple[PublicName, PublicName], texts: tuple[str, str]
) -> str:
    rows = zip(versions, items, _excerpts(*texts), strict=True)
    return "\n".join(
        [
            f"- {items[0].name}",
            *(f"  - {version}: {_location(item)}{text}" for version, item, text in rows),
        ]
    )


# Members of public classes


@dataclass(frozen=True)
class _SharedClass:
    """A class that is public in both versions, under the first of its public names."""

    root: str
    name: str
    old: Match
    new: Match

    def defines(self, old: Member | None, new: Member | None) -> bool:
        """Whether the member is in the body of this class, not inherited."""
        return (old is not None and old.owner == self.old) or (
            new is not None and new.owner == self.new
        )


@dataclass
class _MemberReport:
    """What to write about members under one root."""

    added: list[_Entry] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[_Entry] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)
    elsewhere: set[str] = field(default_factory=set)  # roots that list a difference of a class here

    def lines(self) -> list[_Block]:
        lines: list[_Block] = [
            *_listing("Added members", self.added, DIFF_MEMBER_LIMIT, 3),
            *_group("Removed members", self.removed, DIFF_MEMBER_LIMIT),
            *_listing("Changed members", self.changed, DIFF_MEMBER_LIMIT, 2),
        ]
        if self.outside:
            title = "Classes above with base classes that could not be followed"
            lines.extend(_group(title, self.outside, DIFF_MEMBER_LIMIT))
            lines.extend(
                [
                    "Members from those base classes are not seen, so the added and removed "
                    "members of these classes are not certain.",
                    "",
                ]
            )
        if self.elsewhere:
            roots = ", ".join(sorted(self.elsewhere))
            lines.extend([f"- More member differences of these classes are under: {roots}", ""])
        return lines


def _is_difference(old: Member | None, new: Member | None) -> bool:
    if all(member is None or member.is_special_variable for member in (old, new)):
        return False
    return old is None or new is None or old.describe() != new.describe()


def _also_line(shown: _SharedClass, affected: list[_SharedClass]) -> str:
    names = [
        cls.name if cls.root == shown.root else f"{cls.root}.{cls.name}"
        for cls in affected
        if cls is not shown
    ]
    if not names:
        return ""
    more = len(names) - DIFF_CLASS_LIMIT
    tail = f", and {more} more" if more > 0 else ""
    return f"\n  - Also in: {', '.join(names[:DIFF_CLASS_LIMIT])}{tail}"


def _member_reports(
    versions: tuple[str, str],
    trees: tuple[SourceTree, SourceTree],
    surfaces: dict[str, tuple[Surface, Surface]],
) -> dict[str, _MemberReport]:
    """Compare the classes that are public in both versions; list each difference once."""
    classes: dict[tuple[Match, Match], _SharedClass] = {}
    roots: dict[_SharedClass, set[str]] = {}
    for root, pair in surfaces.items():
        before, after = ({item.name: item.target for item in s.names} for s in pair)
        for name in sorted(before.keys() & after.keys()):
            a, b = trees[0].class_of(before[name]), trees[1].class_of(after[name])
            if a is not None and b is not None:
                cls = classes.setdefault((a, b), _SharedClass(root, name, a, b))
                roots.setdefault(cls, set()).add(root)

    # The same pair of definitions is the same difference. None: compared, and equal.
    affected: dict[tuple[Member | None, Member | None], list[_SharedClass] | None] = {}
    for cls in classes.values():
        old_members, new_members = trees[0].members(cls.old), trees[1].members(cls.new)
        for name in old_members.keys() | new_members.keys():
            key = old_members.get(name), new_members.get(name)
            if key not in affected:
                affected[key] = [] if _is_difference(*key) else None
            users = affected[key]
            if users is not None:
                users.append(cls)

    reports = {root: _MemberReport() for root in surfaces}
    entries: list[tuple[str, _SharedClass, Member | None, Member | None, str]] = []
    for (old, new), users in affected.items():
        member = new or old
        if not users or member is None:
            continue
        shown = next((cls for cls in users if cls.defines(old, new)), users[0])
        name = f"{shown.name}.{member.name}"
        entries.append((name, shown, old, new, _also_line(shown, users)))
        for root in {root for cls in users for root in roots[cls]} - {shown.root}:
            reports[root].elsewhere.add(shown.root)
    for name, shown, old, new, also in sorted(entries, key=lambda entry: entry[0]):
        report = reports[shown.root]
        if old is not None and new is not None:
            items = PublicName(name, old.target), PublicName(name, new.target)
            texts = old.describe(), new.describe()
            report.changed.append(_Entry(name, _changed_line(versions, items, texts) + also))
        elif new is not None:
            report.added.append(_Entry(name, format_name(PublicName(name, new.target)) + also))
        elif old is not None:
            report.removed.append(format_name(PublicName(name, old.target)) + also)

    different = {cls for users in affected.values() for cls in users or []}
    for cls in classes.values():
        if cls in different:
            bases = trees[0].outside_bases(cls.old), trees[1].outside_bases(cls.new)
            texts = [", ".join(items) or "(none)" for items in bases]
            if any(bases):
                text = texts[0] if texts[0] == texts[1] else " -> ".join(texts)
                reports[cls.root].outside.append(f"- {cls.name}: {text}")
    return reports


def _root_lines(
    old: Side,
    new: Side,
    trees: tuple[SourceTree, SourceTree],
    surfaces: tuple[Surface, Surface],
    members: _MemberReport,
) -> list[_Block]:
    before, after = ({item.name: item for item in surface.names} for surface in surfaces)
    changed: list[_Entry] = []
    for name in sorted(before.keys() & after.keys()):
        a, b = before[name], after[name]
        texts = trees[0].describe(a.target), trees[1].describe(b.target)
        if texts[0] != texts[1]:
            text = _changed_line((old.version, new.version), (a, b), texts)
            changed.append(_Entry(name, text))
    added = [
        _Entry(name, format_name(after[name])) for name in sorted(after.keys() - before.keys())
    ]
    removed = [format_name(before[name]) for name in sorted(before.keys() - after.keys())]

    lines: list[_Block] = [f"- Names: {_basis(surfaces[0])} -> {_basis(surfaces[1])}"]
    for side, surface in zip((old, new), surfaces, strict=True):
        lines.extend(f"- Partial ({side.version}): {path}: {why}" for path, why in surface.partial)
    if any(surface.partial for surface in surfaces):
        lines.append(
            "- The list of a partial version may be wrong, so added and removed names are not certain."
        )
    if surfaces[0].from_all != surfaces[1].from_all:
        lines.append(
            "- Only one version has a readable `__all__`, so a name can be listed as added or "
            "removed although both versions define it."
        )
    lines.append("")
    groups: list[_Block] = [
        *_listing("Added", added, DIFF_NAME_LIMIT, 1),
        *_group("Removed", removed, DIFF_NAME_LIMIT),
        *_listing("Changed", changed, DIFF_NAME_LIMIT, 0),
        *members.lines(),
    ]
    return [*lines, *(groups or ["- No differences", ""])]


@gc_paused()
def _name_lines(old: Side, new: Side) -> list[_Block]:
    trees = SourceTree(old.tree_root), SourceTree(new.tree_root)
    before, after = ({root.name: root for root in tree.roots} for tree in trees)
    surfaces = {
        name: (trees[0].surface(before[name]), trees[1].surface(after[name]))
        for name in sorted(before.keys() & after.keys())
    }
    members = _member_reports((old.version, new.version), trees, surfaces)
    lines: list[_Block] = []
    for name in sorted(before.keys() | after.keys()):
        lines.extend([f"### {name}", ""])
        if name in surfaces:
            lines.extend(_root_lines(old, new, trees, surfaces[name], members[name]))
        else:
            side = old if name in before else new
            lines.extend([f"- Only in {side.version}", ""])
    for side, tree in zip((old, new), trees, strict=True):
        failures = [
            f"- Not parsed ({side.version}): {path} ({error})"
            for path, error in sorted(tree.failures.items())
        ]
        lines.extend([*failures, ""] if failures else [])
    return lines or ["- (none)", ""]


def _version_lines(label: str, side: Side) -> Iterable[str]:
    yanked = ", yanked" if side.release.yanked else ""
    yield f"- {label}: {side.version} ({side.state.read_wheel or side.state.reason}{yanked})"
    yield f"  - Index: {(side.directory / INDEX_NAME).as_posix()}"
    if side.state.is_fetched:
        yield f"  - Files: {side.tree_root.as_posix()}/"


def render_diff(a: Side, b: Side) -> str:
    """Always from the older version to the newer one."""
    old, new = sorted((a, b), key=lambda side: Version(side.version))
    lines: list[_Block] = [f"# {new.release.name} {old.version} -> {new.version}", ""]
    notes = _notes(old, new)
    if notes:
        lines.extend(["## Notes", "", *(f"- {note}" for note in notes), ""])
    lines.extend(["## Versions", "", *_version_lines("Old", old), *_version_lines("New", new), ""])
    lines.extend(["## Metadata", "", *_metadata_lines(old.release, new.release), ""])
    if old.state.is_fetched and new.state.is_fetched:
        lines.extend(["## Files", "", *_file_lines(old, new)])
        lines.extend(["## Public names", "", *_name_lines(old, new)])
    return _fit(lines)


def write_diff(a: Side, b: Side) -> Path:
    """Write ``diff/<old>..<new>.md`` next to the version directories."""
    old, new = sorted((a, b), key=lambda side: Version(side.version))
    path = old.directory.parent / DIFF_DIRNAME / f"{old.version}..{new.version}.md"
    text = render_diff(old, new)
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
