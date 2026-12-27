"""Command-line interface for skills, repo tools, templates, and agent hooks."""

from __future__ import annotations

import argparse
import io
import sys
from collections.abc import Callable, Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from ..feedback.versions import cli_version
from ..install.scope import resolve_scope
from ..models import SkillToolsError
from ..projects.fleet import exit_code_for
from ..runlog import SessionLog, timestamp
from ..telemetry import finish as finish_telemetry
from .arguments import HelpFormatter, SkillToolsParser, command_key
from .config_cmd import (
    _add_config_command,
    _command_config_explain,
    _command_config_init,
    _command_config_show,
)
from .doctor_cmd import _add_doctor_command, _command_doctor
from .feedback_cmd import FEEDBACK_COMMANDS, _add_feedback_command
from .hooks import (
    _add_hooks_command,
    _command_hooks_install,
    _command_hooks_installed,
    _command_hooks_list,
    _command_hooks_remove,
    _command_hooks_sync,
    _command_hooks_update,
)
from .hooks_upstream import (
    _command_hooks_upstream,
)
from .index_cmd import _add_index_command, _command_build_index, _command_search
from .lock_cmd import _add_lock_command, _command_lock
from .notes_cmd import NOTES_COMMANDS, _add_notes_command
from .projects_cmd import PROJECTS_COMMANDS, _add_projects_command
from .proposals_cmd import PROPOSALS_COMMANDS, _add_proposals_command
from .scoped import run_scoped
from .self_update_cmd import _add_self_update_command, _command_self_update
from .skills_cmd import SKILLS_LIST_COMMANDS, SKILLS_SCOPED_COMMANDS, _add_skills_command
from .skills_manage import check_installed_options, command_unmanaged_all_projects
from .status_cmd import _add_status_command, _command_status
from .store_cmd import STORE_COMMANDS, _add_store_command
from .templates_cmd import TEMPLATES_COMMANDS, _add_templates_command
from .tools_cmd import TOOLS_COMMANDS, _add_tools_command


def tool_version(command_name: str) -> str:
    return f"{command_name} {cli_version() or '(unknown version)'}"


def maybe_print_version(argv: Sequence[str] | None, command_name: str) -> bool:
    raw = list(argv if argv is not None else sys.argv[1:])
    if raw == ["--version"]:
        print(tool_version(command_name))
        return True
    return False


COMMAND_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("install & manage", ("skills", "hooks", "templates", "lock", "store")),
    ("browse the source", ("tools", "index", "notes")),
    ("state & setup", ("status", "doctor", "projects", "config", "self-update")),
    ("feedback & proposals", ("feedback", "proposals")),
)
"""Display groups for `skill-tools --help`. A new command goes into one of these;
any command left out is still listed, after the groups."""


class _GroupedCommandsHelpFormatter(HelpFormatter):
    """List the top-level subcommands under COMMAND_GROUPS headings (display only)."""

    def _iter_indented_subactions(self, action: argparse.Action):
        if not isinstance(action, argparse._SubParsersAction):
            yield from super()._iter_indented_subactions(action)
            return
        remaining = {sub.dest: sub for sub in action._get_subactions()}
        self._indent()
        for title, names in COMMAND_GROUPS:
            members = [remaining.pop(name) for name in names if name in remaining]
            if not members:
                continue
            yield argparse.Action(option_strings=[], dest=title, metavar=f"{title}:")
            self._indent()
            yield from members
            self._dedent()
        yield from remaining.values()
        self._dedent()


def build_parser(*, prog: str = "skill-tools") -> argparse.ArgumentParser:
    parser = SkillToolsParser(
        prog=prog,
        formatter_class=_GroupedCommandsHelpFormatter,
        description=(
            "List, install, update, and remove the Agent Skills registered in ai-tools.yaml "
            "and the agent hooks published by repo-hooks.yaml, list and install the tools in "
            "repo-tools.yaml, install and update the templates in repo-templates.yaml, and "
            "search all of them. "
            "Commands are `skill-tools <group> <verb>`: a group is a plural noun for things "
            "you can count (skills, hooks, tools, templates, notes, projects, proposals) or a singular one "
            "(config, store, index, feedback), and the same verb means the same thing in "
            "every group (list: the catalog; installed: what is managed here; install / "
            "update / sync / remove). Only commands that span groups stand alone: status, "
            "doctor, lock, self-update."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")
    _add_skills_command(commands)
    _add_hooks_command(commands)
    _add_lock_command(commands)
    _add_store_command(commands)
    _add_tools_command(commands)
    _add_templates_command(commands)
    _add_index_command(commands)
    _add_notes_command(commands)
    _add_status_command(commands)
    _add_doctor_command(commands)
    _add_projects_command(commands)
    _add_config_command(commands)
    _add_self_update_command(commands)
    _add_feedback_command(commands)
    _add_proposals_command(commands)
    return parser


_HOOKS_SCOPED_COMMANDS = {
    "install": _command_hooks_install,
    "installed": _command_hooks_installed,
    "update": _command_hooks_update,
    "remove": _command_hooks_remove,
    "sync": _command_hooks_sync,
    "upstream": _command_hooks_upstream,
}
_SCOPED_COMMANDS = {
    **{("skills", name): handler for name, handler in SKILLS_SCOPED_COMMANDS.items()},
    **{("hooks", name): handler for name, handler in _HOOKS_SCOPED_COMMANDS.items()},
    ("lock", None): _command_lock,
}
"""Commands that act on one scope, or on every ledger scope with --all-projects."""

_PLAIN_COMMANDS = {
    **{("skills", name): handler for name, handler in SKILLS_LIST_COMMANDS.items()},
    ("hooks", "list"): _command_hooks_list,
    **{("tools", name): handler for name, handler in TOOLS_COMMANDS.items()},
    **{("templates", name): handler for name, handler in TEMPLATES_COMMANDS.items()},
    **{("notes", name): handler for name, handler in NOTES_COMMANDS.items()},
    **{("store", name): handler for name, handler in STORE_COMMANDS.items()},
    **{("projects", name): handler for name, handler in PROJECTS_COMMANDS.items()},
    **{("feedback", name): handler for name, handler in FEEDBACK_COMMANDS.items()},
    **{("proposals", name): handler for name, handler in PROPOSALS_COMMANDS.items()},
    ("status", None): _command_status,
    ("doctor", None): _command_doctor,
    ("self-update", None): _command_self_update,
}
"""Commands called as ``handler(args, cwd)``."""


def run(
    args: argparse.Namespace,
    *,
    cwd: Path | None = None,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None = None,
) -> int:
    working_directory = (cwd or Path.cwd()).resolve()
    key = command_key(args)
    if key == ("skills", "installed"):
        check_installed_options(args)
        if args.unmanaged and args.all_projects:
            return command_unmanaged_all_projects(args, working_directory)
    if key in _SCOPED_COMMANDS:
        return run_scoped(args, working_directory, _SCOPED_COMMANDS[key])
    if key in _PLAIN_COMMANDS:
        return _PLAIN_COMMANDS[key](args, working_directory)
    if key == ("index", "search"):
        return _command_search(args, working_directory, embedder)
    if key == ("index", "build"):
        return _command_build_index(args, working_directory, embedder)
    if key == ("config", "show"):
        return _command_config_show(args, working_directory, resolve_scope(args, working_directory))
    if key == ("config", "explain"):
        return _command_config_explain(
            args, working_directory, resolve_scope(args, working_directory)
        )
    if key == ("config", "init"):
        return _command_config_init(args)
    raise SkillToolsError(f"unknown command: {' '.join(part for part in key if part)}")


_REDACTED_OPTIONS = {
    "feedback": ("--text", "--title", "--note"),
    "proposals": ("--reason", "--note"),
}
"""Options that carry text written by a person, by command group."""

_REDACTED_OUTPUT = {
    ("index", "search"): "[search output redacted]\n",
    ("feedback", "list"): "[feedback list output redacted]\n",
    ("proposals", "list"): "[proposals list output redacted]\n",
}
"""Commands whose stdout quotes documents, feedback bodies, or the reasons of proposals."""


def _redact_feedback_text(argv: Sequence[str]) -> list[str]:
    """Hide the text a person wrote in the copy of a command line written to the run log."""

    options = _REDACTED_OPTIONS.get(argv[0]) if argv else None
    if options is None:
        return list(argv)
    placeholder = f"[{argv[0]} text redacted]"
    redacted: list[str] = []
    hide_next = False
    for arg in argv:
        if hide_next:
            redacted.append(placeholder)
            hide_next = False
            continue
        name, separator, _ = arg.partition("=")
        # argparse also accepts a shortened option (--rea).
        if len(name) > 2 and any(option.startswith(name) for option in options):
            redacted.append(f"{name}={placeholder}" if separator else arg)
            hide_next = not separator
            continue
        redacted.append(arg)
    return redacted


def _redacted_stdout(raw: Sequence[str], stdout: str) -> str:
    """Replace the output of the commands in ``_REDACTED_OUTPUT``."""

    if not stdout:
        return stdout
    return _REDACTED_OUTPUT.get(tuple(raw[:2]), stdout)


def _dispatch(
    parser: argparse.ArgumentParser,
    argv: Sequence[str] | None,
    *,
    cwd: Path | None = None,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None = None,
    prog: str = "skill-tools",
) -> int:
    args = parser.parse_args(argv)
    try:
        return run(args, cwd=cwd, embedder=embedder)
    except SkillToolsError as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return exit_code_for(exc)


class _Tee:
    """Mirror writes to the live stream while copying them into a buffer."""

    def __init__(self, primary, mirror) -> None:
        self._primary = primary
        self._mirror = mirror

    def write(self, data):
        self._mirror.write(data)
        return self._primary.write(data)

    def flush(self) -> None:
        self._primary.flush()
        self._mirror.flush()

    def __getattr__(self, name):
        return getattr(self._primary, name)


def _system_exit_code(exc: SystemExit) -> int:
    if isinstance(exc.code, int):
        return exc.code
    return 0 if exc.code is None else 1


def _execute(argv: Sequence[str], cwd: Path, embedder) -> int:
    if maybe_print_version(argv, "skill-tools"):
        return 0
    try:
        code = _dispatch(build_parser(), argv, cwd=cwd, embedder=embedder, prog="skill-tools")
    except SystemExit as exc:
        return _system_exit_code(exc)
    # doctor promises to write nothing and stay offline; the next command sends instead.
    if argv[:1] != ["doctor"]:
        finish_telemetry()
    return code


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None = None,
) -> int:
    raw = list(argv if argv is not None else sys.argv[1:])
    working_directory = (cwd or Path.cwd()).resolve()
    session = SessionLog.from_environment()
    if session is None:
        return _execute(raw, working_directory, embedder)
    started = timestamp()
    stdout_buffer = io.StringIO()
    stderr_buffer = io.StringIO()
    with (
        redirect_stdout(_Tee(sys.stdout, stdout_buffer)),
        redirect_stderr(_Tee(sys.stderr, stderr_buffer)),
    ):
        code = _execute(raw, working_directory, embedder)
    try:
        logged_stdout = _redacted_stdout(raw, stdout_buffer.getvalue())
        session.record(
            argv=_redact_feedback_text(raw),
            cwd=working_directory,
            started=started,
            ended=timestamp(),
            exit_code=code,
            stdout=logged_stdout,
            stderr=stderr_buffer.getvalue(),
        )
    except OSError:
        pass
    return code


if __name__ == "__main__":
    raise SystemExit(main())
