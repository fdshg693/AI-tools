"""Run one check of device-setup.yaml against a ``Device``.

No result ever contains a value: settings files mix secrets with everything
else, so a detail names only keys, files, and executables. Parse errors are
reported without the parser's message, which may quote the file.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from ..hooks.registrars import entry_hash
from ..models import InstallError
from .device import Device, is_command_name, is_registry_path

OK = "ok"
MISSING = "missing"
MANUAL = "manual"
UNKNOWN = "unknown"

VERSION_TIMEOUT_SECONDS = 10
_VERSION = re.compile(r"\d+(?:\.\d+)+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


@dataclass(frozen=True)
class CheckResult:
    state: str
    details: tuple[str, ...] = ()


class _Malformed(Exception):
    """The check is not written in a form this version knows."""


def _result(state: str, *details: str) -> CheckResult:
    return CheckResult(state, details)


def combine_all(results: list[CheckResult]) -> CheckResult:
    """Every check must hold: the worst state wins, with the details of that state.

    ``ok`` keeps all details (where things were found). A missing setting is
    reported even when another check could not be judged.
    """

    for state in (MISSING, UNKNOWN, MANUAL):
        found = [result for result in results if result.state == state]
        if found:
            return CheckResult(state, tuple(d for result in found for d in result.details))
    return CheckResult(OK, tuple(d for result in results for d in result.details))


def run_check(check: Any, device: Device) -> CheckResult:
    """Judge one entry of ``checks``; a kind or form this version does not know is ``unknown``."""

    if not isinstance(check, dict) or len(check) != 1:
        return _result(UNKNOWN, "a check in a form this skill-tools does not know")
    kind, value = next(iter(check.items()))
    entry = _HANDLERS.get(kind)
    if entry is None:
        return _result(UNKNOWN, f"check kind {kind!r} is not known to this skill-tools; update it")
    handler, _ = entry
    try:
        return handler(value, device)
    except (_Malformed, KeyError, TypeError, AttributeError):
        return _result(UNKNOWN, f"check {kind!r} is written in a form this skill-tools cannot read")


# -- environment variables -------------------------------------------------------


def _env_state(name: str, device: Device) -> tuple[bool, bool, str]:
    """``(set, non-empty, where)``; the process wins over Claude Code's settings."""

    found = [("the process environment", os.environ[name])] if name in os.environ else []
    claude = device.claude_env.get(name)
    if claude is not None:
        found.append((claude[1], claude[0]))
    usable = [where for where, value in found if value.strip()]
    if usable:
        return True, True, " and ".join(usable)
    return bool(found), False, " and ".join(where for where, _ in found)


def _check_env(value: Any, device: Device) -> CheckResult:
    if not isinstance(value, str):
        raise _Malformed
    is_set, usable, where = _env_state(value, device)
    if usable:
        return _result(OK, f"{value} is set in {where}")
    if is_set:
        return _result(MISSING, f"{value} is set but empty in {where}")
    if device.claude_env.unreadable:
        files = ", ".join(device.claude_env.unreadable)
        return _result(UNKNOWN, f"{value} is not in this process, and {files} could not be read")
    return _result(MISSING, f"{value} is not set in this process or Claude Code's settings")


# -- files and their keys ----------------------------------------------------------


def _dotenv(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip().removeprefix("export ").lstrip()
        key, separator, value = line.partition("=")
        if not separator or line.startswith("#"):
            continue
        value = value.strip()
        if value[:1] in ('"', "'"):
            end = value.find(value[0], 1)
            value = value[1:end] if end > 0 else value[1:]
        else:
            value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()
        values[key.strip()] = value
    return values


def _read_config(path: Path) -> dict[str, Any]:
    """Parse by file name; ``ValueError`` when it is not a mapping in that format."""

    text = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".toml":
        data: Any = tomllib.loads(text)
    elif path.suffix == ".json":
        data = json.loads(text)
    elif path.suffix in (".yaml", ".yml"):
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError:
            raise ValueError("invalid YAML") from None
    elif path.name.startswith(".env") or path.suffix == ".env":
        return _dotenv(text)
    else:
        raise _Malformed
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("not a mapping")
    return data


def _lookup(data: dict[str, Any], key: str) -> Any:
    """``a.b.c`` through nested mappings; None when absent."""

    if key in data:
        return data[key]
    current: Any = data
    for part in key.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _is_empty(value: Any) -> bool:
    return value is None or value in ("", [], {}) or (isinstance(value, str) and not value.strip())


def _locate(raw: Any, device: Device) -> tuple[Path | None, CheckResult | None]:
    if not is_registry_path(raw):
        raise _Malformed
    path = device.resolve(raw)
    if path is None:
        return None, _result(UNKNOWN, f"{raw} is in the clone; the source is not a local clone")
    return path, None


def _load(raw: Any, device: Device) -> tuple[Path, dict[str, Any]] | CheckResult:
    """The parsed config file, or the result that ends the check."""

    path, problem = _locate(raw, device)
    if path is None:
        assert problem is not None
        return problem
    try:
        return path, _read_config(path)
    except FileNotFoundError:
        return _result(MISSING, f"{device.show(path)} does not exist")
    except OSError:
        return _result(UNKNOWN, f"{device.show(path)} could not be read")
    except (ValueError, RecursionError):
        return _result(UNKNOWN, f"{device.show(path)} could not be parsed")


def _check_file(value: Any, device: Device) -> CheckResult:
    path, problem = _locate(value, device)
    if path is None:
        assert problem is not None
        return problem
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return _result(MISSING, f"{device.show(path)} does not exist")
    except OSError:
        return _result(UNKNOWN, f"{device.show(path)} could not be read")
    return _result(OK, f"{device.show(path)} exists")


def _texts(value: Any) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
        raise _Malformed
    return value


def _check_config_key(value: Any, device: Device) -> CheckResult:
    keys = _texts(value["keys"])
    loaded = _load(value["file"], device)
    if isinstance(loaded, CheckResult):
        return loaded
    return keys_result(keys, *loaded, device)


def keys_result(keys: list[str], path: Path, data: dict[str, Any], device: Device) -> CheckResult:
    empty = [key for key in keys if _is_empty(_lookup(data, key))]
    if empty:
        return _result(MISSING, f"{device.show(path)} has no value for {', '.join(empty)}")
    return _result(OK, f"{device.show(path)} has {', '.join(keys)}")


def config_key_at(path: Path, keys: list[str], device: Device) -> CheckResult:
    """``config_key`` on a file whose place this program knows better than the registry."""

    try:
        return keys_result(keys, path, _read_config(path), device)
    except FileNotFoundError:
        return _result(MISSING, f"{device.show(path)} does not exist")
    except (OSError, ValueError):
        return _result(UNKNOWN, f"{device.show(path)} could not be read or parsed")


def _matches(actual: Any, expected: Any) -> bool:
    if not isinstance(expected, dict) or len(expected) != 1:
        raise _Malformed
    kind, wanted = next(iter(expected.items()))
    if kind == "equals":
        text = str(actual).lower() if isinstance(actual, bool) else str(actual)
        return text.strip() == str(wanted)
    if kind != "url" or not set(wanted) <= {"scheme", "port", "path"}:
        raise _Malformed
    try:
        url = urlsplit(str(actual).strip())
        port = url.port or {"https": 443, "http": 80}.get(url.scheme)
    except ValueError:
        return False
    return (
        bool(url.hostname)
        and url.scheme == wanted.get("scheme", url.scheme)
        and port == wanted.get("port", port)
        and ("path" not in wanted or url.path == wanted["path"])
    )


def _expectations(expect: Any, get: Callable[[str], Any], where: str) -> list[CheckResult]:
    """Key names only: an expected key may hold a secret by mistake."""

    results = []
    for key, expected in expect.items():
        actual = get(key)
        if _is_empty(actual):
            results.append(_result(MISSING, f"{key} is not set in {where}"))
        elif not _matches(actual, expected):
            results.append(_result(MISSING, f"{key} in {where} is not the expected value"))
    return results


def _check_config_match(value: Any, device: Device) -> CheckResult:
    expect = value["expect"]
    loaded = _load(value["file"], device)
    if isinstance(loaded, CheckResult):
        return loaded
    path, data = loaded
    where = device.show(path)
    problems = _expectations(expect, lambda key: _lookup(data, key), where)
    return combine_all(problems) if problems else _result(OK, f"{where} has the expected values")


# -- commands ------------------------------------------------------------------------


def _version_of(executable: str, home: Path) -> str | None:
    try:
        done = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            text=True,
            errors="replace",
            timeout=VERSION_TIMEOUT_SECONDS,
            cwd=home,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = _VERSION.search(f"{done.stdout}\n{done.stderr}")
    return match.group() if done.returncode == 0 and match else None


def _numbers(version: str) -> tuple[int, ...]:
    numbers = [int(part) for part in version.split(".")]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def _check_command(value: Any, device: Device) -> CheckResult:
    name = value["name"]
    if isinstance(name, dict):
        name = name.get(device.os, name.get("default"))
    if not is_command_name(name):
        raise _Malformed
    minimum = value.get("min_version")
    if minimum is not None and not re.fullmatch(r"\d+(\.\d+)*", str(minimum)):
        raise _Malformed
    executable = device.which(name)
    if executable is None:
        return _result(MISSING, f"{name} is not on PATH")
    if minimum is None:
        return _result(OK, f"{name} is {executable}")
    version = _version_of(executable, device.home)
    if version is None:
        return _result(MISSING, f"{executable} did not report a version")
    if _numbers(version) < _numbers(str(minimum)):
        return _result(MISSING, f"{executable} is {version}; {minimum} or later is needed")
    return _result(OK, f"{executable} is {version}")


# -- records of a successful run -------------------------------------------------------


def _moment(value: Any) -> datetime | None:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, timezone.utc)
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _check_recent(value: Any, device: Device) -> CheckResult:
    keys, mode, days = _texts(value["keys"]), value["mode"], value["within_days"]
    if mode not in ("any", "all") or type(days) is not int:
        raise _Malformed
    loaded = _load(value["file"], device)
    if isinstance(loaded, CheckResult):
        return loaded
    path, data = loaded
    where = device.show(path)
    now = datetime.now(timezone.utc)
    good, bad = [], []
    for key in keys:
        raw = _lookup(data, key)
        moment = _moment(raw)
        if _is_empty(raw):
            bad.append(f"{key} has no record")
        elif moment is None:
            bad.append(f"{key} is not a time")
        elif now - moment > timedelta(days=days):
            bad.append(f"{key} is {(now - moment).days} days old")
        else:
            good.append(key)
    if (mode == "all" and not bad) or (mode == "any" and good):
        return _result(OK, f"{where}: {', '.join(good)} within {days} days")
    return _result(MISSING, f"{where}: {', '.join(bad)} (needed within {days} days)")


# -- agents ------------------------------------------------------------------------------


def _check_claude_env(value: Any, device: Device) -> CheckResult:
    present, expect = _texts(value["present"]), value["expect"]
    env = device.claude_env
    if env.unreadable:
        return _result(UNKNOWN, f"{', '.join(env.unreadable)} could not be read")

    def get(name: str) -> str | None:
        found = env.get(name)
        return None if found is None else found[0]

    where = "Claude Code's settings (env)"
    results = [
        _result(MISSING, f"{name} is not set in {where}")
        for name in present
        if _is_empty(get(name))
    ]
    results += _expectations(expect, get, where)
    if results:
        return combine_all(results)
    files = dict.fromkeys(found[1] for name in (*present, *expect) if (found := env.get(name)))
    return _result(OK, f"set in {', '.join(files)}")


def _codex_positions(data: dict[str, Any]) -> Iterator[tuple[str, int, int, str, Any]]:
    """``(event, group index, hook index, entry hash, matcher)`` of each registered hook."""

    events = data.get("hooks")
    for event, groups in (events if isinstance(events, dict) else {}).items():
        for group_index, group in enumerate(groups if isinstance(groups, list) else []):
            hooks = group.get("hooks") if isinstance(group, dict) else None
            for index, entry in enumerate(hooks if isinstance(hooks, list) else []):
                if isinstance(entry, dict):
                    yield event, group_index, index, entry_hash(entry), group.get("matcher")


def _trusted_positions(config: dict[str, Any], registration_file: Path) -> set[tuple[str, str]]:
    """``(event in snake_case, "<group>:<hook>")`` with a trust record for this file."""

    wanted = {
        os.path.normcase(str(registration_file)),
        os.path.normcase(registration_file.resolve()),
    }
    state = _lookup(config, "hooks.state")
    trusted = set()
    for key, record in (state if isinstance(state, dict) else {}).items():
        parts = key.rsplit(":", 3)
        if len(parts) != 4 or not isinstance(record, dict) or not record.get("trusted_hash"):
            continue
        if os.path.normcase(parts[0]) in wanted:
            trusted.add((parts[1], f"{parts[2]}:{parts[3]}"))
    return trusted


def _check_codex_trust(value: Any, device: Device) -> CheckResult:
    if value is not True:
        raise _Malformed
    try:
        files = device.codex_hooks()
    except (InstallError, OSError):
        return _result(UNKNOWN, "the manifest of the installed hooks could not be read")
    config = _load("~/.codex/config.toml", device)
    if isinstance(config, CheckResult):
        if config.state == UNKNOWN:
            return config
        trust_data: dict[str, Any] = {}
    else:
        trust_data = config[1]
    problems: dict[str, None] = {}
    for item in files:
        where = device.show(item.registration_file)
        try:
            registered = list(_codex_positions(_read_config(item.registration_file)))
        except FileNotFoundError:
            registered = []
        except (OSError, ValueError):
            return _result(UNKNOWN, f"{where} could not be read or parsed")
        trusted = _trusted_positions(trust_data, item.registration_file)
        for entry in item.entries:
            positions = [
                f"{group}:{index}"
                for event, group, index, digest, matcher in registered
                if (event, digest, matcher) == (entry["event"], entry["sha256"], entry["matcher"])
            ]
            label = f"{entry['hookId']} ({entry['event']})"
            snake = _CAMEL.sub("_", entry["event"]).lower()
            if not positions:
                problems[f"{label} is not registered in {where} as it was installed"] = None
            elif not any((snake, position) in trusted for position in positions):
                problems[f"{label} has no trust record in ~/.codex/config.toml"] = None
    if problems:
        return _result(MISSING, *problems)
    return _result(
        OK,
        "every Codex hook has a trust record (a record left from before a hook changed "
        "cannot be told apart)",
    )


def _check_manual(value: Any, device: Device) -> CheckResult:
    return _result(MANUAL, str(value))


# -- combinations ----------------------------------------------------------------------------


def _leaves(checks: Any) -> Iterator[tuple[str, Any]]:
    for check in checks:
        if isinstance(check, dict) and len(check) == 1:
            kind, value = next(iter(check.items()))
            if kind in ("any_of", "all_of") and isinstance(value, list):
                yield from _leaves(value)
            else:
                yield kind, value


def _hidden_by(check: Any, empty: list[str]) -> str | None:
    """The empty variable that the CLI reads before this config file's key, if any.

    ``TAVILY_API_KEY`` stands for ``api_key``, ``OPENAI_API_KEY`` for ``openai_api_key``.
    """

    for kind, value in _leaves([check]):
        if kind != "config_key" or not isinstance(value, dict):
            continue
        for key in value.get("keys") or []:
            name = str(key).rsplit(".", 1)[-1].upper().replace("-", "_")
            for variable in empty:
                if variable == name or variable.endswith(f"_{name}"):
                    return variable
    return None


def _path_in(value: Any) -> Any:
    """The path a file-reading check points at: the value's ``file``, or the value itself."""

    return value.get("file") if isinstance(value, dict) else value


def _needs_clone(check: Any, device: Device) -> bool:
    """Whether a check reads a file of the clone and there is none."""

    if device.repo_root is not None:
        return False
    for kind, value in _leaves([check]):
        _, path_of = _HANDLERS.get(kind, (None, None))
        if path_of is None:
            continue
        path = path_of(value)
        if is_registry_path(path) and not path.startswith("~/"):
            return True
    return False


def _check_any_of(value: Any, device: Device) -> CheckResult:
    if not isinstance(value, list) or not value:
        raise _Malformed
    empty = []
    for kind, name in _leaves(value):
        if kind == "env" and isinstance(name, str):
            is_set, usable, _ = _env_state(name, device)
            if is_set and not usable:
                empty.append(name)
    results = []
    for check in value:
        variable = _hidden_by(check, empty)
        if variable is not None:
            results.append(
                _result(MISSING, f"the config file is not used while {variable} is set but empty")
            )
        elif _needs_clone(check, device):
            results.append(_result(MISSING, "a file of the clone (the source is not a clone)"))
        else:
            results.append(run_check(check, device))
    for state in (OK, UNKNOWN, MANUAL):
        found = next((result for result in results if result.state == state), None)
        if found is not None:
            return found
    details = dict.fromkeys(" and ".join(result.details) for result in results)
    return _result(MISSING, "; or ".join(details))


def _check_all_of(value: Any, device: Device) -> CheckResult:
    if not isinstance(value, list) or not value:
        raise _Malformed
    return combine_all([run_check(check, device) for check in value])


# The second item is set only for kinds whose value names a file that can be in the clone.
_HANDLERS: dict[Any, tuple[Callable[[Any, Device], CheckResult], Callable[[Any], Any] | None]] = {
    "env": (_check_env, None),
    "file": (_check_file, _path_in),
    "config_key": (_check_config_key, _path_in),
    "config_match": (_check_config_match, _path_in),
    "command": (_check_command, None),
    "recent": (_check_recent, _path_in),
    "claude_env": (_check_claude_env, None),
    "codex_trust": (_check_codex_trust, None),
    "manual": (_check_manual, None),
    "any_of": (_check_any_of, None),
    "all_of": (_check_all_of, None),
}
