"""The action list of a hooks command (``HookChangeSet``) and what each verb means.

When a verb is added or renamed in ``install.py``, update its classification here too.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

PASSIVE_VERBS = frozenset({"unchanged", "keep-seed"})
_INSTALL_VERBS = frozenset({"install", "seed", "keep-seed", "register"})
_REMOVE_VERBS = frozenset({"remove", "unregister"})


@dataclass
class HookChangeSet:
    """What a hooks command did (or would do with --dry-run)."""

    actions: list[tuple[str, ...]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def hook_operations(actions: Iterable[tuple[str, ...]]) -> dict[tuple[str, str], str]:
    """The operation per (hook id, agent) from a hooks command's printed actions.

    ``update`` / ``unchanged`` lines already merge an update's remove + install.
    A key with only remove/unregister lines was removed; any placement or
    registration line means it was newly installed (an already managed hook is
    refused by ``hooks install``, so there is no reinstall for hooks).
    """

    verbs: dict[tuple[str, str], set[str]] = {}
    for verb, *fields in actions:
        if len(fields) >= 2:
            verbs.setdefault((fields[0], fields[1]), set()).add(verb)
    operations: dict[tuple[str, str], str] = {}
    for key, seen in verbs.items():
        if "update" in seen:
            operations[key] = "update"
        elif "unchanged" in seen:
            continue
        elif seen & _INSTALL_VERBS:
            operations[key] = "install"
        elif seen & _REMOVE_VERBS:
            operations[key] = "remove"
    return operations
