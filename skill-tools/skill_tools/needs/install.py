"""What `skills install` adds to the named skills: everything they need and lack."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..catalog import select_records
from ..install.scope import InstallScope
from ..models import CatalogError, SkillRecord
from .check import InstalledSkill, Presence, installed_skills, skill_agents
from .closure import new_placement


@dataclass
class InstallNeeds:
    """Each part maps to the names of the skills that need it."""

    skills: dict[tuple[str, str | None], list[str]] = field(default_factory=dict)
    """``(canonical ID, target)`` of a skill to install."""
    hooks: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    """``(hook id, agent)`` of a hook that is not installed; the source may not have it."""
    unresolved: dict[str, list[str]] = field(default_factory=dict)
    """Needed skill names the source cannot resolve."""
    undecided: dict[str, list[str]] = field(default_factory=dict)
    """Hook ids needed where nothing tells which agent reads the skill."""


def _add(needing: dict[Any, list[str]], key: Any, name: str) -> None:
    names = needing.setdefault(key, [])
    if name not in names:
        names.append(name)


def needs_of_install(
    scope: InstallScope,
    config,
    records: Sequence[SkillRecord],
    roots: Sequence[InstalledSkill],
    manifest: Mapping[str, Any],
    *,
    agents: Sequence[str] | None = None,
) -> InstallNeeds:
    """Follow the needs of ``roots`` (the named skills where they are, or are about to be).

    A needed skill goes to the target of the skill that needs it. One that is there
    already stays as it is, but what a managed one needs is followed too, so running the
    same install again completes a partial one. ``agents`` replaces the agents the hooks
    are needed for.
    """

    by_id = {record.canonical_id: record for record in records}
    placed = installed_skills(scope, manifest["entries"], fallback=by_id)
    managed: dict[str, list[InstalledSkill]] = {}
    for skill in placed:
        managed.setdefault(skill.name, []).append(skill)
    present = Presence(scope, placed, manifest["hooks"], config=config)
    root_names = {skill.name for skill in roots}
    result = InstallNeeds()
    walked = [(skill, True) for skill in roots]
    seen = {(skill.canonical_id, skill.destination.casefold()) for skill in roots}
    for skill, placing in walked:  # grows while it is walked
        for name in skill.needs.skills:
            if name in root_names or name in config.needs_skip:
                continue
            found = managed.get(name)
            added = found is None
            if found is None:
                if present.outside_skill(name, skill.destination, skill.target):
                    continue
                try:
                    (record,) = select_records(records, [name])
                except CatalogError:
                    _add(result.unresolved, name, skill.name)
                    continue
                _add(result.skills, (record.canonical_id, skill.target), skill.name)
                found = [new_placement(scope, config, record, skill.target)]
            for item in found:
                key = (item.canonical_id, item.destination.casefold())
                if key not in seen:
                    seen.add(key)
                    walked.append((item, added))
        for hook_id in skill.needs.hooks:
            if hook_id in config.needs_skip:
                continue
            readers = agents or skill_agents(skill, config.hooks.default_agents)
            if not readers and placing:
                _add(result.undecided, hook_id, skill.name)
            for agent in readers:
                if not present.hook(hook_id, agent):
                    _add(result.hooks, (hook_id, agent), skill.name)
    return result
