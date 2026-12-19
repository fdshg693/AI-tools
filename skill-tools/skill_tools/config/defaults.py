"""The embedded defaults and the global config file that spells them out."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from ..models import ConfigError
from .model import (
    DEFAULT_GITHUB_OWNER,
    DEFAULT_GITHUB_REPOSITORY,
    DEFAULT_GITHUB_REF,
    DEFAULT_INSTALL_MODE,
    DEFAULT_SELF_SKILL,
)
from .paths import default_fb_path, default_index_path, store_dir, user_config_path


def _embedded_default_data() -> dict[str, Any]:
    """Return the explicit defaults used when no config layer is available."""
    return {
        "source": {
            "type": "github",
            "owner": DEFAULT_GITHUB_OWNER,
            "repository": DEFAULT_GITHUB_REPOSITORY,
            "ref": DEFAULT_GITHUB_REF,
        },
        "index": {"path": str(default_index_path())},
        "fb": {"path": str(default_fb_path())},
        "install_mode": DEFAULT_INSTALL_MODE,
        "store": {"path": str(store_dir())},
        "self_skill": DEFAULT_SELF_SKILL,
        "skills": {},
        "projects": {"record": True},
    }


def default_config_text() -> str:
    """Return the user-facing config file containing all default values."""
    return yaml.safe_dump(
        _embedded_default_data(),
        sort_keys=False,
        allow_unicode=True,
    )


def initialize_user_config(
    path: Path | None = None,
    *,
    force: bool = False,
) -> tuple[Path, bool]:
    """Create the global config file if it does not exist.

    Returns the path and whether a file was created. This is intentionally an
    explicit operation because package installers do not reliably run Python
    post-install hooks for wheel-based installs.
    """
    target = (path or user_config_path()).expanduser().resolve()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and not force:
            return target, False
        target.write_text(default_config_text(), encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"could not create global config {target}: {exc}") from exc
    return target, True
