"""Platform-specific cache, state and config locations."""

from __future__ import annotations

import os
from pathlib import Path


from ..locations import project_root, pyproject_path


def _cache_home() -> Path:
    override = os.environ.get("SKILL_TOOLS_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data).expanduser().resolve() / "skill-tools"
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache:
        return Path(xdg_cache).expanduser().resolve() / "skill-tools"
    return Path.home() / ".cache" / "skill-tools"


def _state_home() -> Path:
    """skill-tools' state root: never the cache directory (clearing a cache must keep state)."""

    override = os.environ.get("SKILL_TOOLS_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data).expanduser().resolve() / "skill-tools"
    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state:
        return Path(xdg_state).expanduser().resolve() / "skill-tools"
    return Path.home().resolve() / ".local" / "state" / "skill-tools"


def global_state_dir() -> Path:
    """Manifest, journal, and backups for ``--global`` installs.

    Kept out of ``~/.skill-tools`` (the state of a project rooted at home) and
    out of the cache directory (clearing a cache must not orphan globally
    installed skills).
    """

    return _state_home() / "global"


def store_dir() -> Path:
    """Default store that link installs point at (``store.path`` overrides it).

    Beside ``global_state_dir()`` and out of the cache directory for the same
    reason: clearing a cache must not break every project's links.
    """

    return _state_home() / "store"


def projects_ledger_path() -> Path:
    """The per-machine ledger of managed scopes (project roots and ``global``).

    State, not cache: clearing a cache must keep the record of where skills went.
    """

    return _state_home() / "projects.json"


def events_path() -> Path:
    """Append-only JSON Lines record of skill and hook install/update/remove events."""

    return _state_home() / "events.jsonl"


def telemetry_dir() -> Path:
    """Records waiting to be sent, what was sent, and this machine's random install id."""

    return _state_home() / "telemetry"


def cloud_feedback_dir() -> Path:
    """Feedback fetched from the maintainer's table. State: `feedback resolve` writes into it."""

    return _state_home() / "feedback-cloud"


def default_index_path() -> Path:
    return _cache_home() / "skill-index.json"


def default_fb_path() -> Path:
    """Feedback root beside a checkout, or under the cache when no project file is shipped."""

    if pyproject_path() is not None:
        return project_root() / "fb"
    return _cache_home() / "fb"


def user_config_path() -> Path:
    if os.name == "nt":
        app_data = os.environ.get("APPDATA")
        if app_data:
            return Path(app_data).expanduser().resolve() / "skill-tools" / "skill-tools.yaml"
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config:
        return Path(xdg_config).expanduser().resolve() / "skill-tools" / "skill-tools.yaml"
    return Path.home() / ".config" / "skill-tools" / "skill-tools.yaml"
