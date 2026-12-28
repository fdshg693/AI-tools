"""Stop before a skill directory is replaced or deleted while it holds repo notes nobody saved.

Other files outside the manifest go away with the directory, because they are by-products.
A repo note was written by hand and cannot be made again.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path

from ..fs_links import is_link_like
from ..models import InstallError
from ..repo_notes import NOTES_DIRECTORY
from .policy import DEFAULT_EXCLUDED_DIRECTORIES, BundlePolicy

PASS_FORCE = "pass --force to discard them"
DELETE_THEM = "delete them"
"""For commands without a ``--force`` that would discard them."""


def unsaved_notes(
    target: Path, recorded: Mapping[str, str], incoming: Mapping[str, str]
) -> list[str]:
    """Notes under ``target`` whose content is neither ``recorded`` nor about to be put back.

    Both are ``{relative path: SHA-256}``. Links and files that are never bundled
    (caches, ``.env``) do not count.
    """

    top = target / NOTES_DIRECTORY
    if is_link_like(target) or is_link_like(top) or not top.is_dir():
        return []
    policy = BundlePolicy()
    found: list[str] = []
    for directory, child_dirs, child_files in os.walk(top, followlinks=False):
        child_dirs[:] = sorted(set(child_dirs) - DEFAULT_EXCLUDED_DIRECTORIES)
        for name in sorted(child_files):
            path = Path(directory) / name
            relative = path.relative_to(target).as_posix()
            if name == ".DS_Store" or is_link_like(path) or not policy.keep(relative):
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest not in (recorded.get(relative), incoming.get(relative)):
                found.append(relative)
    return found


def refuse_unsaved_notes(
    target: Path,
    recorded: Mapping[str, str],
    incoming: Mapping[str, str],
    *,
    discard: str = DELETE_THEM,
    skill: str | None = None,
) -> None:
    """Raise ``InstallError`` naming the notes that replacing ``target`` would lose.

    ``skill`` names a copy that `skills upstream` can save them from.
    """

    notes = unsaved_notes(target, recorded, incoming)
    if not notes:
        return
    keep = "copy them into the skill's folder in the source"
    if skill is not None:
        keep = (
            f"run `skill-tools skills upstream {skill}` (with --patch for a GitHub source; "
            "it says so when a note is under another repo_id)"
        )
    raise InstallError(
        f"repo notes in {target} are not in the source and would be lost: "
        f"{', '.join(notes)}; to keep them, {keep}, or {discard}"
    )
