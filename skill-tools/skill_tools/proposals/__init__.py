"""Proposals: a skill made in another repository, offered for registration in the source.

A proposal is one folder below the feedback root::

    <root>/proposals/<skill name>/<UTC time>/proposal.md   the record; its body is the reason
    <root>/proposals/<skill name>/<UTC time>/files/...     the copy of the skill

It is only a copy to be read by a person: nothing here registers a skill or runs a file of
it. The folder is built next to its final place and renamed, so a failure leaves neither
the record nor the copy.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import sys
import tempfile
import uuid
from collections.abc import Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from ..catalog import _parse_skill_document
from ..feedback import is_safe_name
from ..feedback.records import (
    STATUS_OPEN,
    STATUS_RESOLVED,
    default_title,
    render,
    replace_file,
    utc_text,
)
from ..fs_links import is_link_like
from ..install.policy import BundlePolicy
from ..install.unmanaged import directory_files
from ..models import CatalogError, ConfigError, SkillRecord, SkillToolsError
from ..skill_md import FRONTMATTER

PROPOSALS_DIR = "proposals"
RECORD_NAME = "proposal.md"
FILES_DIR = "files"
MAX_FILES = 200
MAX_BYTES = 10_000_000
RESOLUTIONS = ("registered", "declined", "duplicate")
_FOLDER_RE = re.compile(r"\d{8}-\d{6}(?:-\d+)?")
_REQUIRED_KEYS = frozenset({"id", "status", "name", "created", "files"})


@dataclass(frozen=True)
class ProposedSkill:
    """A skill folder that passed the checks, with the files to copy."""

    directory: Path
    name: str
    files: tuple[tuple[str, int], ...]
    """``(folder-relative POSIX path, size)``."""


def inspect_skill(directory: Path, policy: BundlePolicy) -> ProposedSkill:
    """Check a skill folder and list what a proposal copies; reads no file but ``SKILL.md``."""

    if is_link_like(directory):
        raise CatalogError(f"{directory} is a link; pass the folder that holds the files")
    if not directory.is_dir():
        raise CatalogError(f"not a skill folder: {directory}")
    paths, links = directory_files(directory, policy)
    if links:
        raise CatalogError(f"the skill holds links, which are not copied: {', '.join(links)}")
    if "SKILL.md" not in paths:
        raise CatalogError(f"no SKILL.md in {directory}")
    if len(paths) > MAX_FILES:
        raise CatalogError(f"too many files to propose: {len(paths)} (at most {MAX_FILES})")
    files: list[tuple[str, int]] = []
    for relative in paths:
        status = _stat(directory / relative)
        if not stat.S_ISREG(status.st_mode):
            raise CatalogError(f"not a regular file: {relative}")
        files.append((relative, status.st_size))
    total = sum(size for _, size in files)
    if total > MAX_BYTES:
        raise CatalogError(f"too large to propose: {total} bytes (at most {MAX_BYTES})")
    name = _parse_skill_document(_read(directory / "SKILL.md"), str(directory / "SKILL.md"))[0]
    if not is_safe_name(name):
        raise CatalogError(f"the skill name is not usable as a folder name: {name!r}")
    return ProposedSkill(directory, name, tuple(files))


def registered_as(skill: ProposedSkill, records: Sequence[SkillRecord]) -> list[str]:
    """Canonical IDs of the catalog skills that already use the name (case is ignored)."""

    names = {skill.name.casefold(), skill.directory.name.casefold()}
    return [
        record.canonical_id
        for record in records
        if names & {record.name.casefold(), record.bundle.name.casefold()}
    ]


def save_proposal(
    root: Path,
    skill: ProposedSkill,
    reason: str,
    *,
    sender: str | None,
    origin_path: str | None,
    cli_version: str | None,
    now: datetime | None = None,
) -> Path:
    """Copy the skill and write its record; return the absolute path of the new folder."""

    when = now if now is not None else datetime.now(timezone.utc)
    base = root / PROPOSALS_DIR
    parent = base / skill.name
    for folder in (base, parent):
        if is_link_like(folder):
            raise SkillToolsError(f"refusing to write through a link: {folder}")
    temporary: Path | None = None
    try:
        parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".proposal-", dir=base))
        hashes = _copy_files(skill, temporary / FILES_DIR)
        frontmatter = {
            "id": str(uuid.uuid4()),
            "status": STATUS_OPEN,
            "name": skill.name,
            "from": sender,
            "origin_path": origin_path,
            "cli_version": cli_version,
            "created": utc_text(when),
            "title": default_title(reason),
            "files": hashes,
        }
        (temporary / RECORD_NAME).write_bytes(
            render(frontmatter, reason.rstrip("\n") + "\n").encode("utf-8")
        )
        return _publish(temporary, parent, when).resolve()
    except OSError as exc:
        raise SkillToolsError(f"could not save the proposal in {parent}: {exc}") from exc
    finally:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)
        for folder in (parent, base):
            with suppress(OSError):  # not empty: other proposals, or the one just saved
                folder.rmdir()


@dataclass
class Proposal:
    """One saved proposal."""

    path: Path
    """The folder that holds ``proposal.md`` and ``files/``."""
    frontmatter: dict[str, Any]
    reason: str

    @property
    def status(self) -> str:
        return str(self.frontmatter["status"])

    @property
    def name(self) -> str:
        return str(self.frontmatter["name"])

    @property
    def created(self) -> str:
        return str(self.frontmatter["created"])

    @property
    def sender(self) -> str | None:
        value = self.frontmatter.get("from")
        return str(value).lower() if value else None

    def to_json(self) -> dict[str, Any]:
        return {**self.frontmatter, "reason": self.reason, "path": str(self.path)}


def read_proposal(folder: Path) -> Proposal:
    record = folder / RECORD_NAME
    try:
        text = record.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SkillToolsError(f"could not read the proposal {record}: {exc}") from exc
    match = FRONTMATTER.match(text)
    try:
        data = yaml.safe_load(match["body"]) if match else None
    except yaml.YAMLError as exc:
        raise SkillToolsError(f"broken frontmatter in {record}: {exc}") from exc
    if match is None or not isinstance(data, dict) or not set(data) >= _REQUIRED_KEYS:
        raise SkillToolsError(f"not a proposal record: {record}")
    if not isinstance(data["files"], dict):
        raise SkillToolsError(f"not a proposal record: {record}: files must be a mapping")
    # A hand-edited, unquoted time is read as a date.
    data = {
        key: value.isoformat() if isinstance(value, date) else value for key, value in data.items()
    }
    return Proposal(folder, data, text[match.end() :])


def iter_proposals(root: Path) -> Iterator[Proposal]:
    """Every proposal below the feedback root; links are skipped, a broken one is a warning."""

    base = root / PROPOSALS_DIR
    for parent in _folders(base):
        for folder in _folders(parent):
            if is_link_like(folder / RECORD_NAME):
                continue
            try:
                yield read_proposal(folder)
            except SkillToolsError as exc:
                print(f"warning: {exc}", file=sys.stderr)


def locate_proposal(root: Path, raw: str, cwd: Path) -> Path:
    """The proposal folder named by ``raw`` (the folder, or its ``proposal.md``) below ``root``."""

    path = Path(os.path.abspath(cwd / Path(raw).expanduser()))
    if path.name == RECORD_NAME:
        path = path.parent
    base = Path(os.path.abspath(root)) / PROPOSALS_DIR
    parts = path.relative_to(base).parts if path.is_relative_to(base) else ()
    if len(parts) != 2 or not _FOLDER_RE.fullmatch(parts[1]):
        raise ConfigError(f"not a proposal ({base}{os.sep}<skill name>{os.sep}<UTC time>): {raw}")
    for item in (base, path.parent, path, path / RECORD_NAME):
        if is_link_like(item):
            raise ConfigError(f"refusing a proposal path through a link: {item}")
    if not (path / RECORD_NAME).is_file():
        raise ConfigError(f"no such proposal: {raw}")
    return path


def resolve_proposal(
    proposal: Proposal,
    *,
    resolution: str,
    canonical_id: str | None,
    note: str | None,
    now: datetime,
) -> None:
    """Write the outcome into ``proposal.md``; the reason and the copy are not changed."""

    frontmatter = {
        **proposal.frontmatter,
        "status": STATUS_RESOLVED,
        "resolution": resolution,
        "canonical_id": canonical_id,
        "note": note,
        "resolved_at": utc_text(now),
    }
    replace_file(proposal.path / RECORD_NAME, render(frontmatter, proposal.reason))
    proposal.frontmatter = frontmatter


def _folders(parent: Path) -> list[Path]:
    """Real subfolders by name, without the hidden ones a running ``add`` builds."""

    if is_link_like(parent) or not parent.is_dir():
        return []
    return sorted(
        path
        for path in parent.iterdir()
        if not path.name.startswith(".proposal-") and not is_link_like(path) and path.is_dir()
    )


def _copy_files(skill: ProposedSkill, target: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    copied = 0
    for relative, _ in skill.files:
        source = skill.directory / relative
        if is_link_like(source):
            raise SkillToolsError(f"the skill changed while it was copied: {relative}")
        content = source.read_bytes()
        copied += len(content)
        if copied > MAX_BYTES:
            raise SkillToolsError("the skill changed while it was copied: it is now too large")
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        hashes[relative] = hashlib.sha256(content).hexdigest()
    return hashes


def _publish(temporary: Path, parent: Path, when: datetime) -> Path:
    """Rename the finished folder to the first free ``<stamp>[-n]``."""

    stamp = when.astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    index = 1
    while True:
        path = parent / (stamp if index == 1 else f"{stamp}-{index}")
        if not os.path.lexists(path):
            try:
                os.rename(temporary, path)
                return path
            except OSError:
                if not os.path.lexists(path):
                    raise
        index += 1


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise SkillToolsError(f"could not read {path}: {exc}") from exc


def _stat(path: Path) -> os.stat_result:
    try:
        return path.stat()
    except OSError as exc:
        raise SkillToolsError(f"could not read {path}: {exc}") from exc
