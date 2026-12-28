"""Repo notes: what one repository learned about a skill, kept in the skill's own folder.

They live at ``<skill>/repo-notes/<repo_id>/<name>.md``, right below the folder of the
repository, so the path between ``repo-notes/`` and the file name is the ``repo_id``.

The catalog lists the notes of every repository apart from the skill's files
(``SkillBundle.notes``), and nothing installs those. ``project_records`` moves the ones a
project wants into ``SkillBundle.files``. It works on a copy, since one catalog serves many
projects, and code that forgets to call it installs no notes rather than someone else's.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from .models import ConfigError, SkillBundle, SkillRecord
from .repo_identity import normalize_repo_id, repository_root, resolve_repo_identity

if TYPE_CHECKING:
    from .config import SkillToolsConfig
    from .install.scope import InstallScope

NOTES_DIRECTORY = "repo-notes"
EVERY_REPOSITORY = "*"


def is_note_path(relative: PurePosixPath | str) -> bool:
    """Whether a skill-relative path lies in the skill's ``repo-notes/``."""

    parts = PurePosixPath(relative).parts
    return len(parts) > 1 and parts[0] == NOTES_DIRECTORY


def note_owner(relative: PurePosixPath | str) -> str | None:
    """The ``repo_id`` a note belongs to; None when it is no Markdown file in such a folder."""

    path = PurePosixPath(relative)
    if not is_note_path(path) or path.suffix.lower() != ".md":
        return None
    folder = "/".join(path.parts[1:-1])
    try:
        return folder if normalize_repo_id(folder) == folder else None
    except ConfigError:
        return None


@dataclass(frozen=True)
class NoteSelection:
    """Whose notes a project gets."""

    own: str | None
    """The project's ``repo_id``."""
    reason: str = ""
    """Why ``own`` is None."""
    include: tuple[str, ...] = ()
    """``repo_notes.include``: the other repositories."""

    def covers(self, owner: str | None) -> bool:
        return owner is not None and (
            owner == self.own or owner in self.include or EVERY_REPOSITORY in self.include
        )


def note_selection(config: SkillToolsConfig, root: Path) -> NoteSelection:
    """The selection of the project at ``root``.

    A ``repo_id`` in a skill-tools.yaml that this run does not read (a command run in a
    subfolder, or with ``--config``) may be there to hide the name of ``origin``. Notes are
    published under that name, so ``origin`` is not used then.
    """

    identity = resolve_repo_identity(config, root)
    own, reason = identity.repo_id, identity.reason
    if reason != "config" and (path := _unread_repo_id(config, root)) is not None:
        own = None
        reason = (
            f"{path} may set another repo_id but is not read here; run the command in that "
            "folder, or set repo_id in the config that is read"
        )
    return NoteSelection(own, reason, config.repo_notes_include)


SHARED_COPY = (
    "one copy shared by several repositories (link mode, --global); write the note in the "
    "source instead"
)


@dataclass(frozen=True)
class NoteWriter:
    """Whose notes `skills upstream` hands back from one installed copy."""

    own: str | None
    reason: str = ""
    """Why there is nobody (``own`` None)."""

    def refusal(self, relative: str) -> str | None:
        """Why the note ``relative`` is not handed back; None when it is this repository's."""

        owner = note_owner(relative)
        if owner is None:
            return (
                "not a repo note (only Markdown right below repo-notes/<repo_id>/, "
                "with the repo_id in lower case)"
            )
        if self.own is None:
            return f"a repo note is not handed back from here: {self.reason}"
        if owner != self.own:
            return (
                f"a repo note of {owner}, not of this repository; if this is its old repo_id, "
                f"rename the folder to {NOTES_DIRECTORY}/{self.own}/"
            )
        return None


def _unread_repo_id(config: SkillToolsConfig, root: Path) -> Path | None:
    from .config.load import _load_yaml

    for directory in dict.fromkeys((root.resolve(), repository_root(root))):
        path = None if directory is None else directory / "skill-tools.yaml"
        if path is None or path == config.config_path or not path.is_file():
            continue
        try:
            if _load_yaml(path).get("repo_id") is None:
                continue
        except ConfigError:
            pass
        return path
    return None


def with_notes(bundle: SkillBundle, selection: NoteSelection) -> SkillBundle:
    """``bundle`` with the selected notes among its files."""

    chosen = {path for path in bundle.notes if selection.covers(note_owner(path))}
    return replace(bundle, files=tuple(sorted({*without_notes(bundle).files, *chosen})))


def without_notes(bundle: SkillBundle) -> SkillBundle:
    """``bundle`` as a copy that several repositories share holds it (link mode, ``--global``)."""

    return replace(bundle, files=tuple(path for path in bundle.files if not is_note_path(path)))


def project_records(
    records: Iterable[SkillRecord], config: SkillToolsConfig, scope: InstallScope
) -> tuple[SkillRecord, ...]:
    """The records with the notes that a copy installed in ``scope`` holds."""

    records = tuple(records)
    if scope.is_global or not any(record.bundle.notes for record in records):
        return records
    selection = note_selection(config, scope.root)
    return tuple(
        replace(record, bundle=with_notes(record.bundle, selection))
        if record.bundle.notes
        else record
        for record in records
    )


def unknown_includes(records: Iterable[SkillRecord], config: SkillToolsConfig) -> Sequence[str]:
    """IDs in ``repo_notes.include`` that no skill has notes for (probably misspelt)."""

    if not config.repo_notes_include:
        return ()
    owners = {note_owner(path) for record in records for path in record.bundle.notes}
    return [
        repo_id
        for repo_id in config.repo_notes_include
        if repo_id != EVERY_REPOSITORY and repo_id not in owners
    ]
