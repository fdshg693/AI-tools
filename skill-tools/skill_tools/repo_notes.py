"""Repo notes: what one repository learned about a skill, kept in the skill's own folder.

They live at ``<skill>/repo-notes/<repo_id>/<name>.md``, right below the folder of the
repository, so the path between ``repo-notes/`` and the file name is the ``repo_id``.
"""

from __future__ import annotations

from pathlib import PurePosixPath

NOTES_DIRECTORY = "repo-notes"


def is_note_path(relative: PurePosixPath | str) -> bool:
    """Whether a skill-relative path lies in the skill's ``repo-notes/``."""

    parts = PurePosixPath(relative).parts
    return len(parts) > 1 and parts[0] == NOTES_DIRECTORY
