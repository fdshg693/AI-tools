"""device_setup: loading the registry, every check kind, item states, and related items."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from skill_tools.config import DoctorConfig, user_config_path
from skill_tools.device_setup import Device, Installed, Item, load_device_setup, related_items
from skill_tools.device_setup import checks, device as device_module
from skill_tools.device_setup.checks import run_check
from skill_tools.device_setup.evaluate import evaluate_item
from skill_tools.hooks.registrars import entry_hash
from skill_tools.models import CatalogError
from skill_tools.source import LocalSource

SECRET = "s3cr3t-value"


@pytest.fixture
def home(isolated_home, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("DEMO_API_KEY", "OTHER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(device_module, "managed_settings_dir", lambda: tmp_path / "managed")
    return isolated_home["home"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _claude(home: Path, env: dict) -> None:
    _write(home / ".claude/settings.json", json.dumps({"env": env}))


def _state(check, repo: Path | None) -> str:
    result = run_check(check, Device(repo))
    assert SECRET not in " ".join(result.details)
    return result.state


# -- env ---------------------------------------------------------------------------


def test_env_names_where_it_was_found(home, repo, monkeypatch) -> None:
    check = {"env": "DEMO_API_KEY"}
    assert _state(check, repo) == "missing"
    _claude(home, {"DEMO_API_KEY": SECRET})
    assert run_check(check, Device(repo)).details == (
        "DEMO_API_KEY is set in ~/.claude/settings.json",
    )
    monkeypatch.setenv("DEMO_API_KEY", SECRET)
    assert "process environment" in run_check(check, Device(repo)).details[0]


def test_env_is_unknown_when_claude_settings_are_broken(home, repo) -> None:
    _write(home / ".claude/settings.json", f'{{"env": "{SECRET}"')
    assert _state({"env": "DEMO_API_KEY"}, repo) == "unknown"


# -- files -------------------------------------------------------------------------


def test_file_accepts_files_and_directories(home, repo) -> None:
    (repo / ".codegraph").mkdir()
    assert _state({"file": ".codegraph"}, repo) == "ok"
    assert _state({"file": "absent.json"}, repo) == "missing"
    assert _state({"file": "absent.json"}, None) == "unknown"


@pytest.mark.parametrize("path", ["/etc/passwd", "../x", "~root/x", "~/../x", "C:/x", "a\\b"])
def test_paths_outside_home_and_clone_are_refused(home, repo, path) -> None:
    assert _state({"file": path}, repo) == "unknown"


@pytest.mark.parametrize(
    ("name", "text", "key", "state"),
    [
        ("a.toml", f'[a.b]\nkey = "{SECRET}"\n', "a.b.key", "ok"),
        ("a.toml", '[a.b]\nkey = ""\n', "a.b.key", "missing"),
        ("a.toml", f"{SECRET} = = x", "a.b.key", "unknown"),
        ("a.json", json.dumps({"a": {"b": SECRET}}), "a.b", "ok"),
        ("a.json", f'{{"{SECRET}"', "a.b", "unknown"),
        ("a.yaml", f"source:\n  type: {SECRET}\n", "source.type", "ok"),
        ("a.yaml", "", "source.type", "missing"),
        ("a.yaml", f"{SECRET}: [", "source.type", "unknown"),
        (".env", f"# KEY=x\nexport KEY='{SECRET}' # c\n", "KEY", "ok"),
        (".env", "KEY= # fill in\n", "KEY", "missing"),
        (".env", 'KEY=""\n', "KEY", "missing"),
    ],
)
def test_config_key(home, repo, name, text, key, state) -> None:
    _write(repo / name, text)
    assert _state({"config_key": {"file": name, "keys": [key]}}, repo) == state


def test_config_match_never_shows_the_value(home, repo) -> None:
    def state(endpoint: str, protocol: str = "binary") -> str:
        _write(repo / "c.toml", f'endpoint = "{endpoint}"\nprotocol = "{protocol}"\n')
        expect = {
            "endpoint": {"url": {"scheme": "https", "port": 4318, "path": "/v1/logs"}},
            "protocol": {"equals": "binary"},
        }
        return _state({"config_match": {"file": "c.toml", "expect": expect}}, repo)

    assert state(f"https://{SECRET}:4318/v1/logs") == "ok"
    assert state(f"http://{SECRET}:4318/v1/logs") == "missing"
    assert state(f"https://{SECRET}:4317/v1/logs") == "missing"
    assert state(f"https://{SECRET}:4318/") == "missing"
    assert state(f"https://{SECRET}:port/v1/logs") == "missing"
    assert state(f"https://{SECRET}:4318/v1/logs", SECRET) == "missing"


def test_recent(home, repo) -> None:
    def state(mode: str, **ages: int | None) -> str:
        now = datetime.now(timezone.utc)
        times = {
            key: None if age is None else (now - timedelta(days=age)).strftime("%Y-%m-%dT%H:%M:%SZ")
            for key, age in ages.items()
        }
        _write(repo / "state.json", json.dumps({"t": times}))
        value = {"file": "state.json", "keys": ["t.a", "t.b"], "mode": mode, "within_days": 7}
        return _state({"recent": value}, repo)

    assert state("all", a=1, b=2) == "ok"
    assert state("all", a=1, b=9) == "missing"
    assert state("all", a=1) == "missing"
    assert state("any", a=1, b=9) == "ok"
    assert state("any", a=None, b=9) == "missing"


# -- commands ------------------------------------------------------------------------


def _executable(directory: Path, name: str, output: str, code: int = 0) -> Path:
    path = _write(directory / name, f"#!/bin/sh\necho '{output}'\nexit {code}\n")
    path.chmod(0o755)
    return path


@pytest.mark.skipif(sys.platform == "win32", reason="uses shell scripts")
def test_command_and_min_version(home, repo, tmp_path, monkeypatch) -> None:
    bin_dir = tmp_path / "bin"
    monkeypatch.setenv("PATH", str(bin_dir))
    check = {"command": {"name": {"windows": "x", "default": "demo"}, "min_version": "3.11"}}
    assert _state(check, repo) == "missing"
    for output, code, state in (
        ("Demo 3.9.6", 0, "missing"),
        ("Demo 3.11.0", 0, "ok"),
        ("Demo 3.14.2", 0, "ok"),
        ("no version", 0, "missing"),
        ("Demo 3.14.2", 1, "missing"),
    ):
        executable = _executable(bin_dir, "demo", output, code)
        assert _state(check, repo) == state
        assert str(executable) in run_check(check, Device(repo)).details[0]


def test_command_refuses_paths_and_options(home, repo) -> None:
    for name in (sys.executable, "./run", "-c"):
        assert _state({"command": {"name": name, "min_version": "1"}}, repo) == "unknown"


def test_wsl_ignores_windows_executables(home, repo, monkeypatch) -> None:
    monkeypatch.setattr(device_module, "is_wsl", lambda: True)
    monkeypatch.setattr(device_module.os, "pathsep", ":")
    monkeypatch.setenv("PATH", "/mnt/c/bin:/usr/bin")
    assert Device(repo)._search_path == "/usr/bin"


# -- agents ----------------------------------------------------------------------------

CLAUDE_ENV = {
    "claude_env": {
        "present": ["HEADERS"],
        "expect": {"ENDPOINT": {"url": {"scheme": "https", "port": 4318}}},
    }
}


def test_claude_env_managed_settings_win(home, repo, tmp_path) -> None:
    good = {"HEADERS": SECRET, "ENDPOINT": f"https://{SECRET}:4318"}
    assert _state(CLAUDE_ENV, repo) == "missing"
    _claude(home, good)
    assert run_check(CLAUDE_ENV, Device(repo)).details == ("set in ~/.claude/settings.json",)

    drop_in = tmp_path / "managed/managed-settings.d/ai-logs.json"
    _write(drop_in, json.dumps({"env": {"ENDPOINT": f"http://{SECRET}:4317"}}))
    assert _state(CLAUDE_ENV, repo) == "missing"
    _write(drop_in, json.dumps({"env": good}))
    _claude(home, {})
    assert run_check(CLAUDE_ENV, Device(repo)).details == (f"set in {drop_in}",)
    _write(drop_in, SECRET)
    _claude(home, good)
    assert _state(CLAUDE_ENV, repo) == "unknown"


def test_codex_trust(home, repo, monkeypatch) -> None:
    entry = {"type": "command", "command": "python3 x.py"}
    registration = {"event": "PreToolUse", "matcher": "Bash", "sha256": entry_hash(entry)}
    file = home / ".codex/hooks.json"
    other = {"matcher": "x", "hooks": [{"command": "y"}]}
    manifest = {
        "entries": [],
        "hooks": [
            {
                "hookId": "demo",
                "agent": "codex",
                "registrations": [{"file": ".codex/hooks.json", **registration}],
            }
        ],
    }
    monkeypatch.setattr(device_module, "load_project_manifest", lambda *a, **k: manifest)
    check = {"codex_trust": True}

    assert "not registered" in run_check(check, Device(repo)).details[0]
    groups = [other, {"matcher": "Bash", "hooks": [entry]}]
    _write(file, json.dumps({"hooks": {"PreToolUse": groups}}))
    assert "no trust record" in run_check(check, Device(repo)).details[0]
    for position, state in (("0:0", "missing"), ("1:0", "ok")):
        key = json.dumps(f"{file}:pre_tool_use:{position}")
        _write(home / ".codex/config.toml", f'[hooks.state.{key}]\ntrusted_hash = "{SECRET}"\n')
        assert _state(check, repo) == state


# -- combinations ------------------------------------------------------------------------


def test_any_of_and_all_of(home, repo, monkeypatch) -> None:
    pair = {"all_of": [{"env": "DEMO_API_KEY"}, {"env": "OTHER_API_KEY"}]}
    check = {"any_of": [{"file": "a"}, pair]}
    monkeypatch.setenv("DEMO_API_KEY", SECRET)
    assert _state(check, repo) == "missing"
    monkeypatch.setenv("OTHER_API_KEY", SECRET)
    assert _state(check, repo) == "ok"


def test_empty_variable_hides_only_its_own_config_key(home, repo, monkeypatch) -> None:
    _write(home / "c.toml", f'api_key = "{SECRET}"\nother_api_key = "{SECRET}"\n')
    own = {"config_key": {"file": "~/c.toml", "keys": ["api_key"]}}
    other = {"config_key": {"file": "~/c.toml", "keys": ["other_api_key"]}}
    assert _state({"any_of": [{"env": "DEMO_API_KEY"}, own]}, repo) == "ok"
    monkeypatch.setenv("DEMO_API_KEY", "")
    assert _state({"any_of": [{"env": "DEMO_API_KEY"}, own]}, repo) == "missing"
    assert _state({"any_of": [{"env": "DEMO_API_KEY"}, other]}, repo) == "ok"


def test_any_of_without_a_clone_counts_its_files_as_not_met(home) -> None:
    in_clone = {"config_key": {"file": "tools/.env", "keys": ["K"]}}
    assert _state({"any_of": [{"env": "DEMO_API_KEY"}, in_clone]}, None) == "missing"
    assert _state(in_clone, None) == "unknown"


@pytest.mark.parametrize(
    "check", [{"new_kind": 1}, {"recent": {}}, {"config_key": "x"}, "x", {"command": {"name": []}}]
)
def test_unknown_checks_do_not_stop(home, repo, check) -> None:
    assert _state(check, repo) == "unknown"


def test_every_kind_has_a_handler() -> None:
    kinds = "env file config_key config_match command recent claude_env codex_trust manual"
    assert set(checks._HANDLERS) == {*kinds.split(), "any_of", "all_of"}


# -- items ---------------------------------------------------------------------------------


def _item(**values) -> Item:
    base = {"id": "demo", "title": "Demo", "level": "required", "checks": ({"file": "absent"},)}
    return Item(**{**base, **values})


def _judge(item: Item, root: Path | None, settings=DoctorConfig(), **device) -> str:
    return evaluate_item(item, Device(root, **device), settings).state


def test_item_states(home, repo, monkeypatch) -> None:
    owner = DoctorConfig("owner")
    assert _judge(_item(), repo) == "missing"
    assert _judge(_item(), repo, DoctorConfig(None, {"demo": "unused"})) == "skipped"
    assert _judge(_item(profile="owner"), repo) == "n/a"
    assert _judge(_item(profile="owner"), repo, owner) == "missing"
    assert _judge(_item(profile="owner"), None, owner) == "unknown"
    assert _judge(_item(scope="checkout"), None) == "n/a"
    monkeypatch.setattr(device_module, "os_name", lambda: "linux")
    assert _judge(_item(when={"os": ["macos"]}), repo) == "n/a"
    assert _judge(_item(when={"moon": "full"}), repo) == "unknown"


def test_conditions(home, repo) -> None:
    hook = _item(when={"any": [{"hook": "*", "agent": "codex"}]})
    assert _judge(hook, repo) == "n/a"
    assert _judge(hook, repo, extra_hooks=[("demo", "claude")]) == "n/a"
    assert _judge(hook, repo, extra_hooks=[("demo", "codex")]) == "missing"
    command = _item(when={"any": [{"command": "no-such-command-x"}]})
    assert _judge(command, repo) == "n/a"
    assert _judge(command, repo, assumed_commands=["no-such-command-x"]) == "missing"
    assert _judge(_item(when={"any": [{"planet": "mars"}]}), repo) == "unknown"


def test_note_items_are_conditional(home, repo) -> None:
    item = _item(level="optional", when={"note": "only if used"})
    result = evaluate_item(item, Device(repo), DoctorConfig())
    assert (result.state, result.conditional, result.shown) == ("missing", True, False)


def test_own_config_is_judged_where_it_is_read(home, repo) -> None:
    item = _item(id="skill-tools-config")
    assert _judge(item, repo) == "missing"
    _write(user_config_path(), "source:\n  type: local\n")
    assert _judge(item, repo) == "ok"


# -- registry file ---------------------------------------------------------------------------


def test_load_is_lenient_about_additions(repo) -> None:
    source = LocalSource(repo)
    assert load_device_setup(source) is None
    _write(
        repo / "registry/device-setup.yaml",
        "version: 1\nfuture: 1\nitems:\n"
        "  - {id: a, title: A, level: required, checks: [{new: 1}], future: 1}\n",
    )
    setup = load_device_setup(LocalSource(repo))
    assert setup is not None and [item.id for item in setup.items] == ["a"]


@pytest.mark.parametrize(
    "text", ["version: 2\nitems: []\n", "version: 1\n", "version: 1\nitems: [{id: a}]\n", "a: ["]
)
def test_load_rejects_what_it_cannot_use(repo, text) -> None:
    _write(repo / "registry/device-setup.yaml", text)
    with pytest.raises(CatalogError):
        load_device_setup(LocalSource(repo))


# -- related items -----------------------------------------------------------------------------


def test_related_items() -> None:
    items = [
        _item(id="runtime", when={"any": [{"hook": "*"}]}),
        _item(
            id="hook-key",
            when={"any": [{"hook": "summarize"}]},
            covers={"tools": ("aim",), "env": ("KEY",)},
        ),
        _item(id="aim-key", when={"any": [{"command": "aim"}]}, covers={"env": ("KEY",)}),
        _item(id="other", covers={"tools": ("tav",)}),
    ]

    def ids(**installed) -> list[tuple[str, bool]]:
        return [(item.id, assume) for item, assume in related_items(items, Installed(**installed))]

    assert ids(hooks=(("notify", "claude"),)) == [("runtime", False)]
    assert ids(hooks=(("summarize", "claude"),)) == [("runtime", False), ("hook-key", False)]
    assert ids(tools=("aim",)) == [("aim-key", False)]
    assert ids(skills=("x",), env=("KEY",)) == [("aim-key", True)]
    assert ids(skills=("x",), tools=("aim",), env=("KEY",)) == [("aim-key", False)]
    assert ids(tools=("unrelated",)) == []
