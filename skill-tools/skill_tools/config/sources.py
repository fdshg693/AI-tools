"""Building the configured source and applying CLI source/index overrides."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path


from ..models import SourceError
from ..source import GitHubSource, LocalSource
from .model import (
    DEFAULT_GITHUB_OWNER,
    DEFAULT_GITHUB_REF,
    DEFAULT_GITHUB_REPOSITORY,
    IndexConfig,
    SkillToolsConfig,
    SourceConfig,
)


def create_source(config: SkillToolsConfig):
    """Instantiate the configured source; GitHub is resolved only for builds."""

    if config.source.type == "local":
        assert config.source.path is not None
        return LocalSource(config.source.path)
    return GitHubSource(config.source.owner, config.source.repository, config.source.ref)


def source_identity(config: SkillToolsConfig) -> dict[str, str]:
    """Return the configured source identity without resolving a GitHub commit."""

    if config.source.type == "local":
        assert config.source.path is not None
        return {"type": "local", "path": str(config.source.path)}
    return {
        "type": "github",
        "owner": config.source.owner,
        "repository": config.source.repository,
        "ref": config.source.ref,
    }


def apply_cli_overrides(
    config: SkillToolsConfig,
    *,
    source_type: str | None = None,
    repo: Path | None = None,
    github_owner: str | None = None,
    github_repository: str | None = None,
    github_ref: str | None = None,
    index_path: Path | None = None,
    cwd: Path | None = None,
) -> SkillToolsConfig:
    """Apply optional CLI overrides without inferring a source from CWD."""

    working_directory = (cwd or Path.cwd()).resolve()
    effective_type = source_type or config.source.type
    github_overrides = (github_owner, github_repository, github_ref)
    if source_type == "local" and repo is None:
        raise SourceError("--repo is required with --source local")
    if repo is not None and effective_type != "local":
        raise SourceError("--repo can only be used with --source local")

    source = config.source
    if effective_type == "local" and (source_type == "local" or repo is not None):
        assert repo is not None
        source = SourceConfig(type="local", path=Path(repo).expanduser().resolve())
    elif source_type == "github" or (
        effective_type == "github" and any(value is not None for value in github_overrides)
    ):
        current_github = config.source.type == "github"
        source = SourceConfig(
            type="github",
            owner=github_owner or (config.source.owner if current_github else DEFAULT_GITHUB_OWNER),
            repository=github_repository
            or (config.source.repository if current_github else DEFAULT_GITHUB_REPOSITORY),
            ref=github_ref or (config.source.ref if current_github else DEFAULT_GITHUB_REF),
        )

    updated = replace(config, source=source)
    if index_path is None:
        return updated
    resolved_index = Path(index_path).expanduser()
    if not resolved_index.is_absolute():
        resolved_index = working_directory / resolved_index
    return replace(updated, index=IndexConfig(resolved_index.resolve()))
