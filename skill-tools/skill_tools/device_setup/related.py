"""Which device-setup items belong to the skills, hooks, or tools just installed."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .load import Item


@dataclass(frozen=True)
class Installed:
    skills: tuple[str, ...] = ()
    """Skill names."""
    hooks: tuple[tuple[str, str], ...] = ()
    """``(hook id, agent)``."""
    tools: tuple[str, ...] = ()
    """Tools (repo-tools.yaml keys) installed, or required by an installed skill."""
    env: tuple[str, ...] = ()
    """Variables an installed skill declares in ``meta.requires_env``."""


def _only_for_hooks(item: Item) -> bool:
    conditions = item.conditions()
    return bool(conditions) and all("hook" in condition for condition in conditions)


def _directly_related(item: Item, installed: Installed) -> bool:
    for condition in item.conditions():
        wanted = condition.get("hook")
        if wanted is not None and any(
            wanted in ("*", hook_id) and condition.get("agent") in (None, agent)
            for hook_id, agent in installed.hooks
        ):
            return True
        if condition.get("skill") in installed.skills or (
            condition.get("command") in installed.tools
        ):
            return True
    if any(hook_id in item.covers.get("hooks", ()) for hook_id, _ in installed.hooks):
        return True
    # A hook's own prerequisites are not a tool's: `aim` alone does not need a hook's setup.
    return not _only_for_hooks(item) and any(
        tool in item.covers.get("tools", ()) for tool in installed.tools
    )


def related_items(items: Iterable[Item], installed: Installed) -> list[tuple[Item, bool]]:
    """``(item, assume)``; ``assume``: the item is needed whatever its ``when.any`` says.

    A variable a skill requires leads to the item covering it only when no
    directly related item covers that variable already.
    """

    items = list(items)
    result = [(item, False) for item in items if _directly_related(item, installed)]
    covered = {name for item, _ in result for name in item.covers.get("env", ())}
    for name in installed.env:
        if name in covered:
            continue
        for item in items:
            if name in item.covers.get("env", ()) and not _only_for_hooks(item):
                result.append((item, True))
                covered.update(item.covers["env"])
                break
    return result
