"""What an update of a skill brings: the files that changed and the CHANGELOG releases in between.

Both are measured from the manifest record, never from the files on disk, so an
edit made at the install location is not reported as a change in the source.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from ..models import SkillBundle
from ..templates.catalog import parse_version
from ..templates.changelog import releases_between
from .policy import SKILL_CHANGELOG


@dataclass(frozen=True)
class FileChanges:
    modified: tuple[str, ...] = ()
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.modified or self.added or self.removed)


@dataclass(frozen=True)
class ReleaseNotes:
    """The CHANGELOG releases an update passes through, or why none can be picked."""

    releases: tuple[str, ...] = ()
    problem: str = ""


def file_changes(recorded: Mapping[str, str], current: Mapping[str, str]) -> FileChanges:
    """Compare two ``{relative path: SHA-256}`` records."""

    return FileChanges(
        modified=tuple(
            sorted(path for path in recorded if current.get(path, recorded[path]) != recorded[path])
        ),
        added=tuple(sorted(set(current) - set(recorded))),
        removed=tuple(sorted(set(recorded) - set(current))),
    )


def release_notes(source, bundle: SkillBundle, old: str | None) -> ReleaseNotes | None:
    """The releases after ``old`` up to the bundle's version; None without a CHANGELOG.md.

    The file is read from the source because it is not part of the bundle.
    """

    path = PurePosixPath(bundle.directory) / SKILL_CHANGELOG
    if not source.list_files((path,)):
        return None
    new = bundle.version
    if old is None:
        return ReleaseNotes(problem="the installed version is not recorded")
    if new is None:
        return ReleaseNotes(problem="the skill has no version in the source")
    before, after = parse_version(old), parse_version(new)
    if before is None or after is None:
        unreadable = old if before is None else new
        return ReleaseNotes(problem=f"version {unreadable} is not in the form X.Y.Z")
    if after <= before:
        what = "was not bumped" if after == before else f"went down from {old}"
        return ReleaseNotes(problem=f"version {new} {what}")
    try:
        text = source.read_file(path).decode("utf-8")
    except UnicodeDecodeError:
        return ReleaseNotes(problem="it is not UTF-8")
    releases = tuple(releases_between(text, old, new))
    if not releases:
        return ReleaseNotes(problem=f"it has no entry after {old} up to {new}")
    return ReleaseNotes(releases)
