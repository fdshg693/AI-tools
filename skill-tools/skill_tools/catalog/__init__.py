"""Build a source-neutral skill catalog from the ai-tools.yaml SSOT."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ..install.policy import BundlePolicy, load_bundle_policy
from ..models import CatalogError, SkillBundle, SkillNeeds, SkillRecord, SourceError
from ..registry import registry_file
from ..repo_notes import NOTES_DIRECTORY, is_note_path, note_owner
from ..skill_md import FRONTMATTER
from ..source import CatalogSource, LocalSource, display_skill_path

_VALID_LAYOUTS = {"subdir", "direct"}
_KNOWN_STATUSES = {"draft", "experimental", "stable", "deprecated"}
_TOOL_DISPLAY_NAMES = {
    "claude-code": "Claude Code",
    "cline": "Cline",
    "codex": "Codex",
    "copilot": "GitHub Copilot",
    "cursor": "Cursor",
    "antigravity": "Antigravity",
}
_ID_PREFIXES = {
    "claude-code": "claude",
    "cline": "cline",
    "codex": "codex",
    "copilot": "copilot",
    "cursor": "cursor",
    "antigravity": "antigravity",
}


@dataclass(frozen=True)
class _RegistryEntry:
    source_id: str
    tool: str
    plugin: str
    root: PurePosixPath


def _safe_relative_path(value: object, label: str) -> PurePosixPath:
    if not isinstance(value, str) or not value:
        raise CatalogError(f"{label} must be a non-empty relative path")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "." in path.parts:
        raise CatalogError(f"{label} is unsafe: {value!r}")
    if "\\" in value or ":" in value:
        raise CatalogError(f"{label} is unsafe: {value!r}")
    return path


def _plugin_name(path: PurePosixPath, kind: object) -> str:
    base = path.name
    if kind == "workspace":
        return "workspace"
    return "meta" if base.startswith(".") else base


def _registry_id(prefix: str, path: PurePosixPath, plugin: str) -> str:
    if path.as_posix().startswith("."):
        return f"{prefix}-workspace"
    return plugin if plugin.startswith(f"{prefix}-") else f"{prefix}-{plugin}"


def _load_yaml(source: CatalogSource, path: PurePosixPath, label: str) -> Any:
    try:
        return yaml.safe_load(source.read_file(path))
    except yaml.YAMLError as exc:
        raise CatalogError(f"{label} is invalid YAML: {exc}") from exc


def _registry(source: CatalogSource) -> tuple[_RegistryEntry, ...]:
    config = _load_yaml(source, registry_file(source, "ai-tools.yaml"), "ai-tools.yaml")
    if not isinstance(config, dict) or not isinstance(config.get("tools"), dict):
        raise CatalogError("ai-tools.yaml must contain a tools mapping")

    entries: list[_RegistryEntry] = []
    roots: set[PurePosixPath] = set()
    for tool_key, tool in config["tools"].items():
        if not isinstance(tool_key, str) or not isinstance(tool, dict):
            raise CatalogError("each tools entry in ai-tools.yaml must be a mapping")
        prefix = _ID_PREFIXES.get(tool_key, tool_key)
        display_name = _TOOL_DISPLAY_NAMES.get(tool_key, tool_key)
        plugins = tool.get("plugins")
        if not isinstance(plugins, list):
            raise CatalogError(f"tools.{tool_key}.plugins must be a list")
        for index, plugin in enumerate(plugins):
            if not isinstance(plugin, dict):
                raise CatalogError(f"tools.{tool_key}.plugins[{index}] must be a mapping")
            path = _safe_relative_path(
                plugin.get("path"), f"tools.{tool_key}.plugins[{index}].path"
            )
            layout = plugin.get("skills_layout")
            if layout not in _VALID_LAYOUTS:
                raise CatalogError(
                    f"tools.{tool_key}.plugins[{index}].skills_layout must be one of "
                    f"{', '.join(sorted(_VALID_LAYOUTS))}"
                )
            root = path / "skills" if layout == "subdir" else path
            if root in roots:
                raise CatalogError(f"skill root is registered more than once: {root}")
            roots.add(root)
            plugin_name = _plugin_name(path, plugin.get("kind"))
            entries.append(
                _RegistryEntry(
                    source_id=_registry_id(prefix, path, plugin_name),
                    tool=display_name,
                    plugin=plugin_name,
                    root=root,
                )
            )
    return tuple(entries)


def _site_overrides(source: CatalogSource) -> tuple[set[str], set[str]]:
    try:
        data = _load_yaml(
            source, PurePosixPath("site/skills-site/site-overrides.yaml"), "site-overrides.yaml"
        )
    except SourceError:
        return set(), set()
    if data is None:
        return set(), set()
    if not isinstance(data, dict):
        raise CatalogError("site-overrides.yaml must contain a mapping")
    exclude = data.get("exclude", {})
    if not isinstance(exclude, dict):
        raise CatalogError("site-overrides.yaml.exclude must contain a mapping")
    source_ids = exclude.get("sources", [])
    skill_paths = exclude.get("skills", [])
    if not isinstance(source_ids, list) or not all(isinstance(value, str) for value in source_ids):
        raise CatalogError("site-overrides.yaml.exclude.sources must be a list of strings")
    if not isinstance(skill_paths, list) or not all(
        isinstance(value, str) for value in skill_paths
    ):
        raise CatalogError("site-overrides.yaml.exclude.skills must be a list of strings")
    return set(source_ids), set(skill_paths)


def _skill_version(meta: object) -> str | None:
    """``meta.version`` as a display string, or None when absent or unusable.

    A non-string, empty or multi-line value is treated as no version instead of
    an error: the version is only shown and recorded, so it must not make the
    whole catalog unusable the way a broken ``name`` does.
    """

    if not isinstance(meta, dict):
        return None
    raw = meta.get("version")
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value or any(char in value for char in "\t\r\n"):
        return None
    return value


def _names(meta: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """A comma-separated ``meta`` value; ``none`` and a non-string (like a bad version) are empty."""

    raw = meta.get(key)
    if not isinstance(raw, str):
        return ()
    names = (item.strip() for item in raw.split(","))
    return tuple(dict.fromkeys(name for name in names if name and name != "none"))


def _skill_needs(meta: object) -> SkillNeeds:
    if not isinstance(meta, dict):
        return SkillNeeds()
    return SkillNeeds(_names(meta, "needs_skills"), _names(meta, "needs_hooks"))


def _frontmatter(content: bytes, display_path: str) -> tuple[dict[str, Any], str]:
    """``(frontmatter, body)`` of a SKILL.md."""

    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CatalogError(f"{display_path}: SKILL.md is not UTF-8") from exc
    match = FRONTMATTER.match(text)
    if not match:
        raise CatalogError(f"{display_path}: YAML frontmatter is missing or incomplete")
    try:
        data = yaml.safe_load(match.group("body"))
    except yaml.YAMLError as exc:
        raise CatalogError(f"{display_path}: invalid YAML frontmatter: {exc}") from exc
    if not isinstance(data, dict):
        raise CatalogError(f"{display_path}: frontmatter must be a YAML mapping")
    return data, text[match.end() :]


def read_skill_header(content: bytes, display_path: str) -> tuple[str, SkillNeeds]:
    """``(name, needs)`` of an installed SKILL.md."""

    data, _ = _frontmatter(content, display_path)
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise CatalogError(f"{display_path}: frontmatter field 'name' must be a non-empty string")
    return name.strip(), _skill_needs(data.get("meta"))


def _parse_skill_document(
    content: bytes, display_path: str
) -> tuple[str, str, str, dict[str, Any], str]:
    """Return ``(name, description, status, meta, body)`` from a SKILL.md."""

    data, body = _frontmatter(content, display_path)
    name = data.get("name")
    description = data.get("description")
    if not isinstance(name, str) or not name.strip():
        raise CatalogError(f"{display_path}: frontmatter field 'name' must be a non-empty string")
    if not isinstance(description, str) or not description.strip():
        raise CatalogError(
            f"{display_path}: frontmatter field 'description' must be a non-empty string"
        )
    meta = data.get("meta")
    if meta is None:
        status = "unset"
    elif isinstance(meta, dict):
        raw_status = meta.get("status")
        status = (
            "unset"
            if raw_status is None or not str(raw_status).strip()
            else str(raw_status).strip()
        )
        status = status.lower() if status.lower() in _KNOWN_STATUSES else "unknown"
    else:
        raise CatalogError(f"{display_path}: frontmatter field 'meta' must be a mapping")
    return (
        name.strip(),
        description.strip(),
        status,
        meta or {},
        body,
    )


def _skill_entries(
    files: tuple[PurePosixPath, ...],
    registry: tuple[_RegistryEntry, ...],
    excluded_skills: set[str],
) -> dict[PurePosixPath, _RegistryEntry]:
    """Map each SKILL.md under a registered root to the entry that registers it.

    One in a skill's ``repo-notes/`` is a note, not a skill.
    """

    directories = {path.parent for path in files if path.name == "SKILL.md"}

    def is_note(path: PurePosixPath) -> bool:
        return any(
            parent.name == NOTES_DIRECTORY and parent.parent in directories
            for parent in path.parent.parents
        )

    skill_entries: dict[PurePosixPath, _RegistryEntry] = {}
    for entry in registry:
        for path in files:
            if path.name == "SKILL.md" and path.is_relative_to(entry.root):
                if path.as_posix() in excluded_skills or is_note(path):
                    continue
                if path in skill_entries:
                    raise CatalogError(f"skill is registered more than once: {path}")
                skill_entries[path] = entry
    return skill_entries


def _bundle_files(
    source: CatalogSource,
    files: tuple[PurePosixPath, ...],
    skill_dirs: set[PurePosixPath],
    policy: BundlePolicy,
) -> dict[PurePosixPath, list[PurePosixPath]]:
    """List each skill's bundle files: policy-kept listed files plus included local ones.

    A listed file belongs only to its nearest skill directory; paths in the
    result are relative to that directory.
    """

    files_by_skill: dict[PurePosixPath, list[PurePosixPath]] = {
        directory: [] for directory in skill_dirs
    }
    for path in files:
        owner = next((ancestor for ancestor in path.parents if ancestor in skill_dirs), None)
        if owner is None:
            continue
        relative = path.relative_to(owner)
        if policy.keep(relative):
            files_by_skill[owner].append(relative)

    if isinstance(source, LocalSource) and policy.include_lines:
        # Git hides ignored files from ``list_files``; an explicit include can
        # still restore them (``.env`` etc.) from the local checkout. With no
        # includes there is nothing to rescue, so the walk is skipped entirely.
        for skill_dir in skill_dirs:
            bundled = set(files_by_skill[skill_dir])
            candidates = dict.fromkeys(source.include_candidates(skill_dir, policy))
            files_by_skill[skill_dir].extend(path for path in candidates if path not in bundled)
    return files_by_skill


def _skill_record(
    source: CatalogSource,
    skill_path: PurePosixPath,
    entry: _RegistryEntry,
    files: list[PurePosixPath],
) -> SkillRecord:
    """Read one SKILL.md and combine it with its bundle files into a record."""

    skill_dir = skill_path.parent
    bundled_files = tuple(sorted(path for path in files if not is_note_path(path)))
    if PurePosixPath("SKILL.md") not in bundled_files:
        raise CatalogError(f"{skill_path} did not include its SKILL.md")
    name, description, status, meta, body = _parse_skill_document(
        source.read_file(skill_path), skill_path.as_posix()
    )
    bundle = SkillBundle(
        canonical_id=skill_path.as_posix(),
        name=skill_dir.name,
        directory=skill_dir,
        files=bundled_files,
        version=_skill_version(meta),
        notes=tuple(sorted(path for path in files if note_owner(path) is not None)),
    )
    return SkillRecord(
        bundle=bundle,
        name=name,
        description=description,
        body=body,
        status=status,
        tool=entry.tool,
        plugin=entry.plugin,
        needs=_skill_needs(meta),
        related_skills=_names(meta, "requires_skills"),
        repo_tools=_names(meta, "requires_repo_tools"),
    )


def discover_catalog(source: CatalogSource) -> tuple[SkillRecord, ...]:
    """Discover registered skills and their deployable bundle files."""

    registry = _registry(source)
    excluded_sources, excluded_skills = _site_overrides(source)
    active = tuple(entry for entry in registry if entry.source_id not in excluded_sources)
    roots = tuple(entry.root for entry in active)
    policy = load_bundle_policy(source)
    files = tuple(sorted(source.list_files(roots)))
    skill_entries = _skill_entries(files, active, excluded_skills)
    files_by_skill = _bundle_files(source, files, {path.parent for path in skill_entries}, policy)
    return tuple(
        _skill_record(
            source, skill_path, skill_entries[skill_path], files_by_skill[skill_path.parent]
        )
        for skill_path in sorted(skill_entries)
    )


def discover_bundles(source: CatalogSource) -> tuple[SkillBundle, ...]:
    """Compatibility view containing only install bundle data."""

    return tuple(record.bundle for record in discover_catalog(source))


def _record_by_display_path(
    records: Iterable[SkillRecord], selector: str, descriptor: Mapping[str, str]
) -> SkillRecord | None:
    displayed = {display_skill_path(record.canonical_id, descriptor): record for record in records}
    record = displayed.get(selector)
    if record is not None:
        return record
    if descriptor.get("type") != "local":
        return None
    try:
        normalized = str(Path(selector).expanduser().resolve())
    except (OSError, RuntimeError, ValueError):
        return None
    return displayed.get(normalized)


def _unregistered_skill_path(source: CatalogSource, selector: str) -> str | None:
    """The canonical path of a SKILL.md the selector names but ai-tools.yaml does not register.

    Only path selectors are checked (a canonical ID, or a local absolute path);
    a bare name is not searched for outside the registered roots, which would
    mean walking the whole source and guessing between same-named files.
    """

    candidate: PurePosixPath | None = None
    if isinstance(source, LocalSource):
        path = Path(selector).expanduser()
        if path.is_absolute():
            try:
                candidate = PurePosixPath(path.resolve().relative_to(source.root).as_posix())
            except (OSError, RuntimeError, ValueError):
                return None
    if candidate is None and "\\" not in selector and ":" not in selector:
        candidate = PurePosixPath(selector)
    if (
        candidate is None
        or candidate.name != "SKILL.md"
        or candidate.is_absolute()
        or {".", ".."} & set(candidate.parts)
    ):
        return None
    try:
        listed = source.list_files((candidate.parent,))
    except SourceError:
        return None
    return candidate.as_posix() if candidate in listed else None


def select_records(
    records: Iterable[SkillRecord],
    selectors: Iterable[str],
    *,
    source_descriptor: Mapping[str, str] | None = None,
    source: CatalogSource | None = None,
) -> tuple[SkillRecord, ...]:
    """Resolve canonical IDs, display paths, or a unique frontmatter / directory skill name.

    With ``source``, a path selector naming an existing but unregistered
    SKILL.md gets an error saying so instead of a bare ``skill not found``.
    """

    catalog = tuple(records)
    records_by_id = {record.canonical_id: record for record in catalog}
    selected: list[SkillRecord] = []
    for selector in selectors:
        record = records_by_id.get(selector)
        if record is None and source_descriptor is not None:
            record = _record_by_display_path(catalog, selector, source_descriptor)
        if record is None:
            matches = [item for item in records_by_id.values() if item.name == selector]
            if not matches:
                matches = [item for item in records_by_id.values() if item.bundle.name == selector]
            if not matches:
                unregistered = (
                    _unregistered_skill_path(source, selector) if source is not None else None
                )
                if unregistered is not None:
                    raise CatalogError(
                        f"skill not found: {selector} ({unregistered} exists in the source but "
                        "is not registered in ai-tools.yaml, so skill-tools does not handle it)"
                    )
                raise CatalogError(f"skill not found: {selector}")
            if len(matches) > 1:
                options = ", ".join(
                    sorted(
                        display_skill_path(item.canonical_id, source_descriptor) for item in matches
                    )
                )
                raise CatalogError(
                    f"skill name {selector!r} is ambiguous; use one of these paths: {options}"
                )
            record = matches[0]
        if record not in selected:
            selected.append(record)
    return tuple(selected)
