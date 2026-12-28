"""Versions recorded in a feedback file: the source's, the installed copy's, and our own.

Every lookup here is best effort. A broken manifest, a failing command, or an
unreadable source yields ``None`` (never an exception), because feedback must
be saved whatever state the environment is in. Only a part of the source that could not
be fetched is worth a warning.
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterable
from importlib import metadata
from pathlib import Path
from typing import Any, TypeVar

from ..catalog import discover_catalog
from ..install.state import load_project_manifest
from ..install.manifest_verify import link_install_path, link_store_root
from ..install.scope import InstallScope
from ..install.store_links import find_store_record, load_store_manifest
from ..locations import project_root
from ..models import SkillToolsError, SourceUnavailableError
from ..repo_tools.load import RepoTool, load_repo_tools
from ..source import CatalogSource
from ..templates.catalog import load_template_catalog
from ..templates.lock import load_template_lock

VERSION_COMMAND_TIMEOUT = 5.0
"""Seconds to wait for ``<command> --version`` before recording no version."""

_VERSION_IN_OUTPUT = re.compile(r"\d+(?:\.\d+)+(?:[-+.][0-9A-Za-z.+-]*)?")
_T = TypeVar("_T")
_LOOKUP_ERRORS = (SkillToolsError, OSError, ValueError, KeyError, TypeError)


def cli_version() -> str | None:
    """skill-tools' own version: the checkout's pyproject.toml, else the installed metadata."""

    try:
        data = tomllib.loads((project_root() / "pyproject.toml").read_text(encoding="utf-8"))
        return str(data["project"]["version"]).strip() or None
    except (OSError, ValueError, KeyError):
        pass
    try:
        return metadata.version("skill-tools")
    except metadata.PackageNotFoundError:
        return None


def join_versions(values: Iterable[str | None]) -> str | None:
    """Distinct non-empty versions in first-seen order, joined as ``a, b``; None when none."""

    seen: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.append(value)
    return ", ".join(seen) if seen else None


# --- source versions --------------------------------------------------------


def _tool_manifest(source: CatalogSource, tool: RepoTool) -> tuple[str | None, tuple[str, ...]]:
    """``(version, command names)`` from the tool's pyproject.toml or package.json.

    ``SourceUnavailableError`` propagates.
    """

    try:
        data = tomllib.loads(source.read_file(tool.path / "pyproject.toml").decode("utf-8"))
    except SourceUnavailableError:
        raise
    except _LOOKUP_ERRORS + (UnicodeDecodeError,):
        data = None
    if isinstance(data, dict) and isinstance(data.get("project"), dict):
        project = data["project"]
        version = project.get("version")
        scripts = project.get("scripts")
        commands = tuple(scripts) if isinstance(scripts, dict) else ()
        return (version if isinstance(version, str) else None), commands
    try:
        package = json.loads(source.read_file(tool.path / "package.json").decode("utf-8"))
    except SourceUnavailableError:
        raise
    except _LOOKUP_ERRORS + (UnicodeDecodeError,):
        return None, ()
    if not isinstance(package, dict):
        return None, ()
    version = package.get("version")
    bin_field = package.get("bin")
    if isinstance(bin_field, dict):
        commands = tuple(bin_field)
    elif isinstance(bin_field, str) and isinstance(package.get("name"), str):
        commands = (package["name"].rsplit("/", 1)[-1],)
    else:
        commands = ()
    return (version if isinstance(version, str) else None), commands


class SourceVersions:
    """Current source versions, read once per kind and cached; failures give None."""

    def __init__(self, source: CatalogSource | None) -> None:
        self._source = source
        self._skills: dict[str, list[str | None]] | None = None
        self._tools: dict[str, tuple[str | None, tuple[str, ...]]] | None = None
        self._templates: dict[str, str] | None = None
        self._warned = False

    def _lookup(self, read: Callable[[CatalogSource], _T], default: _T) -> _T:
        """``read(source)``, or ``default`` when it fails; warns once about an unfetched part."""

        if self._source is None:
            return default
        try:
            return read(self._source)
        except SourceUnavailableError as exc:
            if not self._warned:
                self._warned = True
                print(
                    f"warning: source is unreadable, current versions are left blank: {exc}",
                    file=sys.stderr,
                )
        except _LOOKUP_ERRORS:
            pass
        return default

    def _skill_map(self) -> dict[str, list[str | None]]:
        if self._skills is None:
            self._skills = {}
            for record in self._lookup(discover_catalog, ()):
                for key in {record.name, record.canonical_id}:
                    self._skills.setdefault(key, []).append(record.version)
        return self._skills

    def _tool_map(self) -> dict[str, tuple[str | None, tuple[str, ...]]]:
        if self._tools is None:
            self._tools = self._lookup(
                lambda source: {
                    tool.key: _tool_manifest(source, tool) for tool in load_repo_tools(source)
                },
                {},
            )
        return self._tools

    def _template_map(self) -> dict[str, str]:
        if self._templates is None:
            templates = self._lookup(load_template_catalog, ())
            self._templates = {template.name: template.version for template in templates}
        return self._templates

    def version(self, kind: str, name: str) -> str | None:
        """The source version of a skill (name or canonical ID), tool (registry key), or template."""

        if kind == "skill":
            return join_versions(self._skill_map().get(name, ()))
        if kind == "tool":
            return self._tool_map().get(name, (None, ()))[0]
        if kind == "template":
            return self._template_map().get(name)
        return None

    def tool_commands(self, key: str) -> tuple[str, ...]:
        return self._tool_map().get(key, (None, ()))[1]


# --- installed versions -----------------------------------------------------


def _store_version(link_root: Path, entry: dict[str, Any]) -> str | None:
    """The version the store's own manifest records for a link entry's store path."""

    base = link_store_root(link_install_path(link_root, entry), entry)
    if base is None:
        return None
    record = find_store_record(load_store_manifest(base), entry["store"])
    return None if record is None else record.get("version")


def _scope_skill_versions(scope: InstallScope, canonical_id: str) -> list[str | None]:
    try:
        manifest = load_project_manifest(scope.root, state_dir=scope.state_dir)
    except _LOOKUP_ERRORS:
        return []
    versions: list[str | None] = []
    for entry in manifest.get("entries", ()):
        if entry.get("canonicalId") != canonical_id:
            continue
        version = entry.get("version")
        if entry.get("mode") == "link":
            with contextlib.suppress(*_LOOKUP_ERRORS):
                version = _store_version(scope.root, entry) or version
        versions.append(version)
    return versions


def installed_skill_version(canonical_id: str, cwd: Path) -> str | None:
    """The CWD project's managed copies, else the global ones; None when unmanaged."""

    project = join_versions(_scope_skill_versions(InstallScope.project(cwd), canonical_id))
    if project is not None:
        return project
    return join_versions(_scope_skill_versions(InstallScope.global_(), canonical_id))


def installed_template_version(name: str, cwd: Path) -> str | None:
    """The versions the CWD project's templates lock records (one per destination)."""

    try:
        entries = load_template_lock(InstallScope.project(cwd).root)
    except _LOOKUP_ERRORS:
        return None
    return join_versions(entry["version"] for entry in entries.values() if entry["name"] == name)


def command_version(command: str, *, timeout: float = VERSION_COMMAND_TIMEOUT) -> str | None:
    """The last version-looking token printed by ``<command> --version``, or None."""

    executable = shutil.which(command)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    found = _VERSION_IN_OUTPUT.findall(completed.stdout or completed.stderr or "")
    return found[-1] if found else None


def installed_tool_version(commands: Iterable[str]) -> str | None:
    """``--version`` of the first command that answers."""

    for command in commands:
        version = command_version(command)
        if version is not None:
            return version
    return None
