"""Settings: environment variables, then one global file. Nothing inside a repository is read.

``url`` and ``token`` are only used as a pair from the same source. Otherwise an environment
variable set by whatever repository is open could send the token of this device elsewhere.
The receiving hook follows the same rules (see README "フックとそろえている規則").
"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

KEYS = {
    "device": "AGENT_MAILBOX_DEVICE",
    "url": "AGENT_MAILBOX_URL",
    "token": "AGENT_MAILBOX_TOKEN",
}
CONFIG_HOME_ENV = "AGENT_MAILBOX_CONFIG_HOME"
ENVIRONMENT = "environment"

_DEVICE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_TOKEN = re.compile(r"([a-z0-9][a-z0-9-]{0,39})\.[A-Za-z0-9_-]{43}")
_NETLOC = re.compile(r"[A-Za-z0-9.-]+(:[0-9]{1,5})?")


class ConfigError(Exception):
    """A setting is missing or unusable. The message never contains the token."""


@dataclass(frozen=True)
class Settings:
    device: str
    url: str
    token: str = field(repr=False)


def config_path() -> Path:
    if home := os.environ.get(CONFIG_HOME_ENV, "").strip():
        return Path(home).expanduser() / "config.toml"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "agent-mailbox" / "config.toml"


def read_file() -> dict[str, str]:
    path = config_path()
    try:
        values = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        # A TOML error can quote a character of the file, never a whole value.
        raise ConfigError(f"設定ファイル {path} を読めません: {error}") from None
    for key, value in values.items():
        if key not in KEYS:
            raise ConfigError(
                f"設定ファイル {path} に未知のキー {key!r} があります（使えるキー: {', '.join(KEYS)}）"
            )
        if not isinstance(value, str):
            raise ConfigError(f"設定ファイル {path} の {key} は文字列で書いてください")
    return values


def resolve() -> dict[str, tuple[str, str]]:
    """``key -> (value, source)``; the value is empty when the key is not set."""

    values = read_file()
    path = str(config_path())
    found = {}
    for key, variable in KEYS.items():
        if variable in os.environ:
            found[key] = (os.environ[variable].strip(), ENVIRONMENT)
        else:
            found[key] = (values.get(key, "").strip(), path)
    if found["url"][1] != found["token"][1]:
        given, missing = ("url", "token") if found["url"][1] == ENVIRONMENT else ("token", "url")
        raise ConfigError(
            f"環境変数 {KEYS[given]} だけが設定されています。トークンを別のホストへ送らないよう、"
            f"URL とトークンは同じ出どころの組でだけ使います。{KEYS[missing]} も設定するか、"
            f"{KEYS[given]} を外してください。"
        )
    return found


def check_device(value: str) -> str:
    if not _DEVICE.fullmatch(value):
        raise ConfigError("端末名 (device) は a-z・0-9・- の 40 文字までです")
    return value


def check_url(value: str) -> str:
    """The origin only: the token must not travel in clear text or to a surprising place."""

    try:
        parts = urlsplit(value)
        usable = (
            parts.scheme == "https"
            and bool(parts.hostname)
            and _NETLOC.fullmatch(parts.netloc) is not None
            and parts.path in ("", "/")
            and not parts.query
            and not parts.fragment
        )
    except ValueError:
        usable = False
    if not usable:
        raise ConfigError("URL (url) は https://<ホスト名> の形で書いてください")
    return f"https://{parts.netloc}"


def check_token(value: str, device: str) -> str:
    match = _TOKEN.fullmatch(value)
    if not match:
        raise ConfigError("トークン (token) の形が違います（<端末名>.<43 文字> の全体が必要です）")
    if match[1] != device:
        raise ConfigError(
            f"トークンは端末 {match[1]} のもので、端末名 {device} と違います。"
            "別の端末の設定を写していないか確かめてください"
        )
    return value


def load() -> Settings:
    found = resolve()
    for key, (value, _) in found.items():
        if not value:
            raise ConfigError(_missing(key))
    device = check_device(found["device"][0])
    return Settings(
        device=device,
        url=check_url(found["url"][0]),
        token=check_token(found["token"][0], device),
    )


def _missing(key: str) -> str:
    variable, path = KEYS[key], config_path()
    in_environment = "空で設定されています" if variable in os.environ else "未設定です"
    in_file = f"はありますが、{key} が無いか空です" if path.is_file() else "がありません"
    return (
        f"{key} が決まっていません。\n"
        f"環境変数 {variable} は{in_environment}。\n"
        f"グローバル設定 {path} {in_file}。\n"
        "（プロジェクトの設定ファイルは読まず、ホスト名などからの推測もしません）\n"
        "自分の端末で `agent-mailbox init` を実行して設定してください。"
    )


def exposed(path: Path) -> bool:
    """Can other users of this machine read the file? Windows relies on the profile's ACL."""

    return (
        os.name == "posix"
        and path.is_file()
        and bool(path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO))
    )


def write(settings: Settings) -> Path:
    """Replace the file in one step. It is never readable by others, not even briefly."""

    path = config_path()
    target = path.resolve()  # keep a symlink that points to the real file
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lines = ["# Written by `agent-mailbox init`. Contains a secret: do not share or commit."]
    # The checks above leave only ASCII without quotes, so a JSON string is a TOML string.
    lines += [f"{key} = {json.dumps(getattr(settings, key))}" for key in KEYS]
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".config-")  # mode 0600
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
            file.write("\n".join(lines) + "\n")
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return path
