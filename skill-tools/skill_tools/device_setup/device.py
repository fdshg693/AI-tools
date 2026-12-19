"""What this device has: home, PATH, hooks and skills installed user-wide, Claude Code's env."""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path, PurePosixPath, PureWindowsPath

from ..install.scope import InstallScope
from ..install.state import load_project_manifest


def os_name() -> str:
    """``windows`` / ``macos`` / ``linux`` (WSL is ``linux``)."""

    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


def is_wsl() -> bool:
    if os_name() != "linux":
        return False
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
    except OSError:
        return False


def managed_settings_dir() -> Path:
    """Where Claude Code reads the settings an administrator manages."""

    return {
        "windows": Path(r"C:\Program Files\ClaudeCode"),
        "macos": Path("/Library/Application Support/ClaudeCode"),
    }.get(os_name(), Path("/etc/claude-code"))


@dataclass(frozen=True)
class ClaudeEnv:
    """The ``env`` of Claude Code's settings; managed settings win over the user's."""

    values: dict[str, tuple[str, str]] = field(default_factory=dict)
    """``name -> (value, file it comes from)``."""
    unreadable: tuple[str, ...] = ()

    def get(self, name: str) -> tuple[str, str] | None:
        return self.values.get(name)


def _settings_env(path: Path) -> dict[str, str]:
    """``env`` of one settings file; ``ValueError`` / ``OSError`` when it cannot be read."""

    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("not an object")
    env = data.get("env") or {}
    if not isinstance(env, dict):
        raise ValueError("env is not an object")
    return {str(key): "" if value is None else str(value) for key, value in env.items()}


@dataclass(frozen=True)
class CodexHooks:
    """One ``hooks.json`` of Codex and the hooks skill-tools registered in it."""

    registration_file: Path
    entries: tuple[dict, ...]


class Device:
    """Read-only view of this device; everything is read at most once.

    ``assumed_commands`` / ``extra_skills`` / ``extra_hooks`` stand for what was
    just installed, so its items apply even before PATH or the user-wide manifest shows it.
    """

    def __init__(
        self,
        repo_root: Path | None,
        *,
        assumed_commands: Sequence[str] = (),
        extra_skills: Sequence[str] = (),
        extra_hooks: Sequence[tuple[str, str]] = (),
        codex_scope: InstallScope | None = None,
    ) -> None:
        self.repo_root = repo_root
        """The local clone, or None when the source is GitHub."""
        self.home = Path.home()
        self.os = os_name()
        self._assumed_commands = frozenset(assumed_commands)
        self._extra_skills = tuple(extra_skills)
        self._extra_hooks = tuple(extra_hooks)
        self._codex_scope = codex_scope

    # -- commands ------------------------------------------------------------

    @cached_property
    def _search_path(self) -> str | None:
        """PATH; inside WSL without the Windows directories appended to it."""

        raw = os.environ.get("PATH")
        if raw is None or not is_wsl():
            return raw
        kept = [part for part in raw.split(os.pathsep) if not part.startswith("/mnt/")]
        return os.pathsep.join(kept)

    def which(self, name: str) -> str | None:
        """The executable for a bare command name (a path is never accepted)."""

        if not is_command_name(name):
            return None
        return shutil.which(name, path=self._search_path)

    def has_command(self, name: str) -> bool:
        return name in self._assumed_commands or self.which(name) is not None

    # -- user-wide installs --------------------------------------------------

    @cached_property
    def _manifest(self) -> dict:
        """The ``--global`` manifest, read without a lock or recovery."""

        scope = InstallScope.global_()
        return load_project_manifest(scope.root, state_dir=scope.state_dir)

    def skills(self) -> set[str]:
        return {*self._extra_skills, *(e["bundleName"] for e in self._manifest["entries"])}

    def hooks(self) -> set[tuple[str, str]]:
        """``(hook id, agent)`` pairs."""

        managed = ((entry["hookId"], entry["agent"]) for entry in self._manifest["hooks"])
        return {*self._extra_hooks, *managed}

    def codex_hooks(self) -> list[CodexHooks]:
        """The Codex hooks to look for a trust record of, per registration file."""

        scope = self._codex_scope or InstallScope.global_()
        manifest = load_project_manifest(scope.root, state_dir=scope.state_dir)
        by_file: dict[str, list[dict]] = {}
        for entry in manifest["hooks"]:
            if entry["agent"] == "codex":
                for registration in entry["registrations"]:
                    found = by_file.setdefault(registration["file"], [])
                    found.append({**registration, "hookId": entry["hookId"]})
        return [
            CodexHooks(scope.root.joinpath(*PurePosixPath(file).parts), tuple(entries))
            for file, entries in by_file.items()
        ]

    # -- settings --------------------------------------------------------------

    @cached_property
    def claude_env(self) -> ClaudeEnv:
        values: dict[str, tuple[str, str]] = {}
        unreadable: list[str] = []
        managed = managed_settings_dir()
        # Lowest priority first: the user's file, the managed file, then its drop-ins by name.
        files = [self.home / ".claude" / "settings.json", managed / "managed-settings.json"]
        try:
            names = sorted(os.listdir(managed / "managed-settings.d"))
        except FileNotFoundError:
            names = []
        except OSError:
            names = []
            unreadable.append(str(managed / "managed-settings.d"))
        files += [
            managed / "managed-settings.d" / name
            for name in names
            if name.endswith(".json") and not name.startswith(".")
        ]
        for path in files:
            try:
                env = _settings_env(path)
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                unreadable.append(self.show(path))
                continue
            values.update({key: (value, self.show(path)) for key, value in env.items()})
        return ClaudeEnv(values, tuple(unreadable))

    def resolve(self, path: str) -> Path | None:
        """A registry path (``~/...`` or repository-relative); None without a local clone."""

        if path.startswith("~/"):
            return self.home / path[2:]
        return None if self.repo_root is None else self.repo_root / path

    def show(self, path: Path) -> str:
        """``~/...`` under the home directory, the absolute path elsewhere."""

        try:
            return f"~/{path.relative_to(self.home).as_posix()}"
        except ValueError:
            return str(path)


def is_command_name(name: object) -> bool:
    return (
        isinstance(name, str)
        and bool(name)
        and not name.startswith("-")
        and not any(char in name for char in "/\\:")
    )


def is_registry_path(value: object) -> bool:
    """``~/...`` or repository-relative, staying inside its root."""

    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        return False
    if value.startswith("/") or (value.startswith("~") and not value.startswith("~/")):
        return False
    return ".." not in PurePosixPath(value).parts and not PureWindowsPath(value).drive
