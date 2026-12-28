"""The repository's ``.textgraph.toml``: which files and links textgraph looks at.

Only the file at the repository root is read. A run covers the whole
repository, so a CWD walk or a global file would make the same commit give
different results depending on where and by whom it is checked.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .snapshot import Snapshot

CONFIG_NAME = ".textgraph.toml"
KNOWN_KEYS = (
    "exclude",
    "scripts_exclude",
    "ignore_targets",
    "frontmatter_keys",
    "ignore_urls",
    "url_default_branch",
)


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    """The settings in ``.textgraph.toml`` (empty when the file is absent).

    ``exclude`` removes paths from the link sources, including the
    ``--scripts`` scan. ``scripts_exclude`` only removes paths from the
    ``--scripts`` scan. Neither changes the file set links resolve against,
    so a link to an excluded file still resolves exactly.

    ``ignore_targets`` is matched against link targets as written, not against
    files: a matching link is not checked, the rest of its file still is.

    ``frontmatter_keys`` names the top-level front matter keys whose values are
    paths, written from the repository root.

    ``ignore_urls`` is matched against whole URLs without their ``#fragment``.
    ``url_default_branch`` is the branch whose GitHub URLs are looked up in the
    local repositories. Only the ``urls`` command uses these two.
    """

    path: Path | None = None
    exclude: tuple[str, ...] = ()
    scripts_exclude: tuple[str, ...] = ()
    ignore_targets: tuple[str, ...] = ()
    frontmatter_keys: tuple[str, ...] = ()
    ignore_urls: tuple[str, ...] = ()
    url_default_branch: str = "main"
    _exclude_re: tuple[re.Pattern[str], ...] = field(default=(), repr=False, compare=False)
    _scripts_re: tuple[re.Pattern[str], ...] = field(default=(), repr=False, compare=False)
    _targets_re: tuple[re.Pattern[str], ...] = field(default=(), repr=False, compare=False)
    _urls_re: tuple[re.Pattern[str], ...] = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_exclude_re", tuple(compile_glob(p) for p in self.exclude))
        object.__setattr__(
            self, "_scripts_re", tuple(compile_glob(p) for p in self.scripts_exclude)
        )
        object.__setattr__(self, "_targets_re", tuple(compile_glob(p) for p in self.ignore_targets))
        object.__setattr__(self, "_urls_re", tuple(compile_glob(p) for p in self.ignore_urls))

    def excludes(self, path: str) -> bool:
        return any(pattern.fullmatch(path) for pattern in self._exclude_re)

    def excludes_script(self, path: str) -> bool:
        return self.excludes(path) or any(pattern.fullmatch(path) for pattern in self._scripts_re)

    def ignores_target(self, target: str) -> bool:
        """Whether a link target, written without its ``#anchor``, is ignored."""
        written = _normalize(target)
        return any(
            pattern.fullmatch(written) or pattern.fullmatch(written.rstrip("/"))
            for pattern in self._targets_re
        )

    def ignores_url(self, url: str) -> bool:
        """Whether a URL, written without its ``#fragment``, is ignored."""
        return any(
            pattern.fullmatch(url) or pattern.fullmatch(url.rstrip("/"))
            for pattern in self._urls_re
        )

    def sources(self, paths: Iterable[str]) -> list[str]:
        """Paths that are not excluded, in the given order."""
        if not self._exclude_re:
            return list(paths)
        return [path for path in paths if not self.excludes(path)]


def load_config(root: Path) -> Config:
    path = root / CONFIG_NAME
    if not path.is_file():
        return Config()
    shown = path.resolve()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{shown}: cannot read: {exc}") from exc
    return parse_config(text, shown)


def config_of(tree: Snapshot) -> Config:
    """The configuration as of ``tree``.

    A check of the index must not use an edit that was never staged: it would
    pass here and fail in CI.
    """
    if tree.reads_disk:
        return load_config(tree.root)
    text = tree.read_text(CONFIG_NAME)
    if text is None:
        return Config()
    return parse_config(text, (tree.root / CONFIG_NAME).resolve(), at=f" ({tree.label})")


def parse_config(text: str, path: Path, *, at: str = "") -> Config:
    shown = f"{path}{at}"
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{shown}: invalid TOML: {exc}") from exc
    unknown = sorted(set(data) - set(KNOWN_KEYS))
    if unknown:
        raise ConfigError(
            f"{shown}: unknown key(s): {', '.join(unknown)} (known: {', '.join(KNOWN_KEYS)})"
        )
    return Config(
        path=path,
        exclude=_string_list(data, "exclude", shown),
        scripts_exclude=_string_list(data, "scripts_exclude", shown),
        ignore_targets=_string_list(data, "ignore_targets", shown),
        frontmatter_keys=_string_list(data, "frontmatter_keys", shown),
        ignore_urls=_string_list(data, "ignore_urls", shown),
        url_default_branch=_string(data, "url_default_branch", shown, Config.url_default_branch),
    )


def _string(data: dict[str, object], key: str, shown: str, default: str) -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"{shown}: {key} must be a string, got {type(value).__name__}")
    if not value.strip():
        raise ConfigError(f"{shown}: {key} is empty")
    return value.strip()


def _string_list(data: dict[str, object], key: str, shown: str) -> tuple[str, ...]:
    value = data.get(key, [])
    if not isinstance(value, list):
        raise ConfigError(f"{shown}: {key} must be an array of strings, got {type(value).__name__}")
    patterns: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str):
            raise ConfigError(
                f"{shown}: {key}[{index}] must be a string, got {type(item).__name__}"
            )
        if not _normalize(item):
            raise ConfigError(f"{shown}: {key}[{index}] is empty")
        patterns.append(item)
    return tuple(patterns)


def _normalize(pattern: str) -> str:
    text = pattern.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.lstrip("/")


def compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile a repository-relative glob to a full-match regex.

    ``*``, ``?`` and ``[...]`` stay within one path segment. A ``**``
    segment matches zero or more whole directories (``a/**/b`` matches
    ``a/b`` and ``a/x/y/b``); a trailing ``**`` matches everything below.
    A trailing ``/`` means the same as ``/**``. The pattern is matched
    against the whole path from the root (no gitignore-style floating
    match): write ``**/tests/**`` for any ``tests`` directory.
    """
    text = _normalize(pattern)
    if text.endswith("/"):
        text += "**"
    parts = text.split("/")
    out: list[str] = []
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        if part == "**":
            out.append(".*" if last else "(?:[^/]+/)*")
        else:
            out.append(_segment(part) + ("" if last else "/"))
    return re.compile("".join(out))


def _segment(part: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(part):
        char = part[index]
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        elif char == "[":
            end = part.find("]", index + 2)
            if end == -1:
                out.append(re.escape(char))
            else:
                body = part[index + 1 : end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body.replace("\\", "\\\\") + "]")
                index = end
        else:
            out.append(re.escape(char))
        index += 1
    return "".join(out)
