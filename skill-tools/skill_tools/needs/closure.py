"""The skills `skills sync` keeps or installs: ``install_skills`` and all they need."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from ..catalog import select_records
from ..install.scope import InstallScope
from ..models import CatalogError, SkillBundle, SkillRecord
from .check import InstalledSkill, Presence, installed_skills


@dataclass
class WantedSkills:
    bundles: list[SkillBundle] = field(default_factory=list)
    """The listed skills first, then the needed ones."""
    needed_by: dict[str, list[str]] = field(default_factory=dict)
    """Canonical ID of an unlisted skill -> the names of the skills that need it."""
    skills: list[InstalledSkill] = field(default_factory=list)
    """Every placement of the wanted skills once the sync is done."""


def _managed_bundle(entry: Mapping[str, Any]) -> SkillBundle:
    """Stands for a managed skill the source no longer has; it is only kept, never copied."""

    path = PurePosixPath(entry["canonicalId"])
    return SkillBundle(path.as_posix(), entry["bundleName"], path.parent, ())


def new_placement(
    scope: InstallScope, config, record: SkillRecord, target: str | None = None
) -> InstalledSkill:
    """Where a skill of the source is about to go, with the needs it has there."""

    if scope.is_global:
        destination = config.global_destination_for(target)
    else:
        destination = config.destination_for(record.canonical_id, target)
    return InstalledSkill(
        record.canonical_id, record.name, target, Path(destination).as_posix(), record.needs
    )


def wanted_with_needs(
    scope: InstallScope,
    config,
    records: Sequence[SkillRecord],
    listed: Sequence[SkillBundle],
    managed: Sequence[Mapping[str, Any]],
    *,
    updated: Collection[str] = (),
    locked: Collection[str] = (),
    bundled: Sequence[InstalledSkill] = (),
) -> WantedSkills:
    """Follow ``needs_skills`` from ``listed``; cycles and shared needs are visited once.

    The needs of a managed skill come from its installed SKILL.md, or from the source
    when it is in ``updated`` (canonical IDs this sync refreshes) or its file is gone.
    A needed skill that is there without this scope managing it is left alone, unless
    skill-tools.lock (``locked``) has it: the result must not depend on what else the
    device has. A name the source cannot resolve is left out and shows up as missing.

    ``bundled`` stands for the installed templates (``needs.bundle``). What they come with
    is kept when it is managed, and installed only when ``locked`` has it.
    """

    by_id = {record.canonical_id: record for record in records}
    placed = installed_skills(
        scope,
        managed,
        {key: by_id[key] for key in updated if key in by_id},
        fallback=by_id,
    )
    entries = {entry["canonicalId"]: entry for entry in managed}
    ids_by_name: dict[str, dict[str, None]] = {}
    for skill in placed:
        ids_by_name.setdefault(skill.name, {})[skill.canonical_id] = None
    present = Presence(scope, placed, (), config=config)
    listed_ids = {bundle.canonical_id for bundle in listed}
    result = WantedSkills(bundles=list(listed))
    seen = set(listed_ids)

    def follow(skill: InstalledSkill, *, keep_only: bool = False) -> None:
        for name in skill.needs.skills:
            if name in config.needs_skip:
                continue
            for found in _find(
                name, skill, ids_by_name, entries, by_id, present, locked, keep_only
            ):
                if found.canonical_id not in seen:
                    seen.add(found.canonical_id)
                    result.bundles.append(found)
                if found.canonical_id not in listed_ids:
                    names = result.needed_by.setdefault(found.canonical_id, [])
                    if skill.name not in names:
                        names.append(skill.name)

    for template in bundled:
        follow(template, keep_only=True)
    for bundle in result.bundles:  # grows while it is walked
        placements = [skill for skill in placed if skill.canonical_id == bundle.canonical_id]
        if not placements:
            placements = [new_placement(scope, config, by_id[bundle.canonical_id])]
        result.skills.extend(placements)
        for skill in placements:
            follow(skill)
    return result


def _find(
    name, skill, ids_by_name, entries, by_id, present, locked, keep_only
) -> list[SkillBundle]:
    """The bundles to want for one needed name; empty when it is met elsewhere or unknown."""

    if name in ids_by_name:
        return [
            by_id[key].bundle if key in by_id else _managed_bundle(entries[key])
            for key in ids_by_name[name]
        ]
    try:
        (record,) = select_records(by_id.values(), [name])
    except CatalogError:
        return []
    if record.canonical_id in locked:
        return [record.bundle]
    if keep_only or present.outside_skill(name, skill.destination, skill.target):
        return []
    return [record.bundle]
