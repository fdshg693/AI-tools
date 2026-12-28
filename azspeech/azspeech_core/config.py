"""Layered settings for azspeech (see README "設定" and maintenance/docs/tool-conventions.md).

Resolution, highest precedence first, decided per key:

1. Process environment variables (``AZURE_SPEECH_*`` / ``AZSPEECH_*``), even when empty.
2. Project config ``.azspeech.toml``, searched from the cwd up to the git root
   (inclusive; outside a git repo only the cwd). The nearest file wins.
3. Global config ``<config home>/config.toml`` (``$AZSPEECH_CONFIG_HOME``, else
   ``$XDG_CONFIG_HOME/azspeech``, else ``~/.config/azspeech``).
4. Built-in defaults.

``key`` is accepted only from the environment or the global config: a project file
may be committed, so a key there is an error rather than silently ignored.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

KEY_ENV = "AZURE_SPEECH_KEY"
REGION_ENV = "AZURE_SPEECH_REGION"
ENDPOINT_ENV = "AZURE_SPEECH_ENDPOINT"
OUTPUT_DIR_ENV = "AZSPEECH_OUTPUT_DIR"
CONFIG_HOME_ENV = "AZSPEECH_CONFIG_HOME"

PROJECT_CONFIG_NAME = ".azspeech.toml"
GLOBAL_CONFIG_NAME = "config.toml"
DEFAULT_OUTPUT_DIR = "temp/azspeech"

# config-file key -> env var. Every value is a TOML string.
SETTINGS: dict[str, str] = {
    "key": KEY_ENV,
    "region": REGION_ENV,
    "endpoint": ENDPOINT_ENV,
    "output_dir": OUTPUT_DIR_ENV,
}
SECRET_SETTINGS = frozenset({"key"})


class ConfigError(ValueError):
    """A setting is missing, or a config file cannot be used."""


@dataclass(frozen=True)
class ConfigFile:
    path: Path
    scope: str  # "project" | "global"
    values: dict[str, Any]


@dataclass(frozen=True)
class ResolvedSetting:
    value: str | None
    source: str  # "env:<NAME>" | absolute config-file path | "default"
    base_dir: Path | None  # set only for project files (relative paths resolve there)


def global_config_path() -> Path:
    override = os.getenv(CONFIG_HOME_ENV, "").strip()
    if override:
        return Path(override).expanduser() / GLOBAL_CONFIG_NAME
    xdg = os.getenv("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "azspeech" / GLOBAL_CONFIG_NAME


def find_git_root(start: Path | None = None) -> Path | None:
    """Nearest ancestor (inclusive) holding ``.git`` (a dir, or a file for worktrees)."""
    current = (start or Path.cwd()).resolve()
    for directory in (current, *current.parents):
        if (directory / ".git").exists():
            return directory
    return None


def project_config_paths(cwd: Path | None = None) -> list[Path]:
    """Existing ``.azspeech.toml`` files from the cwd up to the git root, nearest first."""
    current = (cwd or Path.cwd()).resolve()
    git_root = find_git_root(current)
    directories = [current]
    if git_root is not None:
        chain = [current, *current.parents]
        directories = chain[: chain.index(git_root) + 1]
    return [d / PROJECT_CONFIG_NAME for d in directories if (d / PROJECT_CONFIG_NAME).is_file()]


def _read_config(path: Path, scope: str) -> ConfigFile:
    try:
        values = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"設定ファイル {path} を読めません: {exc}") from exc
    for key, value in values.items():
        if key not in SETTINGS:
            allowed = ", ".join(SETTINGS)
            raise ConfigError(f"設定ファイル {path} の未知のキー {key!r}（使えるキー: {allowed}）")
        if scope == "project" and key in SECRET_SETTINGS:
            raise ConfigError(
                f"設定ファイル {path} に {key!r} は書けません（コミットされうるため）。"
                f"環境変数 {SETTINGS[key]} かグローバル設定 {global_config_path()} に置いてください。"
            )
        if not isinstance(value, str):
            raise ConfigError(
                f"設定ファイル {path} の {key!r} は文字列である必要があります"
                f"（実際: {type(value).__name__}）"
            )
    return ConfigFile(path=path.resolve(), scope=scope, values=values)


def load_config_files(cwd: Path | None = None) -> list[ConfigFile]:
    """Every config file in reach, in precedence order (nearest project -> global)."""
    files = [_read_config(p, "project") for p in project_config_paths(cwd)]
    global_path = global_config_path()
    if global_path.is_file():
        files.append(_read_config(global_path, "global"))
    return files


def resolve_setting(
    key: str, cwd: Path | None = None, files: list[ConfigFile] | None = None
) -> ResolvedSetting:
    env_name = SETTINGS[key]
    if env_name in os.environ:
        return ResolvedSetting(os.environ[env_name], f"env:{env_name}", None)
    for config in files if files is not None else load_config_files(cwd):
        if key in config.values:
            base_dir = config.path.parent if config.scope == "project" else None
            return ResolvedSetting(config.values[key], str(config.path), base_dir)
    return ResolvedSetting(None, "default", None)


def anchor_path(path: Path, base_dir: Path | None, cwd: Path | None = None) -> Path:
    """Absolute/``~`` paths as-is; others against ``base_dir``, else the git root, else cwd."""
    path = path.expanduser()
    if path.is_absolute():
        return path
    here = (cwd or Path.cwd()).resolve()
    return (base_dir or find_git_root(here) or here) / path


@dataclass(frozen=True)
class Settings:
    key: str
    region: str
    endpoint: str | None
    output_dir: Path


def _missing_message(key: str, files: list[ConfigFile]) -> str:
    env_name = SETTINGS[key]
    env_state = "未設定" if env_name not in os.environ else "空で設定されている"
    lines = [
        f"{env_name}（設定キー {key}）が解決できません。",
        f"環境変数 {env_name} は{env_state}です。",
    ]
    global_path = global_config_path()
    if key not in SECRET_SETTINGS:
        projects = [f for f in files if f.scope == "project"]
        if projects:
            lines.extend(
                f"プロジェクト設定 {f.path} はありますが、{key} が無いか空です。" for f in projects
            )
        else:
            lines.append(
                f"プロジェクト設定 {PROJECT_CONFIG_NAME} は cwd から git ルートまでにありません。"
            )
    if not global_path.is_file():
        lines.append(f"グローバル設定 {global_path} がありません。")
    else:
        lines.append(f"グローバル設定 {global_path} はありますが、{key} が無いか空です。")
    if key in SECRET_SETTINGS:
        lines.append(f"（プロジェクト設定 {PROJECT_CONFIG_NAME} からは {key} を読みません）")
    lines.append(
        "Speech リソースを作ってあれば、infra/azure-speech で `just set-cli-key` を実行すると"
        "グローバル設定に key・region・endpoint が書かれます。"
    )
    return "\n".join(lines)


def load_settings(cwd: Path | None = None) -> Settings:
    """Resolve everything the API commands need. Raises ``ConfigError`` with diagnostics."""
    files = load_config_files(cwd)
    values: dict[str, str] = {}
    for name in ("key", "region"):
        raw = resolve_setting(name, cwd, files).value
        value = raw.strip() if isinstance(raw, str) else ""
        if not value:
            raise ConfigError(_missing_message(name, files))
        values[name] = value
    endpoint = (resolve_setting("endpoint", cwd, files).value or "").strip().rstrip("/") or None
    out = resolve_setting("output_dir", cwd, files)
    raw_out = (out.value or "").strip()
    output_dir = (
        anchor_path(Path(raw_out), out.base_dir, cwd)
        if raw_out
        else anchor_path(Path(DEFAULT_OUTPUT_DIR), None, cwd)
    )
    return Settings(
        key=values["key"], region=values["region"].lower(), endpoint=endpoint, output_dir=output_dir
    )


def describe(cwd: Path | None = None) -> list[str]:
    """Lines for ``azspeech config``: files read and where each value came from (no secrets)."""
    here = (cwd or Path.cwd()).resolve()
    files = load_config_files(here)
    git_root = find_git_root(here)
    lines = [
        f"cwd:        {here}",
        f"git root:   {git_root or '(git 管理外)'}",
        "設定ファイル（優先順）:",
    ]
    lines += [f"  [{f.scope}] {f.path}" for f in files] or ["  (なし)"]
    lines.append(f"  グローバル設定の場所: {global_config_path()}")
    lines.append("設定値:")
    for key in SETTINGS:
        resolved = resolve_setting(key, here, files)
        if key in SECRET_SETTINGS:
            shown = "(設定あり、値は表示しない)" if (resolved.value or "").strip() else "(未設定)"
        elif key == "output_dir":
            raw = (resolved.value or "").strip()
            shown = str(
                anchor_path(
                    Path(raw or DEFAULT_OUTPUT_DIR), resolved.base_dir if raw else None, here
                )
            )
        else:
            shown = resolved.value if (resolved.value or "").strip() else "(未設定)"
        lines.append(f"  {key:<11} {shown}  <- {resolved.source}")
    return lines
