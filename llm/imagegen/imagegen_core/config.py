"""Layered settings for imagegen (see README "設定" and maintenance/docs/tool-conventions.md).

Resolution, highest precedence first, decided per key:

1. Process environment variables (``OPENAI_API_KEY`` / ``GEMINI_API_KEY`` / ``IMAGEGEN_*``),
   even when empty.
2. Project config ``.imagegen.toml``, searched from the cwd up to the git root
   (inclusive; outside a git repo only the cwd). The nearest file wins.
3. Global config ``<config home>/config.toml`` (``$IMAGEGEN_CONFIG_HOME``, else
   ``$XDG_CONFIG_HOME/imagegen``, else ``~/.config/imagegen``).
4. Built-in defaults.

API keys are accepted only from the environment or the global config: a project file
may be committed, so a key there is an error rather than silently ignored.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CONFIG_HOME_ENV = "IMAGEGEN_CONFIG_HOME"
PROJECT_CONFIG_NAME = ".imagegen.toml"
GLOBAL_CONFIG_NAME = "config.toml"
DEFAULT_OUTPUT_DIR = "temp/imagegen"

# config-file key -> env var. Every value is a TOML string.
SETTINGS: dict[str, str] = {
    "openai_api_key": "OPENAI_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "provider": "IMAGEGEN_PROVIDER",
    "openai_model": "IMAGEGEN_OPENAI_MODEL",
    "gemini_model": "IMAGEGEN_GEMINI_MODEL",
    "quality": "IMAGEGEN_QUALITY",
    "output_dir": "IMAGEGEN_OUTPUT_DIR",
    "max_cost": "IMAGEGEN_MAX_COST",
    "preview_size": "IMAGEGEN_PREVIEW_SIZE",
    "token_tier": "IMAGEGEN_TOKEN_TIER",
}
SECRET_SETTINGS = frozenset({"openai_api_key", "gemini_api_key"})
KEY_SETTING_BY_PROVIDER = {"openai": "openai_api_key", "gemini": "gemini_api_key"}
PROVIDERS = ("openai", "gemini")

DEFAULTS: dict[str, str] = {
    "provider": "openai",
    "openai_model": "gpt-image-2.5-flare",
    "gemini_model": "gemini-nano-banana-2.1",
    "quality": "medium",
    "preview_size": "768",
    "token_tier": "high",
}
TOKEN_TIERS = ("high", "standard")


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
    return base / "imagegen" / GLOBAL_CONFIG_NAME


def find_git_root(start: Path | None = None) -> Path | None:
    """Nearest ancestor (inclusive) holding ``.git`` (a dir, or a file for worktrees)."""
    current = (start or Path.cwd()).resolve()
    for directory in (current, *current.parents):
        if (directory / ".git").exists():
            return directory
    return None


def project_config_paths(cwd: Path | None = None) -> list[Path]:
    """Existing ``.imagegen.toml`` files from the cwd up to the git root, nearest first."""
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
    except (OSError, tomllib.TOMLDecodeError) as exc:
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
    return ResolvedSetting(DEFAULTS.get(key), "default", None)


def anchor_path(path: Path, base_dir: Path | None, cwd: Path | None = None) -> Path:
    """Absolute/``~`` paths as-is; others against ``base_dir``, else the git root, else cwd."""
    path = path.expanduser()
    if path.is_absolute():
        return path
    here = (cwd or Path.cwd()).resolve()
    return (base_dir or find_git_root(here) or here) / path


@dataclass(frozen=True)
class Settings:
    provider: str
    openai_model: str
    gemini_model: str
    quality: str
    output_dir: Path
    max_cost: float | None
    files: tuple[ConfigFile, ...]
    preview_size: int = 768
    token_tier: str = "high"

    def model_for(self, provider: str) -> str:
        return self.openai_model if provider == "openai" else self.gemini_model


def _missing_message(key: str, files: list[ConfigFile]) -> str:
    env_name = SETTINGS[key]
    env_state = "未設定" if env_name not in os.environ else "空で設定されている"
    lines = [
        f"{env_name}（設定キー {key}）が解決できません。",
        f"環境変数 {env_name} は{env_state}です。",
    ]
    global_path = global_config_path()
    if not global_path.is_file():
        lines.append(f"グローバル設定 {global_path} がありません。")
    else:
        lines.append(f"グローバル設定 {global_path} はありますが、{key} が無いか空です。")
    lines.append(f"（プロジェクト設定 {PROJECT_CONFIG_NAME} からは {key} を読みません）")
    lines.append(
        f'グローバル設定に {key} = "..." を書くか、環境変数 {env_name} を設定してください'
        "（見本は tools/llm/imagegen/config.example.toml）。"
    )
    return "\n".join(lines)


def _clean(value: str | None) -> str:
    return value.strip() if isinstance(value, str) else ""


def load_settings(cwd: Path | None = None) -> Settings:
    """Resolve everything except API keys (those are read per provider by ``api_key``)."""
    files = load_config_files(cwd)

    def get(key: str) -> ResolvedSetting:
        return resolve_setting(key, cwd, files)

    provider = _clean(get("provider").value).lower() or DEFAULTS["provider"]
    if provider not in PROVIDERS:
        raise ConfigError(
            f"provider {provider!r}（{get('provider').source}）は使えません。"
            f"使える値: {', '.join(PROVIDERS)}"
        )
    out = get("output_dir")
    raw_out = _clean(out.value)
    output_dir = (
        anchor_path(Path(raw_out), out.base_dir, cwd)
        if raw_out
        else anchor_path(Path(DEFAULT_OUTPUT_DIR), None, cwd)
    )
    raw_cost = _clean(get("max_cost").value)
    max_cost: float | None = None
    if raw_cost:
        try:
            max_cost = float(raw_cost)
        except ValueError as exc:
            raise ConfigError(
                f"max_cost {raw_cost!r}（{get('max_cost').source}）は数値（USD）で書いてください"
            ) from exc
    raw_preview = _clean(get("preview_size").value) or DEFAULTS["preview_size"]
    try:
        preview_size = int(raw_preview)
    except ValueError as exc:
        raise ConfigError(
            f"preview_size {raw_preview!r}（{get('preview_size').source}）は整数（px）で書いてください"
        ) from exc
    if preview_size < 16:
        raise ConfigError(f"preview_size は 16 以上にしてください（{get('preview_size').source}）")
    token_tier = _clean(get("token_tier").value).lower() or DEFAULTS["token_tier"]
    if token_tier not in TOKEN_TIERS:
        raise ConfigError(
            f"token_tier {token_tier!r}（{get('token_tier').source}）は使えません。"
            f"使える値: {', '.join(TOKEN_TIERS)}"
        )
    return Settings(
        preview_size=preview_size,
        token_tier=token_tier,
        provider=provider,
        openai_model=_clean(get("openai_model").value) or DEFAULTS["openai_model"],
        gemini_model=_clean(get("gemini_model").value) or DEFAULTS["gemini_model"],
        quality=_clean(get("quality").value) or DEFAULTS["quality"],
        output_dir=output_dir,
        max_cost=max_cost,
        files=tuple(files),
    )


def api_key(provider: str, settings: Settings, cwd: Path | None = None) -> str:
    key = KEY_SETTING_BY_PROVIDER[provider]
    files = list(settings.files)
    value = _clean(resolve_setting(key, cwd, files).value)
    if not value:
        raise ConfigError(_missing_message(key, files))
    return value


def describe(cwd: Path | None = None) -> list[str]:
    """Lines for ``imagegen config``: files read and where each value came from (no secrets)."""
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
            shown = "(設定あり、値は表示しない)" if _clean(resolved.value) else "(未設定)"
        elif key == "output_dir":
            raw = _clean(resolved.value)
            shown = str(
                anchor_path(
                    Path(raw or DEFAULT_OUTPUT_DIR), resolved.base_dir if raw else None, here
                )
            )
        else:
            shown = resolved.value if _clean(resolved.value) else "(未設定)"
        lines.append(f"  {key:<15} {shown}  <- {resolved.source}")
    return lines
