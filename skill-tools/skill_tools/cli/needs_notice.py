"""How a missing need is worded, and the warnings the managed commands print about it."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..catalog import discover_catalog
from ..hooks.catalog import load_hook_catalog
from ..install.scope import InstallScope
from ..install.state import load_project_manifest
from ..models import SkillRecord, SkillToolsError, SourceUnavailableError
from ..needs.check import (
    HOOK,
    SKILL,
    InstalledSkill,
    MissingNeed,
    Presence,
    installed_skills,
    missing_needs,
)
from ..repo_tools.load import RepoTool
from ..source import LocalSource
from .arguments import _load_runtime_config

SupportCheck = Callable[[str, str], bool]


def fix_command(scope: InstallScope, need: MissingNeed) -> str:
    """The command that installs what is missing into ``scope``."""

    words = ["skill-tools", "hooks" if need.kind == HOOK else "skills", "install"]
    if scope.is_global:
        words.append("--global")
    elif scope.explicit:
        words += ["--project-dir", f'"{scope.root}"']
    if need.kind == HOOK:
        words += ["--agent", str(need.agent)]
    elif need.target is not None:
        words += ["--target", need.target]
    return " ".join([*words, need.name])


def need_label(need: MissingNeed) -> str:
    return f"the {need.kind} {need.name}" + (f" ({need.agent})" if need.agent else "")


def hook_support(read_catalog: Callable[[], Iterable[Any]]) -> SupportCheck:
    """``supports(hook id, agent)`` from the source's hook catalog, read on first use.

    A hook the source does not have, or a catalog that cannot be read, counts as
    supported: the need is then reported rather than hidden. A part of the source that
    could not be fetched is an error.
    """

    cache: dict[str, Any] | None = None

    def supports(hook_id: str, agent: str) -> bool:
        nonlocal cache
        if cache is None:
            try:
                cache = {hook.id: hook for hook in read_catalog()}
            except SourceUnavailableError:
                raise
            except SkillToolsError:
                cache = {}
        hook = cache.get(hook_id)
        return hook is None or hook.agent(agent) is not None

    return supports


def source_hook_support(config, source, sources) -> SupportCheck:
    """``hook_support`` for the warnings about missing parts.

    They can come after everything was written, so a hook catalog that could not be
    fetched is only pointed out and every hook counts as supported.
    """

    def read_catalog() -> Iterable[Any]:
        try:
            if sources is None:
                return load_hook_catalog(source)
            return sources.catalog(config, "hooks", load_hook_catalog)
        except SourceUnavailableError as exc:
            print(
                f"warning: could not check which agents the needed hooks support: {exc}",
                file=sys.stderr,
            )
            return ()

    return hook_support(read_catalog)


def find_missing(
    scope: InstallScope,
    config,
    skills: Sequence[InstalledSkill],
    hooks: Iterable[Mapping[str, Any]],
    supports: SupportCheck,
) -> list[MissingNeed]:
    """What ``skills`` lack, with the settings of ``config``; ``hooks`` are manifest entries."""

    return missing_needs(
        skills,
        Presence(scope, skills, hooks, config=config),
        default_agents=config.hooks.default_agents,
        skip=config.needs_skip,
        supports=supports,
    )


def warn_missing(scope: InstallScope, missing: Iterable[MissingNeed]) -> None:
    for need in missing:
        print(
            f"warning: {need_label(need)} is not installed but "
            f"needed by {', '.join(need.needed_by)}; run `{fix_command(scope, need)}`",
            file=sys.stderr,
        )


def warn_missing_after_update(
    scope: InstallScope, config, source, sources, updated: Mapping[str, SkillRecord] | None = None
) -> None:
    """`skills update` / `hooks update`: what the installed skills lack.

    ``updated`` holds the records a skills update takes, so ``--dry-run`` sees new needs.
    """

    manifest = load_project_manifest(scope.root, state_dir=scope.state_dir)
    skills = installed_skills(scope, manifest["entries"], updated)
    if not any(skill.needs.skills or skill.needs.hooks for skill in skills):
        return
    supports = source_hook_support(config, source, sources)
    warn_missing(scope, find_missing(scope, config, skills, manifest["hooks"], supports))


def warn_still_needed(
    args: argparse.Namespace,
    cwd: Path,
    scope: InstallScope,
    *,
    skills: Iterable[dict] = (),
    hooks: Iterable[dict] = (),
    keep_files: bool = False,
) -> None:
    """`skills remove` / `hooks remove`: name the skills that stay and need what goes.

    The removal goes on: stopping would force an order on removing several parts. It
    works without a config, so one that cannot be read only means no ``needs.skip``.
    """

    going = {entry["installPath"] for entry in skills}
    going_hooks = {(entry["hookId"], entry["agent"]) for entry in hooks}
    manifest = load_project_manifest(scope.root, state_dir=scope.state_dir)
    entries = manifest["entries"]
    staying = installed_skills(scope, [e for e in entries if e["installPath"] not in going])
    if not any(skill.needs.skills or skill.needs.hooks for skill in staying):
        return
    names = {
        skill.name
        for skill in installed_skills(scope, [e for e in entries if e["installPath"] in going])
    }
    try:
        config = _load_runtime_config(args, cwd, scope=scope)
    except SkillToolsError as exc:
        print(f"warning: needs.skip was not read: {exc}", file=sys.stderr)
        config = None
    kept_hooks = [e for e in manifest["hooks"] if (e["hookId"], e["agent"]) not in going_hooks]
    missing = missing_needs(
        staying,
        Presence(scope, staying, kept_hooks, gone=() if keep_files else going, config=config),
        default_agents=() if config is None else config.hooks.default_agents,
        skip=() if config is None else config.needs_skip,
    )
    for need in missing:
        if (need.name, need.agent) in going_hooks or (need.agent is None and need.name in names):
            print(
                f"warning: {need_label(need)} is still needed by {', '.join(need.needed_by)}",
                file=sys.stderr,
            )


def note_skills_using_hooks(scope: InstallScope, config, source, hook_ids: Iterable[str]) -> None:
    """`hooks install`: name the skills made for a hook when none of them is there.

    Only a hint, so a catalog that cannot be read leaves it out. So does a GitHub source,
    where the skill catalog can cost downloading more repositories.
    """

    if not isinstance(source, LocalSource):
        return
    try:
        records = discover_catalog(source)
        manifest = load_project_manifest(scope.root, state_dir=scope.state_dir)
        present = Presence(scope, installed_skills(scope, manifest["entries"]), (), config=config)
        for hook_id in dict.fromkeys(hook_ids):
            users = [record for record in records if hook_id in record.needs.hooks]
            if not users or any(
                user.name in config.needs_skip
                or present.skill(user.name, _default_destination(scope, config, user), None)
                for user in users
            ):
                continue
            commands = " or ".join(
                f"`{fix_command(scope, MissingNeed(SKILL, user.name, None, None, ()))}`"
                for user in users
            )
            print(
                f"note: the hook {hook_id} is for the skill "
                f"{', '.join(user.name for user in users)}, which is not installed; "
                f"run {commands}",
                file=sys.stderr,
            )
    except (SkillToolsError, OSError):
        return


def _default_destination(scope: InstallScope, config, record: SkillRecord) -> str:
    if scope.is_global:
        return config.global_destination_for(None)
    return config.destination_for(record.canonical_id)


def note_skills_using_tools(source, tools: Iterable[RepoTool]) -> None:
    """`tools install`: name the skills that use each tool. Whether they are installed is
    unknown, as the command has no scope."""

    try:
        records = discover_catalog(source)
    except (SkillToolsError, OSError):
        return
    for tool in tools:
        names = [
            record.name
            for record in records
            if {tool.key, tool.path.as_posix()} & set(record.repo_tools)
        ]
        if names:
            print(
                f"note: skills that use {tool.key}: {', '.join(names)} "
                "(`skill-tools skills install <name>`)",
                file=sys.stderr,
            )
