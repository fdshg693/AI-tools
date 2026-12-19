"""`doctor`: what this device still has to set up, and the warning shown after an install.

Reads the source's ``registry/device-setup.yaml`` and judges each item without
changing anything. The ``doctor`` settings always come from the global config.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import yaml

from ..config import create_source, doctor_settings
from ..device_setup import (
    DEVICE_SETUP_FILENAME,
    Device,
    Installed,
    ItemResult,
    evaluate,
    load_device_setup,
    related_items,
)
from ..device_setup.checks import MANUAL, MISSING
from ..device_setup.evaluate import SKIPPED, STATES, evaluate_item
from ..install.scope import InstallScope
from ..models import SkillToolsError
from ..repo_tools.load import load_repo_tools
from ..source import LocalSource, display_skill_path
from ..workflows import skill_requirements
from .arguments import (
    _add_runtime_arguments,
    _examples,
    _load_runtime_config,
    _source_description,
)
from .status_cmd import ATTENTION_EXIT_CODE


def _add_doctor_command(commands) -> None:
    parser = commands.add_parser(
        "doctor",
        help="show the settings this device still needs for the skills, hooks, and tools "
        "to work (changes nothing)",
        description=(
            "Judge every item of the source's registry/device-setup.yaml on this device and "
            "print how to fix what is not set up. Changes nothing and tests no connection; "
            "with a GitHub source only the list itself is downloaded. Values are never "
            "printed, only the names of keys and files.\n\n"
            "States:\n"
            "- ok: confirmed\n"
            "- missing: not set up, or not the expected value\n"
            "- manual: cannot be judged by a program; the output says how to check\n"
            "- unknown: a file could not be read, the check is newer than this skill-tools, or "
            "it needs a local clone\n"
            "- skipped: left out by doctor.skip\n"
            "- n/a: does not apply here (another OS, or what needs it is not installed)\n\n"
            "Without --all, only missing, manual, and unknown items are listed. Items whose "
            "condition no program can judge are only counted.\n\n"
            "The global config holds this device's settings: `doctor.profile: owner` also "
            "checks the repository owner's own infrastructure, and `doctor.skip` maps an item "
            "id to the reason this device does without it. They are read from there even with "
            "--config or SKILL_TOOLS_CONFIG. No project skill-tools.yaml is read.\n\n"
            f"Exit 0 whenever the list is printed; with --exit-code, {ATTENTION_EXIT_CODE} when "
            "a required item is missing or unknown, or the source has no device-setup.yaml."
        ),
        epilog=_examples(
            "skill-tools doctor", "skill-tools doctor --all", "skill-tools doctor --exit-code"
        ),
    )
    _add_runtime_arguments(parser, index_path=False)
    parser.add_argument("--all", action="store_true", help="list every item, whatever its state")
    parser.add_argument("--json", action="store_true", help="write every item as JSON")
    parser.add_argument(
        "--exit-code",
        action="store_true",
        help=f"exit {ATTENTION_EXIT_CODE} when a required item is missing or unknown",
    )


def _doc_location(doc: str, descriptor) -> str:
    path, separator, anchor = doc.partition("#")
    return f"{display_skill_path(path, descriptor)}{separator}{anchor}"


def _to_json(result: ItemResult, descriptor) -> dict:
    item = result.item
    return {
        "id": item.id,
        "title": item.title,
        "level": item.level,
        "scope": item.scope,
        "profile": item.profile,
        "state": result.state,
        "details": list(result.details),
        "condition": item.note,
        "why": item.why,
        "fix": item.fix,
        "byUser": item.by_user,
        "doc": _doc_location(item.doc, descriptor) if item.doc else None,
    }


_DETAIL_LABELS = {SKIPPED: "reason", MANUAL: "check"}


def _print_item(result: ItemResult, descriptor) -> None:
    item = result.item
    print(f"{result.state}\t{item.level}\t{item.id}\t{item.title}")
    if item.note is not None:
        print(f"  only if: {item.note}")
    for detail in result.details:
        print(f"  {_DETAIL_LABELS.get(result.state, 'found')}: {detail}")
    if not (result.shown or result.conditional):
        return
    print(f"  why: {item.why}")
    print(f"  fix: {item.fix}{' [by the user, not an AI agent]' if item.by_user else ''}")
    if item.doc:
        print(f"  doc: {_doc_location(item.doc, descriptor)}")


def _summary(results: Sequence[ItemResult]) -> dict:
    states = Counter(result.state for result in results)
    return {
        "states": {state: states[state] for state in STATES},
        "requiredFailing": sum(result.fails for result in results),
        "conditional": sum(result.conditional for result in results),
        "notChecked": {
            "profile": sum(result.other_profile for result in results),
            "skip": states[SKIPPED],
        },
    }


def _print_summary(summary: dict, *, listed_all: bool) -> None:
    states = ", ".join(f"{count} {state}" for state, count in summary["states"].items())
    print(f"summary: {states}; required and not ok: {summary['requiredFailing']}", file=sys.stderr)
    skipped = summary["notChecked"]
    print(
        f"not checked: {skipped['profile']} for another profile (doctor.profile), "
        f"{skipped['skip']} by doctor.skip",
        file=sys.stderr,
    )
    if summary["conditional"] and not listed_all:
        print(
            f"not listed: {summary['conditional']} not ok that matter only if you use "
            "something this command cannot detect (--all shows them)",
            file=sys.stderr,
        )


def _command_doctor(args: argparse.Namespace, cwd: Path) -> int:
    settings = doctor_settings()
    config = _load_runtime_config(args, cwd, scope=InstallScope.global_())
    source = create_source(config)
    setup = load_device_setup(source)
    if setup is None:
        message = (
            f"the source has no registry/{DEVICE_SETUP_FILENAME}, so nothing was checked; "
            "update the clone (or the configured source)"
        )
        if args.json:
            payload = {"source": _source_description(source), "registry": None, "items": []}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        print(f"warning: {message}", file=sys.stderr)
        return ATTENTION_EXIT_CODE if args.exit_code else 0
    known = {item.id for item in setup.items}
    for item_id in settings.skip:
        if item_id not in known:
            print(f"warning: doctor.skip.{item_id}: no such item in {setup.path}", file=sys.stderr)
    device = Device(source.root if isinstance(source, LocalSource) else None)
    results = evaluate(setup.items, device, settings)
    summary = _summary(results)
    if args.json:
        payload = {
            "source": _source_description(source),
            "registry": setup.path,
            "profile": settings.profile,
            "summary": summary,
            "items": [_to_json(result, source.descriptor) for result in results],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        listed = [result for result in results if args.all or result.shown]
        for result in listed:
            _print_item(result, source.descriptor)
        if not listed:
            print("(nothing to set up)")
        print(f"source: {_source_description(source)}", file=sys.stderr)
        _print_summary(summary, listed_all=args.all)
    return ATTENTION_EXIT_CODE if args.exit_code and summary["requiredFailing"] else 0


# -- after an install ------------------------------------------------------------------


def warn_missing_setup(
    source,
    *,
    scope: InstallScope | None = None,
    skills: Sequence = (),
    hooks: Sequence[tuple[str, str]] = (),
    tools: Sequence[str] = (),
) -> None:
    """Warn on stderr about missing settings of what was just installed.

    ``skills`` are the installed bundles. Never raises and never changes the
    exit code: the install is done, and the settings can follow.
    """

    if not (skills or hooks or tools):
        return
    try:
        _warn_missing_setup(source, scope, skills, hooks, tools)
    except (SkillToolsError, OSError, ValueError, yaml.YAMLError):
        print(
            "note: could not check the settings this needs; run `skill-tools doctor`",
            file=sys.stderr,
        )


def _warn_missing_setup(source, scope, skills, hooks, tools) -> None:
    setup = load_device_setup(source)
    if setup is None:
        return
    settings = doctor_settings()
    needed_tools: dict[str, str] = {}
    env: dict[str, None] = {}
    if skills:
        registered = load_repo_tools(source)
        for bundle in skills:
            required, variables = skill_requirements(source, bundle.canonical_id, registered)
            for tool in required:
                needed_tools.setdefault(tool, bundle.name)
            env.update(dict.fromkeys(variables))
    names = tuple(dict.fromkeys(bundle.name for bundle in skills))
    device = Device(
        source.root if isinstance(source, LocalSource) else None,
        assumed_commands=tools,
        extra_skills=names,
        extra_hooks=hooks,
        codex_scope=scope,
    )
    warned = False
    for tool, skill in needed_tools.items():
        if not device.has_command(tool):
            warned = True
            print(
                f"warning: skill {skill} requires the tool {tool!r}, which is not on PATH; "
                f"install it with `skill-tools tools install {tool}`",
                file=sys.stderr,
            )
    installed = Installed(names, tuple(hooks), (*tools, *needed_tools), tuple(env))
    for item, assume in related_items(setup.items, installed):
        result = evaluate_item(item, device, settings, assume=assume)
        if result.state != MISSING or result.conditional:
            continue
        warned = True
        print(
            f"warning: {item.id} ({item.level}) is not set up: {item.title}; "
            f"fix: {item.fix} ({_doc_location(item.doc, source.descriptor)})",
            file=sys.stderr,
        )
    if warned:
        print("note: `skill-tools doctor` shows the settings still missing", file=sys.stderr)
