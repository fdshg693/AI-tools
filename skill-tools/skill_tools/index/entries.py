"""Turn the skill, hook, tool, and template catalogs into the common entries the index stores."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath

from ..catalog import discover_catalog
from ..hooks.catalog import filter_hooks, load_hook_catalog
from ..models import CatalogError, HookRecord, IndexEntry, SkillRecord, SourceError, TemplateRecord
from ..registry import registry_file
from ..repo_tools.descriptions import resolve_description
from ..repo_tools.load import REPO_TOOLS_FILENAME, RepoTool, load_repo_tools
from ..source import CatalogSource
from ..templates.catalog import bundle_payload, load_template_catalog

KIND_SKILL = "skill"
KIND_HOOK = "hook"
KIND_TOOL = "tool"
KIND_TEMPLATE = "template"
ENTRY_KINDS = (KIND_SKILL, KIND_HOOK, KIND_TOOL, KIND_TEMPLATE)


@dataclass(frozen=True)
class SkippedKind:
    """A kind left out of the index because its catalog could not be read."""

    kind: str
    reason: str


def skill_entries(records: Iterable[SkillRecord]) -> tuple[IndexEntry, ...]:
    return tuple(
        IndexEntry(
            kind=KIND_SKILL,
            canonical_id=record.canonical_id,
            path=record.canonical_id,
            name=record.name,
            description=record.description,
            lexical_text=record.body,
            attributes={
                "tool": record.tool,
                "plugin": record.plugin,
                "status": {"key": record.status},
                "files": [path.as_posix() for path in record.files],
            },
        )
        for record in records
    )


def _hook_path(hook: HookRecord) -> str:
    # ``main`` is where the file is installed; display where it lives in the source.
    first = hook.agents[0]
    return next(
        item.source_path.as_posix() for item in first.files if item.install_path == first.main
    )


def hook_entries(hooks: Iterable[HookRecord]) -> tuple[IndexEntry, ...]:
    entries = []
    for hook in hooks:
        agents = [item.agent for item in hook.agents]
        entries.append(
            IndexEntry(
                kind=KIND_HOOK,
                canonical_id=hook.id,
                path=_hook_path(hook),
                name=hook.id,
                description=hook.description,
                lexical_text="\n".join(
                    [hook.id, hook.description, " ".join(agents), " ".join(hook.requires_tools)]
                ).strip(),
                attributes={"agents": agents, "requiresTools": list(hook.requires_tools)},
            )
        )
    return tuple(entries)


def _read_readme(directory: PurePosixPath, source: CatalogSource) -> str:
    path = directory / "README.md"
    if not source.list_files((path,)):
        return ""
    try:
        return source.read_file(path).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CatalogError(f"{path.as_posix()} is not valid UTF-8: {exc}") from exc


def tool_entries(tools: Iterable[RepoTool], source: CatalogSource) -> tuple[IndexEntry, ...]:
    entries = []
    for tool in tools:
        description = resolve_description(tool, source)
        entries.append(
            IndexEntry(
                kind=KIND_TOOL,
                canonical_id=tool.key,
                path=tool.path.as_posix(),
                name=tool.key,
                description=description,
                lexical_text="\n".join(
                    part
                    for part in (tool.key, description, _read_readme(tool.path, source))
                    if part
                ),
                attributes={"install": tool.install},
            )
        )
    return tuple(entries)


def template_entries(
    templates: Iterable[TemplateRecord], source: CatalogSource
) -> tuple[IndexEntry, ...]:
    entries = []
    for template in templates:
        readme = _read_readme(template.directory, source)
        entries.append(
            IndexEntry(
                kind=KIND_TEMPLATE,
                canonical_id=template.name,
                path=template.directory.as_posix(),
                name=template.name,
                description=template.description,
                lexical_text="\n".join(
                    part for part in (template.name, template.description, readme) if part
                ),
                attributes={
                    "version": template.version,
                    "installTo": template.install_to.as_posix(),
                    "bundle": bundle_payload(template.bundle),
                },
            )
        )
    return tuple(entries)


def _load_hooks(source: CatalogSource) -> tuple[IndexEntry, ...]:
    return hook_entries(filter_hooks(load_hook_catalog(source)))


def _load_tools(source: CatalogSource) -> tuple[IndexEntry, ...]:
    # A source without repo-tools.yaml has no tools; load_repo_tools treats it as an error.
    if not source.list_files((registry_file(source, REPO_TOOLS_FILENAME),)):
        return ()
    return tool_entries(load_repo_tools(source), source)


def _load_templates(source: CatalogSource) -> tuple[IndexEntry, ...]:
    return template_entries(load_template_catalog(source), source)


def _load_skills(source: CatalogSource) -> tuple[IndexEntry, ...]:
    return skill_entries(discover_catalog(source))


_LOADERS: dict[str, Callable[[CatalogSource], tuple[IndexEntry, ...]]] = {
    KIND_SKILL: _load_skills,
    KIND_HOOK: _load_hooks,
    KIND_TOOL: _load_tools,
    KIND_TEMPLATE: _load_templates,
}


def load_kind_entries(source: CatalogSource, kind: str) -> tuple[IndexEntry, ...]:
    """Read one kind's current catalog, exactly as the index build does."""

    return _LOADERS[kind](source)


def collect_entries(
    source: CatalogSource,
) -> tuple[tuple[IndexEntry, ...], tuple[SkippedKind, ...]]:
    """Read every catalog of ``source``; returns the entries and the kinds skipped.

    A broken skill catalog raises as before. Hooks, tools, and templates live
    in submodules, so a clone with some of them uninitialized cannot read those
    catalogs: such a kind is skipped instead of stopping the skill index.
    """

    entries: list[IndexEntry] = []
    skipped: list[SkippedKind] = []
    for kind in ENTRY_KINDS:
        try:
            entries.extend(load_kind_entries(source, kind))
        except (CatalogError, SourceError) as exc:
            if kind == KIND_SKILL:
                raise
            skipped.append(SkippedKind(kind, str(exc)))
    return tuple(entries), tuple(skipped)
