"""The skills and hooks that templates come with (``[bundle]`` of template.toml).

A template is judged like a skill that needs its bundle: it becomes an
``InstalledSkill`` whose name says it is a template. What is installed is read from
skill-tools.templates.lock, what each template comes with from the source, so this
needs a readable template catalog. Nothing here writes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..install.scope import InstallScope
from ..models import SkillNeeds, TemplateRecord
from ..templates.lock import EntryKey, join_path
from .check import InstalledSkill, MissingNeed, Presence, installed_skills, missing_needs


@dataclass(frozen=True)
class BundleRoot:
    """One template with a bundle, at the place it is (or is about to be) installed."""

    to: str
    template: TemplateRecord
    skill: InstalledSkill


def with_includes(catalog: Mapping[str, TemplateRecord], key: EntryKey) -> list[EntryKey]:
    """``key`` and every template it brings along; unknown names are left out."""

    keys = [key]
    seen = {key[1]}
    for to, name in keys:  # grows while it is walked
        template = catalog.get(name)
        for item in () if template is None else template.includes:
            if item.template not in seen:
                seen.add(item.template)
                keys.append((join_path(to, item.install_to.as_posix()), item.template))
    return [item for item in keys if item[1] in catalog]


def bundle_roots(
    config, catalog: Mapping[str, TemplateRecord], keys: Iterable[EntryKey]
) -> list[BundleRoot]:
    """The templates of ``keys`` that come with skills, hooks, or tools."""

    destination = config.resolve_destination(None).destination
    roots: list[BundleRoot] = []
    for to, name in keys:
        template = catalog.get(name)
        if template is None:
            continue
        bundle = template.bundle
        if bundle.skills or bundle.hooks or bundle.tools:
            needs = SkillNeeds(bundle.skills, bundle.hooks)
            # The space keeps the name apart from every skill's.
            skill = InstalledSkill(
                template.directory.as_posix(), f"the template {name}", None, destination, needs
            )
            roots.append(BundleRoot(to, template, skill))
    return roots


def missing_parts(
    scope: InstallScope,
    config,
    roots: Sequence[BundleRoot],
    manifest: Mapping[str, Any],
    supports: Callable[[str, str], bool],
) -> list[tuple[MissingNeed, BundleRoot]]:
    """The skills and hooks of ``roots`` that are not there, each with one template to
    install again for it. What those skills need in turn shows once they are installed."""

    if not any(root.skill.needs.skills or root.skill.needs.hooks for root in roots):
        return []
    placed = installed_skills(scope, manifest["entries"])
    missing = missing_needs(
        [root.skill for root in roots],
        Presence(scope, placed, manifest["hooks"], config=config),
        default_agents=config.hooks.default_agents,
        skip=config.needs_skip,
        supports=supports,
    )
    by_name: dict[str, BundleRoot] = {}
    for root in roots:
        by_name.setdefault(root.skill.name, root)
    return [(need, by_name[need.needed_by[0]]) for need in missing]
