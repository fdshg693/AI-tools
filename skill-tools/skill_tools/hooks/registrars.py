"""Per-agent hook registration: build entries and merge them into agent config files.

Each agent registers command hooks in its own JSON file with its own nesting:

- claude (``.claude/settings.json``) and codex (``.codex/hooks.json``):
  ``hooks.<event>[] = {matcher?, hooks: [<entry>]}``
- cursor (``.cursor/hooks.json``): ``{version: 1, hooks: {<event>: [<entry>]}}``
  with ``matcher`` inside the entry
- copilot (``.github/hooks/agent-tooling.json``): the same shape as cursor, in
  a file of its own (Copilot reads every ``*.json`` under ``.github/hooks/``);
  project entries carry ``cwd: "."`` so the root-relative command resolves
- antigravity (``.agents/hooks.json``): ``<hook-name>.<event>[]`` holding
  ``{matcher, hooks: [<entry>]}`` when a matcher is given, else the entry itself
- kilo: no registration file; placing the plugin enables it

With ``--global`` the files go under the home directory and the user-wide
registration files are edited instead (``~/.claude/settings.json``,
``~/.codex/hooks.json``, ``~/.cursor/hooks.json``,
``~/.gemini/config/hooks.json``, ``~/.copilot/hooks/agent-tooling.json``). Their command lines name the placed file by
absolute path (Cursor: relative to ``~/.cursor/``), computed once at install
time. Antigravity's user-wide file is the one documented for the App, CLI, and
IDE. Copilot's user-wide directory is fixed at ``~/.copilot`` (``COPILOT_HOME``
is not followed, so install and remove always agree; override it with
``hooks.global_destinations``).

skill-tools owns only the entries it inserted. They are identified by the
SHA-256 of their canonical JSON, recorded in the manifest, so removal never
touches a user's own entries even when they sit in the same matcher group.
Unknown keys are preserved; the file is rewritten with two-space indentation.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

from ..config import CLAUDE_SETTINGS_FILES, HooksConfig
from ..models import HookAgent, InstallError
from .agents import AGENT_SPECS

DEFAULT_INSTALL_DIRS = {agent: spec.install_dir for agent, spec in AGENT_SPECS.items()}
_REGISTRATION_FILES = {
    agent: spec.registration_file
    for agent, spec in AGENT_SPECS.items()
    if spec.registration_file is not None
}
GLOBAL_INSTALL_DIRS = {
    agent: spec.global_install_dir
    for agent, spec in AGENT_SPECS.items()
    if spec.global_install_dir is not None
}
"""Home-relative hook directories for ``--global``; agents missing here are refused."""
_GLOBAL_REGISTRATION_FILES = {
    agent: spec.global_registration_file
    for agent, spec in AGENT_SPECS.items()
    if spec.global_registration_file is not None
}
_VERSIONED = frozenset(agent for agent, spec in AGENT_SPECS.items() if spec.versioned)
"""Agents whose registration file is ``{version: 1, hooks: {...}}`` with flat entries."""
_ALWAYS_GROUPED = frozenset(
    agent for agent, spec in AGENT_SPECS.items() if spec.grouping == "always"
)
_GROUPED_WITH_MATCHER = frozenset(
    agent for agent, spec in AGENT_SPECS.items() if spec.grouping == "matcher"
)
_CURSOR_HOME = ".cursor/"
_GIT_ROOT = "$(git rev-parse --show-toplevel)"
_GIT_ROOT_PS = "(git rev-parse --show-toplevel)"


def supports_global(agent: str) -> bool:
    return agent in GLOBAL_INSTALL_DIRS


def install_dir_for(agent: str, config: HooksConfig, *, global_scope: bool = False) -> str:
    if global_scope:
        if not supports_global(agent):
            raise InstallError(f"{agent} hooks cannot be installed with --global")
        return config.global_destinations.get(agent, GLOBAL_INSTALL_DIRS[agent])
    return config.destinations.get(agent, DEFAULT_INSTALL_DIRS[agent])


def registration_file_for(
    agent: str, config: HooksConfig, *, global_scope: bool = False
) -> str | None:
    """Root-relative registration file for ``agent``; ``None`` for kilo.

    With ``global_scope`` the path is home-relative and ``settings_file: local``
    is ignored (Claude Code has no user-wide ``settings.local.json``).
    """

    if global_scope:
        return _GLOBAL_REGISTRATION_FILES.get(agent)
    if agent == "claude":
        return CLAUDE_SETTINGS_FILES[config.claude_settings_file]
    return _REGISTRATION_FILES.get(agent)


def entry_hash(entry: dict[str, Any]) -> str:
    canonical = json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


_SHELL_SPECIAL = re.compile(r"""[\s"'`$&|;<>()*?!#~{}\[\]%^,]""")


def _quote(path: str) -> str:
    """Double-quote a path for a one-string command line when it needs it.

    Plain relative paths stay unquoted so existing entries (and their hashes)
    do not change. Paths with a double quote cannot be expressed safely.
    """

    if '"' in path:
        raise InstallError(f"hook path contains a double quote: {path}")
    return f'"{path}"' if _SHELL_SPECIAL.search(path) else path


def _sh_quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def command_path(agent: str, main_path: str, home: Path | None = None) -> str:
    """The hook file path as it appears in the agent's command line.

    Project scope: ``main_path`` itself (root-relative POSIX). Global scope
    (``home`` given): an absolute POSIX path, or for Cursor a path relative to
    ``~/.cursor/`` when the file lies inside it.
    """

    if home is None:
        return main_path
    if agent == "cursor" and main_path.startswith(_CURSOR_HOME):
        return main_path[len(_CURSOR_HOME) :]
    return (PurePosixPath(home.resolve().as_posix()) / main_path).as_posix()


def _python_command(platform: str | None = None) -> str:
    """The interpreter name for ``runner: python`` on the installing machine.

    Registration files are machine-local (gitignored), so the choice is made at
    install time. Windows has ``python`` (``python3`` may be the Store stub);
    macOS/Linux hook processes often have only ``python3`` on PATH.
    """

    return "python" if (platform or sys.platform) == "win32" else "python3"


def _runner_words(runner: str, project: str) -> list[str]:
    if runner == "uv-script":
        return ["uv", "run", "--script"]
    if runner == "uv-project":
        return ["uv", "run", "--project", project]
    return [_python_command()]


# What the command does when it cannot start, for hooks that must not block then
# (``onError: pass``). Python and uv exit with 2 when the file is missing, which Claude Code,
# Codex and Cursor read as a denial; Copilot denies on any non-zero code. Exit with 1 where the
# agent shows it as a failure without denying, and with 0 on Copilot. Antigravity needs nothing.
# agent-hook-kit's ``snippet`` builds the same commands; the two cannot import each other, so
# their tests hold the same expected values.
_START_FAILURE_EXIT = {"claude": 1, "codex": 1, "cursor": 1, "copilot": 0}


def _start_guard_code(runner: str, exit_code: int) -> str:
    """Python code for ``-c`` that checks the hook file before starting it.

    Contains no double quote, ``$`` or ``%``, so it can stand in double quotes in any shell.
    ``sys.path[0]`` is the working folder with ``-c``; a ``json.py`` there must not be imported.
    """

    missing = "'hook file not found: '+p"
    stop = f"sys.exit({missing})" if exit_code else f"sys.exit(print({missing},file=sys.stderr))"
    if runner == "python":
        return (
            "import os,sys;p=sys.argv[1];del sys.argv[0];sys.path[0]=os.path.dirname(p);"
            f"os.path.isfile(p) or {stop};"
            "import runpy;runpy.run_path(p,run_name='__main__')"
        )
    return (
        f"import os,sys;del sys.path[0];import subprocess;p=sys.argv[-1];os.path.isfile(p) or {stop};"
        f"sys.exit(subprocess.call(sys.argv[1:]) and {exit_code})"
    )


def _pass_when_not_started(agent: str, runner: str, words: list[str]) -> list[str]:
    """``words`` changed so that a hook that cannot start never blocks ``agent``."""

    exit_code = _START_FAILURE_EXIT.get(agent)
    if exit_code is None:
        return words
    if agent == "codex" or (agent != "claude" and sys.platform != "win32"):
        # Codex's Windows command needs nothing: powershell -Command turns 2 into 1.
        return [*words, f"|| exit {exit_code}"]
    code = _start_guard_code(runner, exit_code)
    # Claude Code starts the words without a shell; the others get one string, and Windows
    # PowerShell 5.1 has no ``||``.
    return [
        _python_command(),
        "-c",
        code if agent == "claude" else f'"{code}"',
        *(words[1:] if runner == "python" else words),
    ]


def _entry_shape(
    agent: str, words: list[str], windows_words: list[str] | None = None
) -> dict[str, Any]:
    """Lay out the command words under the keys ``agent`` expects.

    The words arrive with quoting and paths already applied; this only decides
    the key layout per agent. ``windows_words`` is used by codex alone.
    """

    if agent == "claude":
        return {"type": "command", "command": words[0], "args": words[1:]}
    if agent == "codex":
        assert windows_words is not None
        return {
            "type": "command",
            "command": " ".join(words),
            "commandWindows": "powershell -NoProfile -Command "
            + '"'
            + " ".join(windows_words)
            + '"',
        }
    command = " ".join(words)
    if agent == "cursor":
        return {"command": command}
    return {"type": "command", "command": command}


def _command_words(
    agent: str, runner: str, main_path: str, home: Path | None
) -> tuple[list[str], list[str] | None]:
    """The command as quoted words, and Codex's Windows form of it."""

    if home is not None:
        return _global_command_words(agent, runner, main_path, home)
    return _project_command_words(agent, runner, main_path)


def _project_command_words(
    agent: str, runner: str, main_path: str
) -> tuple[list[str], list[str] | None]:
    """``main_path`` is project-relative POSIX."""

    if agent == "claude":
        root = "${CLAUDE_PROJECT_DIR}"
        return [*_runner_words(runner, root), f"{root}/{main_path}"], None
    if agent == "codex":
        # Codex runs hooks from the session CWD, so anchor on the git top level.
        posix = {"python": ["python3"]}.get(runner) or _runner_words(runner, f'"{_GIT_ROOT}"')
        windows = {"python": ["python"]}.get(runner) or _runner_words(runner, _GIT_ROOT_PS)
        return (
            [*posix, f'"{_GIT_ROOT}/{main_path}"'],
            [*windows, f"(Join-Path {_GIT_ROOT_PS} '{main_path}')"],
        )
    return [*_runner_words(runner, "."), _quote(main_path)], None


def _global_command_words(
    agent: str, runner: str, main_path: str, home: Path
) -> tuple[list[str], list[str] | None]:
    """For ``--global``: the placed file by absolute path."""

    path = command_path(agent, main_path, home)
    home_posix = home.resolve().as_posix()
    if agent == "claude":
        return [*_runner_words(runner, home_posix), path], None
    if agent == "codex":
        posix = ["python3"] if runner == "python" else _runner_words(runner, _sh_quote(home_posix))
        windows = ["python"] if runner == "python" else _runner_words(runner, _ps_quote(home_posix))
        return [*posix, _sh_quote(path)], [*windows, _ps_quote(path)]
    if agent in {"cursor", "antigravity", "copilot"}:
        # Same single command string as the project entry; the path is absolute.
        return [*_runner_words(runner, _quote(home_posix)), _quote(path)], None
    raise InstallError(f"{agent} hooks cannot be registered with --global")


def build_entry(
    agent: str,
    runner: str,
    main_path: str,
    registration: dict,
    *,
    home: Path | None = None,
    on_error: str | None = None,
) -> dict[str, Any]:
    """The hook entry skill-tools inserts (and later identifies by hash).

    ``main_path`` is root-relative POSIX. ``home`` selects the ``--global``
    form, where the command names the placed file under ``home`` by absolute path.
    ``on_error`` is the catalog's ``onError``. ``None`` (a version 1 catalog) keeps the plain
    command: whether the hook is meant to block is not known.
    """

    words, windows_words = _command_words(agent, runner, main_path, home)
    if on_error == "pass":
        words = _pass_when_not_started(agent, runner, words)
    entry = _entry_shape(agent, words, windows_words)
    if agent == "copilot" and home is None:
        # Copilot already runs repository hooks from the repository root; ``cwd``
        # (root-relative) states it so the relative path never depends on that.
        entry["cwd"] = "."
    if agent == "claude" and on_error is not None:
        # Copilot runs this file's hooks too, but drops ``args``: a bare ``python3`` would read
        # the payload as code, fail, and deny the tool. It prefers these keys; Claude Code
        # ignores them.
        entry.update(bash="exit 0", powershell="exit 0")
    for key, value in registration.items():
        if key == "event" or (key == "matcher" and agent not in _VERSIONED):
            continue
        entry[key] = value
    return entry


def registration_entries(
    spec: HookAgent, relative: str, main_path: str, home: Path | None
) -> list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]]:
    """``(catalog registration, registration-file entry, manifest record)`` per registration."""

    result = []
    for registration in spec.registrations:
        entry = build_entry(
            spec.agent, spec.runner, main_path, registration, home=home, on_error=spec.on_error
        )
        record = {
            "file": relative,
            "event": registration["event"],
            "matcher": registration.get("matcher"),
            "sha256": entry_hash(entry),
        }
        result.append((registration, entry, record))
    return result


def _command_texts(value: Any) -> Iterator[tuple[dict, str]]:
    """Every command-like dict in a registration document, with its command line."""

    if isinstance(value, dict):
        command = value.get("command")
        if isinstance(command, str):
            args = value.get("args")
            words = (
                [command, *(a for a in args if isinstance(a, str))]
                if isinstance(args, list)
                else [command]
            )
            yield value, " ".join([*words, str(value.get("commandWindows", ""))])
        for child in value.values():
            yield from _command_texts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _command_texts(child)


def _delete_last_entry(entries: list, digest: str) -> bool:
    """Delete the last dict in ``entries`` whose hash is ``digest``."""

    for position in range(len(entries) - 1, -1, -1):
        if isinstance(entries[position], dict) and entry_hash(entries[position]) == digest:
            del entries[position]
            return True
    return False


def _delete_last_grouped_entry(groups: list, matcher: str | None, digest: str) -> bool:
    """Like :func:`_delete_last_entry`, inside the groups for ``matcher``; drop an emptied group."""

    for index in range(len(groups) - 1, -1, -1):
        group = groups[index]
        if not (isinstance(group, dict) and group.get("matcher") == matcher):
            continue
        inner = group.get("hooks")
        if isinstance(inner, list) and _delete_last_entry(inner, digest):
            if not inner:
                del groups[index]
            return True
    return False


class RegistrationDocument:
    """One agent registration file loaded for editing."""

    def __init__(self, agent: str, relative: str, raw: bytes | None) -> None:
        self.agent = agent
        self.relative = relative
        self.raw = raw
        if raw is None or not raw.strip():
            self.data: dict[str, Any] = {}
        else:
            try:
                data = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise InstallError(
                    f"{relative} is not plain JSON (comments/JSONC are not supported); "
                    f"refusing to edit it: {exc}"
                ) from exc
            if not isinstance(data, dict):
                raise InstallError(f"{relative} must contain a JSON object")
            self.data = data
        self.changed = False

    # -- locating the event list -------------------------------------------------

    def _container_key(self, hook_id: str) -> str:
        """The top-level key that holds this hook's event mapping."""

        return hook_id.replace("_", "-") if self.agent == "antigravity" else "hooks"

    def _container(self, hook_id: str, create: bool) -> dict[str, Any] | None:
        """The mapping whose keys are event names."""

        key = self._container_key(hook_id)
        if create and self.agent in _VERSIONED:
            self.data.setdefault("version", 1)
        container = self.data.get(key)
        if container is None:
            if not create:
                return None
            container = self.data[key] = {}
        if not isinstance(container, dict):
            raise InstallError(f"{self.relative}: {key!r} must be a JSON object")
        return container

    def _events(self, hook_id: str, event: str, create: bool) -> list | None:
        container = self._container(hook_id, create)
        if container is None:
            return None
        events = container.get(event)
        if events is None:
            if not create:
                return None
            events = container[event] = []
        if not isinstance(events, list):
            raise InstallError(f"{self.relative}: hooks for {event!r} must be a JSON array")
        return events

    def _grouped(self, matcher: str | None) -> bool:
        return self.agent in _ALWAYS_GROUPED or (
            self.agent in _GROUPED_WITH_MATCHER and matcher is not None
        )

    # -- editing -------------------------------------------------------------------

    def add(self, hook_id: str, event: str, matcher: str | None, entry: dict) -> None:
        events = self._events(hook_id, event, create=True)
        assert events is not None
        if self._grouped(matcher):
            group = next(
                (
                    item
                    for item in events
                    if isinstance(item, dict)
                    and item.get("matcher") == matcher
                    and isinstance(item.get("hooks"), list)
                ),
                None,
            )
            if group is None:
                group = {"matcher": matcher, "hooks": []} if matcher is not None else {"hooks": []}
                events.append(group)
            group["hooks"].append(entry)
        else:
            events.append(entry)
        self.changed = True

    def remove(self, hook_id: str, event: str, matcher: str | None, digest: str) -> bool:
        """Remove the last entry with ``digest``; prune what becomes empty."""

        events = self._events(hook_id, event, create=False)
        if events is None:
            return False
        if self._grouped(matcher):
            removed = _delete_last_grouped_entry(events, matcher, digest)
        else:
            removed = _delete_last_entry(events, digest)
        if removed:
            self._prune(hook_id, event)
        return removed

    def _prune(self, hook_id: str, event: str) -> None:
        self.changed = True
        container = self._container(hook_id, create=False)
        assert container is not None
        if not container[event]:
            del container[event]
        if not container:
            del self.data[self._container_key(hook_id)]

    def foreign_commands(self, needle: str, owned: set[str]) -> list[str]:
        """Command lines not owned by skill-tools that mention ``needle``."""

        return [
            text
            for item, text in _command_texts(self.data)
            if needle in text.replace("\\", "/") and entry_hash(item) not in owned
        ]

    def content(self) -> bytes | None:
        """New file bytes, or ``None`` when the file should be deleted."""

        empty = not self.data or (self.agent in _VERSIONED and set(self.data) == {"version"})
        if empty:
            return None
        text = json.dumps(self.data, ensure_ascii=False, indent=2) + "\n"
        return text.encode("utf-8")
