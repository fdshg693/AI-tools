"""Locate a source's SSOT yaml files (``ai-tools.yaml``, ``repo-tools.yaml`` ...).

The source repository keeps them under ``registry/``. Paths written inside these
files are repository-root relative.
"""

from __future__ import annotations

from pathlib import PurePosixPath

from .source import CatalogSource

REGISTRY_DIR = PurePosixPath("registry")


def registry_file(source: CatalogSource, filename: str) -> PurePosixPath:
    """Return ``registry/<filename>``, whether or not the source has it."""

    return REGISTRY_DIR / filename
