"""`tools list` / `tools install`: the tools registered in repo-tools.yaml."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from ..config import create_source
from ..repo_tools.descriptions import resolve_description
from ..repo_tools.load import (
    RepoTool,
    install_repo_tools,
    load_repo_tools,
    resolve_install_root,
    select_repo_tools,
)
from ..source import display_skill_path
from .arguments import (
    _examples,
    _add_runtime_arguments,
    _load_runtime_config,
    _source_description,
)
from .doctor_cmd import warn_missing_setup
from .needs_notice import note_skills_using_tools


def _add_tools_command(commands) -> None:
    tools = commands.add_parser(
        "tools",
        help="list, install, and reinstall the tools registered in repo-tools.yaml",
        description=(
            "CLI tools registered in the source's repo-tools.yaml. Every entry is listed and "
            "installable; `release` is not consulted."
        ),
    )
    sub = tools.add_subparsers(dest="tools_command", required=True, metavar="<tools command>")
    _add_list_tools_command(sub)
    _add_install_tools_command(sub)
    _add_reinstall_tools_command(sub)


def _add_list_tools_command(sub) -> None:
    parser = sub.add_parser(
        "list",
        help=(
            "list the tools registered in repo-tools.yaml as name, path, install command, "
            "and summary"
        ),
        description=(
            "Print `tool name<TAB>path<TAB>install command<TAB>summary`; the resolved source "
            "goes to stderr. path is absolute for a local source and a blob URL for GitHub. "
            "summary comes from the entry's `description` locator (empty when unset); a "
            "broken locator exits 2. `--json` also gives `editable`: true when the install "
            "command has `--editable`, so an edit to the source at path takes effect without "
            "reinstalling; false means run `tools reinstall` after an edit."
        ),
        epilog=_examples("skill-tools tools list", "skill-tools tools list --json"),
    )
    _add_runtime_arguments(parser)
    parser.add_argument("--json", action="store_true", help="write the tools as JSON")


def _add_install_tools_command(sub) -> None:
    parser = sub.add_parser(
        "install",
        help="run the install command of repo-tools.yaml entries (all tools when none are named)",
        description=(
            "Run each selected tool's `install` command in the source root. Needs a local "
            "source (the commands are repo-relative); a GitHub source is refused. Stops at "
            "the first command that fails and reports the tool and its exit code (exit 4). "
            "Afterwards the skills that use each tool are named."
        ),
        epilog=_examples(
            "skill-tools tools install --dry-run", "skill-tools tools install aim tav"
        ),
    )
    _add_runtime_arguments(parser)
    parser.add_argument(
        "tools",
        nargs="*",
        help="tool names or repo-relative paths from repo-tools.yaml (default: every tool)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="show the install commands without running them"
    )


def _add_reinstall_tools_command(sub) -> None:
    parser = sub.add_parser(
        "reinstall",
        help="run the install command again for named tools after editing their source",
        description=(
            "Run each named tool's `install` command again in the source root, after its "
            "source was edited. An editable tool (`--editable` in its install command) already "
            "runs the source, so it is skipped unless --force is given. Needs a local source. "
            "Afterwards prints, per tool, the git repository of its path and `git status "
            "--short` of the path, so the edit can be committed there (for a submodule, commit "
            "there first and then update the pointer). Stops at the first failing command "
            "(exit 4)."
        ),
        epilog=_examples(
            "skill-tools tools reinstall aim2",
            "skill-tools tools reinstall skill-tools --force",
        ),
    )
    _add_runtime_arguments(parser)
    parser.add_argument(
        "tools",
        nargs="+",
        help="tool names or repo-relative paths from repo-tools.yaml (at least one)",
    )
    parser.add_argument("--force", action="store_true", help="reinstall editable tools too")
    parser.add_argument(
        "--dry-run", action="store_true", help="show the install commands without running them"
    )


def _command_list_tools(args: argparse.Namespace, cwd: Path) -> int:
    config = _load_runtime_config(args, cwd)
    source = create_source(config)
    rows: list[dict[str, str | bool]] = [
        {
            "name": tool.key,
            "path": display_skill_path(tool.path.as_posix(), source.descriptor),
            "install": tool.install,
            "description": resolve_description(tool, source),
            "editable": tool.editable,
        }
        for tool in load_repo_tools(source)
    ]
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for row in rows:
            print("\t".join((row["name"], row["path"], row["install"], row["description"])))
    print(f"source: {_source_description(source)}", file=sys.stderr)
    return 0


def _command_install_tools(args: argparse.Namespace, cwd: Path) -> int:
    config = _load_runtime_config(args, cwd)
    source = create_source(config)
    selected = select_repo_tools(load_repo_tools(source), args.tools)
    root = None if args.dry_run else resolve_install_root(source)
    action = "would install" if args.dry_run else "install"
    for tool in selected:
        print(f"{action}\t{tool.key}\t{tool.install}")
    if args.dry_run:
        return 0
    install_repo_tools(selected, root)
    print(f"source: {_source_description(source)}", file=sys.stderr)
    note_skills_using_tools(source, selected)
    warn_missing_setup(source, tools=[tool.key for tool in selected])
    return 0


def _command_reinstall_tools(args: argparse.Namespace, cwd: Path) -> int:
    config = _load_runtime_config(args, cwd)
    source = create_source(config)
    selected = select_repo_tools(load_repo_tools(source), args.tools)
    root = resolve_install_root(source)
    targets: list[RepoTool] = []
    for tool in selected:
        if tool.editable and not args.force:
            print(
                f"skip\t{tool.key}\teditable: edits under {tool.path.as_posix()} take effect "
                "without reinstalling (--force to run it anyway)"
            )
        else:
            targets.append(tool)
    action = "would reinstall" if args.dry_run else "reinstall"
    for tool in targets:
        print(f"{action}\t{tool.key}\t{tool.install}")
    if args.dry_run:
        return 0
    if targets:
        install_repo_tools(targets, root)
    print(f"source: {_source_description(source)}", file=sys.stderr)
    _print_git_status(selected, root)
    if targets:
        warn_missing_setup(source, tools=[tool.key for tool in targets])
    return 0


def _git(directory: Path, *arguments: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), *arguments],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def _print_git_status(tools: tuple[RepoTool, ...], root: Path) -> None:
    """Show where each tool's edits are to be committed: its git repository and status."""

    for tool in tools:
        directory = root / tool.path
        top = _git(directory, "rev-parse", "--show-toplevel")
        if not top or not top.strip():
            continue
        top_path = Path(top.strip())
        try:
            pathspec = directory.resolve().relative_to(top_path.resolve()).as_posix()
        except ValueError:
            pathspec = "."
        status = _git(top_path, "status", "--short", "--", pathspec) or ""
        lines = [line for line in status.splitlines() if line.strip()]
        summary = f"{len(lines)} changed path(s)" if lines else "no uncommitted changes"
        print(f"{tool.key}: git repository {top_path}: {summary}", file=sys.stderr)
        for line in lines:
            print(f"  {line}", file=sys.stderr)


TOOLS_COMMANDS = {
    "list": _command_list_tools,
    "install": _command_install_tools,
    "reinstall": _command_reinstall_tools,
}
