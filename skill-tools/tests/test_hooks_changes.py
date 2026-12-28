"""Tests that every verb the hook planner emits is classified in ``hooks/changes.py``."""

from __future__ import annotations

import ast
from pathlib import Path

from skill_tools.hooks import changes, install


def _emitted_verbs() -> set[str]:
    """The first item of each tuple that ``hooks/install.py`` appends to ``actions``."""

    verbs: set[str] = set()
    for node in ast.walk(ast.parse(Path(install.__file__).read_text(encoding="utf-8"))):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "append"
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "actions"
        ):
            verb = node.args[0].elts[0]
            choices = [verb.body, verb.orelse] if isinstance(verb, ast.IfExp) else [verb]
            # A verb that is not a literal would escape this check, so it fails here.
            assert all(isinstance(choice, ast.Constant) for choice in choices), ast.unparse(node)
            verbs.update(choice.value for choice in choices)
    return verbs


def test_every_emitted_verb_is_classified() -> None:
    verbs = _emitted_verbs()
    assert {"install", "remove", "update", "unchanged"} <= verbs

    # An unclassified verb would drop out of the usage records without an error.
    unclassified = {
        verb
        for verb in verbs
        if not changes.hook_operations([(verb, "demo", "claude", "path")])
        and verb not in changes.PASSIVE_VERBS
    }
    assert unclassified == set()
