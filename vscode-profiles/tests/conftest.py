from __future__ import annotations

import json
from pathlib import Path

import pytest


def write_code_dir(
    root: Path,
    profiles: list[dict[str, object]],
    settings: dict[str | None, str],
) -> None:
    storage = root / "User" / "globalStorage"
    storage.mkdir(parents=True)
    (storage / "storage.json").write_text(
        json.dumps({"userDataProfiles": profiles}),
        encoding="utf-8",
        newline="",
    )
    for location, text in settings.items():
        if location is None:
            path = root / "User" / "settings.json"
        else:
            path = root / "User" / "profiles" / Path(location) / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")


@pytest.fixture
def code_dir():
    return write_code_dir


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep backups out of the real home on every OS.

    ``user_cache_dir()`` reads %LOCALAPPDATA% on Windows, ``~/Library/Caches`` on
    macOS and ``$XDG_CACHE_HOME`` (else ``~/.cache``) on Linux. Tests that need
    the location take it from ``user_cache_dir()`` rather than assuming one.
    """

    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
