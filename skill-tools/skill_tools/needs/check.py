"""Which parts the installed skills need, and which of those are not there.

A skill names what it cannot work without in ``meta.needs_skills`` / ``needs_hooks``.
For a managed skill they are read from the ``SKILL.md`` on disk, never from the source,
so ``status --offline`` and ``skills remove`` judge them too. Nothing here writes.

A need is met by a part managed in the same scope, an unmanaged skill of that name in
the same destination, or one installed user-wide (an agent would load two copies
otherwise). What counts and what each command does: docs/needs.md.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from ..catalog import read_skill_header
from ..config.model import DEFAULT_DESTINATION
from ..hooks.catalog import AGENTS
from ..install.scope import InstallScope
from ..install.state import load_project_manifest
from ..install.unmanaged import has_unmanaged_skill
from ..models import CatalogError, InstallError, SkillNeeds, SkillRecord

SKILL = "skill"
HOOK = "hook"


@dataclass(frozen=True)
class InstalledSkill:
    """One placement of a skill (now, or after the command being planned)."""

    canonical_id: str
    name: str
    target: str | None
    destination: str
    """Root-relative POSIX directory the skill's own directory is in."""
    needs: SkillNeeds


@dataclass(frozen=True)
class MissingNeed:
    kind: str  # SKILL | HOOK
    name: str
    agent: str | None
    """The agent a hook is needed for; None for a skill."""
    target: str | None
    """The target of the (first) skill that needs it, for the command that installs it."""
    needed_by: tuple[str, ...]


def _header(scope: InstallScope, entry: Mapping[str, Any]) -> tuple[str, SkillNeeds] | None:
    path = scope.root / entry["installPath"] / "SKILL.md"
    try:
        return read_skill_header(path.read_bytes(), str(path))
    except (CatalogError, OSError):
        return None  # gone or broken: `status` reports the skill itself


def installed_skills(
    scope: InstallScope,
    entries: Iterable[Mapping[str, Any]],
    updated: Mapping[str, SkillRecord] | None = None,
    *,
    fallback: Mapping[str, SkillRecord] | None = None,
) -> list[InstalledSkill]:
    """The managed ``entries`` with their needs.

    ``updated`` maps a canonical ID to the catalog record that is about to replace
    its files. A skill whose SKILL.md cannot be read takes its record in ``fallback``,
    else needs nothing.
    """

    skills: list[InstalledSkill] = []
    for entry in entries:
        record = (updated or {}).get(entry["canonicalId"])
        header = _header(scope, entry) if record is None else None
        if header is None:
            record = record or (fallback or {}).get(entry["canonicalId"])
            header = (entry["bundleName"], SkillNeeds())
            if record is not None:
                header = (record.name, record.needs)
        name, needs = header
        destination = PurePosixPath(entry["installPath"]).parent.as_posix()
        skills.append(
            InstalledSkill(entry["canonicalId"], name, entry["target"], destination, needs)
        )
    return skills


def skill_agents(skill: InstalledSkill, default_agents: Sequence[str]) -> tuple[str, ...]:
    """The agents that read ``skill`` where it is installed."""

    if skill.target in AGENTS:
        return (skill.target,)
    if skill.destination.casefold() == DEFAULT_DESTINATION:
        return ("claude",)
    return tuple(default_agents)


class Presence:
    """The parts that meet a need in ``scope``.

    ``gone`` holds the install paths about to be deleted: they are still on disk, but
    must not count as unmanaged copies.
    """

    def __init__(
        self,
        scope: InstallScope,
        skills: Iterable[InstalledSkill],
        hooks: Iterable[Mapping[str, Any]],
        *,
        gone: Collection[str] = (),
        config=None,
    ) -> None:
        self._scope = scope
        self._names = {skill.name for skill in skills}
        self._hooks = {(entry["hookId"], entry["agent"]) for entry in hooks}
        self._gone = {path.casefold() for path in gone}
        self._config = config
        self._home: InstallScope | None = None
        self._home_names: set[str] = set()
        self._home_hooks: set[tuple[str, str]] = set()
        if scope.is_global:
            return
        self._home = InstallScope.global_()
        try:
            manifest = load_project_manifest(self._home.root, state_dir=self._home.state_dir)
        except (InstallError, OSError):
            return
        self._home_names = {
            skill.name for skill in installed_skills(self._home, manifest["entries"])
        }
        self._home_hooks = {(entry["hookId"], entry["agent"]) for entry in manifest["hooks"]}

    def managed_skill(self, name: str) -> bool:
        return name in self._names

    def outside_skill(self, name: str, destination: str, target: str | None) -> bool:
        """Whether ``name`` is there without this scope managing it."""

        if has_unmanaged_skill(self._scope.root, f"{destination}/{name}", self._gone):
            return True
        if self._home is None:
            return False
        if name in self._home_names:
            return True
        places = {destination}
        if self._config is not None:
            places.add(self._config.global_destination_for(target))
        return any(has_unmanaged_skill(self._home.root, f"{place}/{name}", ()) for place in places)

    def skill(self, name: str, destination: str, target: str | None) -> bool:
        return self.managed_skill(name) or self.outside_skill(name, destination, target)

    def hook(self, hook_id: str, agent: str) -> bool:
        return (hook_id, agent) in self._hooks or (hook_id, agent) in self._home_hooks


def needed_hooks(
    skills: Iterable[InstalledSkill], default_agents: Sequence[str], skip: Collection[str]
) -> dict[tuple[str, str], tuple[str, ...]]:
    """``(hook id, agent)`` -> the names of the skills that need it."""

    needed: dict[tuple[str, str], dict[str, None]] = {}
    for skill in skills:
        for hook_id in skill.needs.hooks:
            if hook_id in skip:
                continue
            for agent in skill_agents(skill, default_agents):
                needed.setdefault((hook_id, agent), {})[skill.name] = None
    return {key: tuple(names) for key, names in needed.items()}


def missing_needs(
    skills: Sequence[InstalledSkill],
    present: Presence,
    *,
    default_agents: Sequence[str] = (),
    skip: Collection[str] = (),
    supports: Callable[[str, str], bool] = lambda hook_id, agent: True,
) -> list[MissingNeed]:
    """What ``skills`` need and ``present`` lacks, skills first, one item per part.

    ``supports(hook id, agent)`` is False for a hook that does not exist for an agent:
    the skill has to do without it there, so it is not missing.
    """

    missing: list[MissingNeed] = []
    lacking: dict[str, list[InstalledSkill]] = {}
    for skill in skills:
        for name in skill.needs.skills:
            if name not in skip and not present.skill(name, skill.destination, skill.target):
                lacking.setdefault(name, []).append(skill)
    for name, needing in lacking.items():
        names = tuple(dict.fromkeys(skill.name for skill in needing))
        missing.append(MissingNeed(SKILL, name, None, needing[0].target, names))
    for (hook_id, agent), names in needed_hooks(skills, default_agents, skip).items():
        if not present.hook(hook_id, agent) and supports(hook_id, agent):
            missing.append(MissingNeed(HOOK, hook_id, agent, None, names))
    return missing
