"""`templates list`: the templates announced by repo-templates.yaml."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..config import create_source
from ..source import display_skill_path
from ..templates.catalog import load_template_catalog, template_payload
from .arguments import (
    _add_runtime_arguments,
    _examples,
    _load_runtime_config,
    _source_description,
)


def _add_templates_command(commands) -> None:
    templates = commands.add_parser(
        "templates",
        help="list the templates in repo-templates.yaml",
        description=(
            "Folders to copy into a repository and keep there (plans, decision records, ...), "
            "from the folder that the source's repo-templates.yaml points to. Each template has "
            "its own version, declared in its template.toml. Nothing is written."
        ),
    )
    sub = templates.add_subparsers(
        dest="templates_command", required=True, metavar="<templates command>"
    )
    parser = sub.add_parser(
        "list",
        help="list templates as name, version, default destination, and summary",
        description=(
            "Print `name<TAB>version<TAB>default destination<TAB>summary`; the resolved source "
            "goes to stderr. The destination is relative to the adopting repository's root "
            "(`.` is the root itself). --json adds the template's location, the templates "
            "installed with it, and what to do after copying. A GitHub source is read with one "
            "API request per template; set GITHUB_TOKEN when the rate limit is hit."
        ),
        epilog=_examples("skill-tools templates list", "skill-tools templates list --json"),
    )
    _add_runtime_arguments(parser)
    parser.add_argument("--json", action="store_true", help="write the templates as JSON")


def _command_list_templates(args: argparse.Namespace, cwd: Path) -> int:
    source = create_source(_load_runtime_config(args, cwd))
    templates = load_template_catalog(source)
    if args.json:
        rows = [
            {
                **template_payload(item),
                "path": display_skill_path(item.directory.as_posix(), source.descriptor),
            }
            for item in templates
        ]
        print(json.dumps(rows, indent=2))
    elif not templates:
        print("(no templates)")
    else:
        for item in templates:
            print(
                "\t".join((item.name, item.version, item.install_to.as_posix(), item.description))
            )
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return 0


TEMPLATES_COMMANDS = {"list": _command_list_templates}
