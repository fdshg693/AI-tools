"""Read what a skill declares it needs in its ``SKILL.md`` metadata."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

import yaml

from ..models import CatalogError
from ..repo_tools.load import RepoTool
from ..skill_md import FRONTMATTER
from ..source import CatalogSource


def _metadata(source: CatalogSource, canonical_id: str) -> Mapping[str, Any]:
    try:
        raw = source.read_file(PurePosixPath(canonical_id)).decode("utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise CatalogError(f"{canonical_id}: could not read skill metadata: {exc}") from exc
    match = FRONTMATTER.match(raw)
    if match is None:
        raise CatalogError(f"{canonical_id}: YAML frontmatter is missing or incomplete")
    try:
        data = yaml.safe_load(match.group("body"))
    except yaml.YAMLError as exc:
        raise CatalogError(f"{canonical_id}: invalid YAML frontmatter: {exc}") from exc
    if isinstance(data, dict):
        meta = data.get("meta")
        if meta is None:
            return {}  # no ``meta``, or ``meta:`` without a value, as in the catalog
        if isinstance(meta, dict):
            return meta
    raise CatalogError(f"{canonical_id}: frontmatter metadata must be a mapping")


def _csv_metadata(meta: Mapping[str, Any], key: str, canonical_id: str) -> tuple[str, ...]:
    value = meta.get(key, "none")
    if value is None or value == "none":
        return ()
    if not isinstance(value, str):
        raise CatalogError(f"{canonical_id}: meta.{key} must be a string")
    return tuple(
        item.strip() for item in value.split(",") if item.strip() and item.strip() != "none"
    )


def skill_requirements(
    source: CatalogSource, canonical_id: str, tools: Sequence[RepoTool]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(registered tool keys, variable names)`` a skill declares in its ``meta``."""

    meta = _metadata(source, canonical_id)
    identity = {tool.key: tool.key for tool in tools}
    identity.update({tool.path.as_posix(): tool.key for tool in tools})
    required = _csv_metadata(meta, "requires_repo_tools", canonical_id)
    keys = dict.fromkeys(identity[item] for item in required if item in identity)
    return tuple(keys), _csv_metadata(meta, "requires_env", canonical_id)
