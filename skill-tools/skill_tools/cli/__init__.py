"""Command-line interface for skills, repo tools, workflows, and agent hooks."""

from __future__ import annotations

import argparse
import copy
import io
import sys
import tomllib
from collections.abc import Callable, Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from ..install.scope import resolve_scope
from ..locations import project_root
from ..models import (
    CatalogError,
    ConfigError,
    EmbeddingError,
    IndexError,
    InstallError,
    SkillToolsError,
    SourceError,
)
from ..runlog import SessionLog, timestamp
from .config_cmd import (
    _add_config_command,
    _command_config_explain,
    _command_config_init,
    _command_config_show,
)
from .fb_cmd import execute_fb, fb_requested
from .fb_records_cmd import _add_fb_command, _command_fb
from ..projects.fleet import (
    FleetScope,
    ScopeSkipped,
    SourceCache,
    exit_code_for,
    ledger_scopes,
    refuse_global_overrides,
    run_each,
)
from ..models import EmptyInstallListError
from .hooks import (
    _add_hooks_command,
    _command_hooks_install,
    _command_hooks_installed,
    _command_hooks_list,
    _command_hooks_remove,
    _command_hooks_sync,
    _command_hooks_update,
    managed_hook_selectors,
)
from .lock_cmd import _add_lock_command, _command_lock, auto_write_lockfile
from .recording import touch_scope
from .index_cmd import (
    _add_build_index_command,
    _add_search_command,
    _command_build_index,
    _command_search,
)
from .skills import (
    _add_install_command,
    _add_list_command,
    _add_managed_commands,
    _command_adopt,
    _command_install,
    _command_installed,
    _command_list,
    _command_remove,
    _command_sync,
    _command_update,
    check_installed_options,
    command_unmanaged_all_projects,
    managed_skill_selectors,
)
from .tools_cmd import (
    _add_install_tools_command,
    _add_list_tools_command,
    _command_install_tools,
    _command_list_tools,
)
from .projects_cmd import PROJECTS_COMMANDS, _add_projects_command
from .store_cmd import STORE_COMMANDS, _add_store_command
from .status_cmd import _add_status_command, _command_status
from .report_cmd import _add_report_command, _command_report
from .self_update_cmd import _add_self_update_command, _command_self_update
from .workflow import _add_workflow_command, _command_workflow


def tool_version(command_name: str) -> str:
    data = tomllib.loads((project_root() / "pyproject.toml").read_text(encoding="utf-8"))
    version = str(data["project"]["version"]).strip()
    return f"{command_name} {version}"


def maybe_print_version(argv: Sequence[str] | None, command_name: str) -> bool:
    raw = list(argv if argv is not None else sys.argv[1:])
    if raw == ["--version"]:
        print(tool_version(command_name))
        return True
    return False


COMMAND_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "skills",
        (
            "list-skills",
            "install-skills",
            "installed-skills",
            "update-skills",
            "sync-skills",
            "remove-skills",
            "adopt",
            "lock",
            "store",
            "workflow",
        ),
    ),
    ("hooks", ("hooks",)),
    ("tools", ("list-tools", "install-tools")),
    ("search", ("search", "build-index")),
    ("status & config", ("status", "report", "projects", "config", "self-update")),
    ("feedback", ("fb",)),
)
"""Display groups for `skill-tools --help`. A new subcommand goes into one of these;
any subcommand left out is still listed, after the groups."""


class _GroupedCommandsHelpFormatter(argparse.HelpFormatter):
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
    parser = argparse.ArgumentParser(
        prog=prog,
        formatter_class=_GroupedCommandsHelpFormatter,
        description=(
            "List, install, update, and remove Agent Skills registered in ai-tools.yaml "
            "(list-skills / install-skills / ...; `install-skills self` installs the "
            "skill-tools companion skill), "
            "enumerate / install repo tools registered in repo-tools.yaml, "
            "browse agent hooks published by repo-hooks.yaml, "
            "and maintain the shared skill store behind `install-skills --mode link`."
        ),
        epilog=(
            "Save feedback without a subcommand: "
            "skill-tools --fb NAME [--fb-kind {skill,tool,workflow}] [--fb-text TEXT] "
            "[--fb-title TITLE]. "
            "Omit --fb-text to read the body from stdin. "
            "--config, --source, --repo, and --github-* select the catalog the same way as "
            "list-skills."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")
    _add_list_command(commands)
    _add_install_command(commands)
    _add_managed_commands(commands)
    _add_lock_command(commands)
    _add_list_tools_command(commands)
    _add_install_tools_command(commands)
    _add_workflow_command(commands)
    _add_hooks_command(commands)
    _add_search_command(commands)
    _add_build_index_command(commands)
    _add_store_command(commands)
    _add_status_command(commands)
    _add_report_command(commands)
    _add_projects_command(commands)
    _add_config_command(commands)
    _add_self_update_command(commands)
    _add_fb_command(commands)
    return parser


def _after_scoped_command(args: argparse.Namespace, cwd: Path, scope, code: int) -> None:
    """Ledger touch and, with `lockfile: true`, the skill-tools.lock rewrite."""

    if code == 0:
        auto_write_lockfile(args, cwd, scope)
    _touch_scope(args, scope, code)


def _touch_scope(args: argparse.Namespace, scope, code: int) -> None:
    """After a managed command succeeds, mark its scope as seen in the projects ledger.

    Read-only commands (``installed-skills``, ``hooks installed``) count too; a
    ``--dry-run`` does not.
    """

    if code == 0 and not getattr(args, "dry_run", False):
        touch_scope(scope)


def _fleet_selectors(args: argparse.Namespace) -> tuple[str | None, list[str]]:
    """The selector attribute of a fleet command (skills / hooks) and its values."""

    for attribute in ("skills", "hooks"):
        values = getattr(args, attribute, None)
        if isinstance(values, list):
            return attribute, values
    return None, []


def _run_all_projects(args: argparse.Namespace, cwd: Path, handler) -> int:
    """Run one managed command on every ledger scope, each with its own config.

    Sources (and catalogs) are shared per source identity. A failing scope does
    not stop the walk; the exit code is the largest failing scope's code.
    """

    refuse_global_overrides(args)
    if getattr(args, "locked", False):
        raise ConfigError(
            "--locked cannot be used with --all-projects; run `sync-skills --locked` in "
            "each project that commits skill-tools.lock"
        )
    if getattr(args, "force", False):
        print(
            "warning: --force applies to every scope in the projects ledger; "
            "check the changes with --dry-run first",
            file=sys.stderr,
        )
    items = ledger_scopes()
    if not items:
        print("(no recorded projects; run `skill-tools projects scan <dir>` to add them)")
        return 0
    sources = SourceCache()
    attribute, selectors = _fleet_selectors(args)
    matched: set[str] = set()

    def one(item: FleetScope) -> int:
        scope = item.scope
        scoped_args = args
        if selectors:
            hits = (
                managed_skill_selectors(scope, selectors)
                if attribute == "skills"
                else managed_hook_selectors(args, scope)
            )
            if not hits:
                raise ScopeSkipped(f"manages none of {', '.join(selectors)}")
            matched.update(hits)
            scoped_args = copy.copy(args)
            setattr(scoped_args, attribute, hits)
        try:
            code = handler(scoped_args, cwd, scope, sources=sources)
        except EmptyInstallListError as exc:
            raise ScopeSkipped(str(exc)) from exc
        _after_scoped_command(scoped_args, cwd, scope, code)
        return code

    tally = run_each(items, one)
    unmatched = [selector for selector in selectors if selector not in matched]
    if unmatched:
        print(
            f"error: no scope manages {', '.join(repr(s) for s in unmatched)}",
            file=sys.stderr,
        )
        tally.exit_code = max(tally.exit_code, 4)
    print(tally.summary(), file=sys.stderr)
    return tally.exit_code


def run(
    args: argparse.Namespace,
    *,
    cwd: Path | None = None,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None = None,
) -> int:
    working_directory = (cwd or Path.cwd()).resolve()
    if args.command == "list-skills":
        return _command_list(args, working_directory)
    scoped_skill_commands = {
        "install-skills": _command_install,
        "installed-skills": _command_installed,
        "update-skills": _command_update,
        "remove-skills": _command_remove,
        "sync-skills": _command_sync,
        "adopt": _command_adopt,
        "lock": _command_lock,
    }
    if args.command in scoped_skill_commands:
        if args.command == "installed-skills":
            check_installed_options(args)
            if args.unmanaged and args.all_projects:
                return command_unmanaged_all_projects(args, working_directory)
        if getattr(args, "all_projects", False):
            return _run_all_projects(args, working_directory, scoped_skill_commands[args.command])
        scope = resolve_scope(args, working_directory)
        code = scoped_skill_commands[args.command](args, working_directory, scope)
        _after_scoped_command(args, working_directory, scope, code)
        return code
    if args.command == "list-tools":
        return _command_list_tools(args, working_directory)
    if args.command == "install-tools":
        return _command_install_tools(args, working_directory)
    if args.command == "workflow":
        return _command_workflow(args, working_directory)
    if args.command == "hooks":
        hooks_command = getattr(args, "hooks_command", None)
        if hooks_command == "list":
            return _command_hooks_list(args, working_directory)
        handler = {
            "install": _command_hooks_install,
            "installed": _command_hooks_installed,
            "update": _command_hooks_update,
            "remove": _command_hooks_remove,
            "sync": _command_hooks_sync,
        }.get(hooks_command)
        if handler is not None:
            if getattr(args, "all_projects", False):
                return _run_all_projects(args, working_directory, handler)
            scope = resolve_scope(args, working_directory)
            code = handler(args, working_directory, scope)
            _after_scoped_command(args, working_directory, scope, code)
            return code
    if args.command == "store":
        return STORE_COMMANDS[args.store_command](args, working_directory)
    if args.command == "report":
        return _command_report(args, working_directory)
    if args.command == "status":
        return _command_status(args, working_directory)
    if args.command == "projects":
        return PROJECTS_COMMANDS[args.projects_command](args, working_directory)
    if args.command == "search":
        return _command_search(args, working_directory, embedder)
    if args.command == "build-index":
        return _command_build_index(args, working_directory, embedder)
    if args.command == "self-update":
        return _command_self_update(args, working_directory)
    if args.command == "fb":
        return _command_fb(args, working_directory)
    if args.command == "config" and getattr(args, "config_command", None) == "show":
        return _command_config_show(args, working_directory, resolve_scope(args, working_directory))
    if args.command == "config" and getattr(args, "config_command", None) == "explain":
        return _command_config_explain(
            args, working_directory, resolve_scope(args, working_directory)
        )
    if args.command == "config" and getattr(args, "config_command", None) == "init":
        return _command_config_init(args)
    raise SkillToolsError(f"unknown command: {args.command}")


_REDACTED_FB_OPTIONS = ("--fb-text", "--fb-title", "--note")


def _redact_fb_text(argv: Sequence[str]) -> list[str]:
    """Hide `--fb-text`, `--fb-title` and `--note` values in the copy written to the run log."""

    redacted: list[str] = []
    hide_next = False
    for arg in argv:
        if hide_next:
            redacted.append("[fb text redacted]")
            hide_next = False
            continue
        if arg in _REDACTED_FB_OPTIONS:
            redacted.append(arg)
            hide_next = True
            continue
        option = next((name for name in _REDACTED_FB_OPTIONS if arg.startswith(f"{name}=")), None)
        if option is not None:
            redacted.append(f"{option}=[fb text redacted]")
            continue
        redacted.append(arg)
    return redacted


def _redacted_stdout(raw: Sequence[str], stdout: str) -> str:
    """`search` and `fb list` print text taken from documents or feedback bodies."""

    if not stdout:
        return stdout
    if raw and raw[0] == "search":
        return "[search output redacted]\n"
    if len(raw) >= 2 and raw[0] == "fb" and raw[1] == "list":
        return "[fb list output redacted]\n"
    return stdout


def _exit_code(exc: SkillToolsError, *, compat_search: bool = False) -> int:
    if compat_search:
        return 1
    return exit_code_for(exc)


def _dispatch(
    parser: argparse.ArgumentParser,
    argv: Sequence[str] | None,
    *,
    cwd: Path | None = None,
    embedder: Callable[[Sequence[str]], Sequence[Sequence[float]]] | None = None,
    prog: str = "skill-tools",
    compat_search: bool = False,
) -> int:
    args = parser.parse_args(argv)
    try:
        return run(args, cwd=cwd, embedder=embedder)
    except (
        CatalogError,
        ConfigError,
        IndexError,
        SourceError,
        InstallError,
        EmbeddingError,
    ) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return _exit_code(exc, compat_search=compat_search)
    except SkillToolsError as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1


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
    if fb_requested(argv):
        try:
            return execute_fb(argv, cwd)
        except SystemExit as exc:
            return _system_exit_code(exc)
        except (
            CatalogError,
            ConfigError,
            IndexError,
            SourceError,
            InstallError,
            EmbeddingError,
        ) as exc:
            print(f"skill-tools: {exc}", file=sys.stderr)
            return _exit_code(exc)
        except SkillToolsError as exc:
            print(f"skill-tools: {exc}", file=sys.stderr)
            return 1
    try:
        return _dispatch(build_parser(), argv, cwd=cwd, embedder=embedder, prog="skill-tools")
    except SystemExit as exc:
        return _system_exit_code(exc)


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
            argv=_redact_fb_text(raw),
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
