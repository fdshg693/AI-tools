"""Installing what the named skills need: the planning and the hook stage of `skills install`."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..hooks.catalog import load_hook_catalog
from ..hooks.install import HookTarget, apply_hook_changes, select_install_targets
from ..hooks.registrars import supports_global
from ..install.plan import InstallPlan, plan_items
from ..install.scope import InstallScope
from ..models import CatalogError, ConfigError, HookRecord, InstallError, SkillRecord
from ..needs.check import InstalledSkill, Presence, installed_skills, missing_needs
from ..needs.install import InstallNeeds, needs_of_install
from .hooks import _print_hook_changes, _record
from .needs_notice import source_hook_support, warn_missing


@dataclass
class Additions:
    """The needed parts to install along, checked but not written."""

    skills: list[InstallPlan] = field(default_factory=list)
    hooks: list[HookTarget] = field(default_factory=list)
    hook_warnings: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    """Needs that cannot be met; the install goes on without them."""
    notes: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.skills or self.hooks)


def plan_additions(
    scope: InstallScope,
    config,
    source,
    records: Sequence[SkillRecord],
    roots: Sequence[InstalledSkill],
    manifest: Mapping[str, Any],
    agents: Sequence[str] | None,
) -> Additions:
    """Resolve what ``roots`` need and lack to install plans. Nothing is printed or written."""

    needs = needs_of_install(scope, config, records, roots, manifest, agents=agents)
    by_id = {record.canonical_id: record for record in records}
    result = Additions()
    for name, names in needs.unresolved.items():
        result.warnings.append(
            f"{', '.join(names)} needs the skill {name}, but the source has no single skill of "
            "that name; continuing without it"
        )
    for (canonical_id, target), names in needs.skills.items():
        # --overwrite is about the named skills only.
        (item,) = plan_items(
            scope.root,
            [by_id[canonical_id].bundle],
            config,
            False,
            (target,),
            global_scope=scope.is_global,
        )
        if os.path.lexists(item.target):
            raise InstallError(
                f"{canonical_id} is needed by {', '.join(names)}, but {item.target} already "
                "exists; move it away, list the skill in needs.skip, or pass --no-deps"
            )
        result.skills.append(item)
        note = f"adding {canonical_id} (needed by {', '.join(names)})"
        if note not in result.notes:
            result.notes.append(note)
    _plan_hooks(scope, config, source, needs, result)
    return result


def _plan_hooks(
    scope: InstallScope, config, source, needs: InstallNeeds, result: Additions
) -> None:
    if not needs.hooks and not needs.undecided:
        return
    catalog: dict[str, HookRecord] = {hook.id: hook for hook in load_hook_catalog(source)}
    warnings: dict[str, None] = {}
    for hook_id, names in needs.undecided.items():
        if hook_id in catalog:
            raise ConfigError(
                f"the hook {hook_id} is needed by {', '.join(names)}, but nothing tells which "
                "agent reads that skill; pass --agent, set hooks.default_agents, or pass --no-deps"
            )
        warnings[_unavailable(hook_id, names, "is not in the source")] = None
    for (hook_id, agent), names in needs.hooks.items():
        hook = catalog.get(hook_id)
        if hook is None:
            warnings[_unavailable(hook_id, names, "is not in the source")] = None
        elif hook.agent(agent) is None:
            warnings[_unavailable(hook_id, names, f"does not support {agent}")] = None
        elif scope.is_global and not supports_global(agent):
            reason = f"cannot be installed with --global for {agent}"
            warnings[_unavailable(hook_id, names, reason)] = None
        else:
            try:
                targets, notices = select_install_targets(
                    tuple(catalog.values()),
                    [hook_id],
                    [agent],
                    config.hooks,
                    source,
                    scope.root,
                    global_scope=scope.is_global,
                )
            except CatalogError:
                warnings[_unavailable(hook_id, names, "is not distributable")] = None
                continue
            result.hooks.extend(targets)
            result.hook_warnings.extend(notices)
            result.notes.append(
                f"adding the hook {hook_id} ({agent}) (needed by {', '.join(names)})"
            )
    result.warnings.extend(warnings)


def _unavailable(hook_id: str, names: Sequence[str], reason: str) -> str:
    return f"the hook {hook_id}, needed by {', '.join(names)}, {reason}; continuing without it"


def print_additions(additions: Additions) -> None:
    for note in additions.notes:
        print(f"note: {note}", file=sys.stderr)
    for warning in additions.warnings:
        print(f"warning: {warning}", file=sys.stderr)


def run_hook_stage(scope: InstallScope, config, source, additions: Additions, *, dry_run: bool):
    """Install the needed hooks, or with ``dry_run`` only run every check of doing so."""

    try:
        return apply_hook_changes(
            scope.root,
            source=source,
            hooks_config=config.hooks,
            install=additions.hooks,
            dry_run=dry_run,
            state_dir=scope.state_dir,
            global_scope=scope.is_global,
        )
    except InstallError as exc:
        ids = ", ".join(dict.fromkeys(target.hook.id for target in additions.hooks))
        state = (
            "nothing was changed. --overwrite does not apply to needed hooks: run `skill-tools "
            "hooks install` for them first, list them in needs.skip, or pass --no-deps"
            if dry_run
            else "the skills are installed; run the same command again to add the hooks"
        )
        raise InstallError(f"could not install the needed hooks ({ids}): {exc}; {state}") from exc


def finish_hook_stage(
    scope: InstallScope, source, additions: Additions, result, *, dry_run: bool
) -> None:
    """Print and record what the hook stage did (or would do)."""

    result.warnings[:0] = additions.hook_warnings
    _print_hook_changes(result, dry_run, scope)
    _record(scope, result, dry_run, source=source, install=additions.hooks)


def warn_left_out(
    scope: InstallScope,
    config,
    source,
    roots: Sequence[InstalledSkill],
    manifest: Mapping[str, Any],
    agents: Sequence[str] | None,
) -> None:
    """`--no-deps`: name what the skills need and lack."""

    skills = [*installed_skills(scope, manifest["entries"]), *roots]
    missing = missing_needs(
        roots,
        Presence(scope, skills, manifest["hooks"], config=config),
        default_agents=agents or config.hooks.default_agents,
        skip=config.needs_skip,
        supports=source_hook_support(config, source, None),
    )
    warn_missing(scope, missing)


def print_related(
    scope: InstallScope,
    config,
    records: Sequence[SkillRecord],
    roots: Sequence[InstalledSkill],
    added: Iterable[InstallPlan],
    manifest: Mapping[str, Any],
) -> None:
    """One line with the skills the named ones refer to (``requires_skills``) and are not there.

    A name the source does not have (another vendor's skill) is left out: nothing here
    could install it.
    """

    by_id = {record.canonical_id: record for record in records}
    known = {record.name for record in records}
    placed = installed_skills(scope, manifest["entries"])
    present = Presence(scope, [*placed, *roots], (), config=config)
    adding = {by_id[item.bundle.canonical_id].name for item in added}
    related: dict[str, None] = {}
    for root in roots:
        record = by_id[root.canonical_id]
        for name in record.related_skills:
            if name not in known or name in adding or name in config.needs_skip:
                continue
            if not present.skill(name, root.destination, root.target):
                related[name] = None
    if related:
        print(f"related: {', '.join(related)} (not installed, optional)", file=sys.stderr)
