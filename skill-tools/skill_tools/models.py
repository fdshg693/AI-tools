"""Shared data types and errors for the skill-tools library."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any


class SkillToolsError(Exception):
    """Base error that is safe to display to a CLI user."""


class CatalogError(SkillToolsError):
    """The source catalog is malformed or incomplete."""


class SourceError(SkillToolsError):
    """A configured source could not be read safely."""


class SourceUnavailableError(SkillToolsError):
    """A part of an opened source could not be fetched, so what it holds is unknown.

    Not a ``SourceError``: many callers take that one as "no such file" and go on, which
    would hide the failure.
    """


class ConfigError(SkillToolsError):
    """The skill-tools configuration is invalid."""


class EmptyInstallListError(ConfigError):
    """``skills sync`` / ``hooks sync`` found nothing listed to converge on.

    ``--all-projects`` counts such a scope as skipped instead of failed.
    """


class IndexError(SkillToolsError):
    """A CLI index is missing, invalid, or belongs to another source."""


class EmbeddingError(SkillToolsError):
    """An embedding request or response was invalid."""


class InstallError(SkillToolsError):
    """An install could not safely be completed."""


@dataclass(frozen=True)
class SkillBundle:
    """One deployable skill and the files (relative to ``directory``) an install places."""

    canonical_id: str
    name: str
    directory: PurePosixPath
    files: tuple[PurePosixPath, ...]
    # SKILL.md ``meta.version`` (display and records only; never compared by order).
    version: str | None = None
    notes: tuple[PurePosixPath, ...] = ()
    """The repo notes of every repository in the source. Only those that ``repo_notes``
    selected for a project are in ``files`` too."""


@dataclass(frozen=True)
class SkillNeeds:
    """What a skill cannot work without (``meta.needs_skills`` / ``meta.needs_hooks``)."""

    skills: tuple[str, ...] = ()
    hooks: tuple[str, ...] = ()


@dataclass(frozen=True)
class SkillRecord:
    """Catalog metadata and bundle information used by install and search."""

    bundle: SkillBundle
    name: str
    description: str
    body: str
    status: str
    tool: str
    plugin: str
    needs: SkillNeeds = SkillNeeds()
    related_skills: tuple[str, ...] = ()
    """``meta.requires_skills``: worth having along, never installed by itself."""
    repo_tools: tuple[str, ...] = ()
    """``meta.requires_repo_tools``: tool keys or paths of repo-tools.yaml, and other files."""

    @property
    def canonical_id(self) -> str:
        return self.bundle.canonical_id

    @property
    def directory(self) -> PurePosixPath:
        return self.bundle.directory

    @property
    def files(self) -> tuple[PurePosixPath, ...]:
        return self.bundle.files

    @property
    def version(self) -> str | None:
        return self.bundle.version


@dataclass(frozen=True)
class HookFile:
    """One file a hook distributes: where it lives in the source and where it is placed."""

    source_path: PurePosixPath
    install_path: PurePosixPath


@dataclass(frozen=True)
class HookAgent:
    """How one hook is delivered to one agent (claude, codex, cursor, antigravity, copilot, kilo)."""

    agent: str
    runner: str
    main: PurePosixPath
    files: tuple[HookFile, ...]
    seed_files: tuple[HookFile, ...]
    dependencies: tuple[str, ...]
    registrations: tuple[dict[str, Any], ...]
    on_error: str | None = None
    """``pass`` or ``deny``: what a failed hook does. ``None``: the catalog does not say."""


@dataclass(frozen=True)
class HookRecord:
    """One hook from the generated hook catalog, with every agent it supports."""

    id: str
    description: str
    distributable: bool
    requires_tools: tuple[str, ...]
    agents: tuple[HookAgent, ...]

    def agent(self, name: str) -> HookAgent | None:
        return next((item for item in self.agents if item.agent == name), None)

    @property
    def files(self) -> tuple[PurePosixPath, ...]:
        """Every source-relative file this hook references, across all agents."""

        return tuple(
            dict.fromkeys(
                item.source_path
                for agent in self.agents
                for item in (*agent.files, *agent.seed_files)
            )
        )


@dataclass(frozen=True)
class TemplateFile:
    """One file a template distributes; ``install_path`` is relative to its destination.

    ``kind`` is how an update treats it: ``managed``, ``sectioned``, or ``seed``.
    """

    source_path: PurePosixPath
    install_path: PurePosixPath
    kind: str


@dataclass(frozen=True)
class TemplateInclude:
    """Another template installed along, below the including template's destination."""

    template: str
    install_to: PurePosixPath


@dataclass(frozen=True)
class TemplateBundle:
    """The parts used along with a template (``[bundle]`` of its template.toml), by name.

    The template works without them; they are installed with it unless declined.
    """

    skills: tuple[str, ...] = ()
    hooks: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    """Keys of repo-tools.yaml. Never installed by itself, only pointed out."""


@dataclass(frozen=True)
class TemplateRecord:
    """One template from its template.toml, with every file it distributes."""

    name: str
    version: str
    description: str
    directory: PurePosixPath
    install_to: PurePosixPath
    files: tuple[TemplateFile, ...]
    includes: tuple[TemplateInclude, ...]
    after_install: str | None
    bundle: TemplateBundle = TemplateBundle()


@dataclass(frozen=True)
class IndexEntry:
    """One searchable item of any kind, as the index build sees it.

    ``(kind, canonical_id)`` is unique; ``canonical_id`` is what the kind's own
    commands accept. ``path`` is source-relative and for display.
    ``attributes`` holds the JSON-ready row fields only this kind has.
    """

    kind: str
    canonical_id: str
    path: str
    name: str
    description: str
    lexical_text: str
    attributes: Mapping[str, Any]

    def metadata(self) -> dict[str, Any]:
        """The index row fields copied as they are (everything but text and vector)."""

        return {
            "kind": self.kind,
            "canonicalId": self.canonical_id,
            "path": self.path,
            "name": self.name,
            "description": self.description,
            **self.attributes,
        }


@dataclass(frozen=True)
class SearchResult:
    """A ranked search result from a CLI index snapshot.

    ``tool`` (the AI tool a skill is for), ``plugin``, and ``status`` are set for
    skills only, ``agents`` for hooks only, ``install`` for tools only, and
    ``version``, ``install_to``, and ``bundle`` for templates only. ``method`` is how the
    whole search was ranked: ``hybrid`` (words and embeddings) or ``lexical`` (words only).
    """

    kind: str
    path: str
    canonical_id: str
    name: str
    description: str
    score: float
    snippet: str | None
    method: str
    tool: str | None = None
    plugin: str | None = None
    status: str | None = None
    agents: tuple[str, ...] | None = None
    install: str | None = None
    version: str | None = None
    install_to: str | None = None
    bundle: Mapping[str, Any] | None = None
    """None also for an index built before templates had bundles."""
