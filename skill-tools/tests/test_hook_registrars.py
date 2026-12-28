from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from skill_tools.config import HooksConfig
from skill_tools.hooks import registrars
from skill_tools.hooks.registrars import (
    RegistrationDocument,
    build_entry,
    entry_hash,
    install_dir_for,
    registration_file_for,
    supports_global,
)
from skill_tools.models import InstallError

PY = registrars._python_command()


def test_default_locations_and_claude_settings_file_switch() -> None:
    config = HooksConfig()
    assert install_dir_for("antigravity", config) == ".agents/hooks"
    assert install_dir_for("kilo", config) == ".kilo/plugin"
    assert registration_file_for("claude", config) == ".claude/settings.json"
    assert registration_file_for("kilo", config) is None
    local = HooksConfig(claude_settings_file="local", destinations={"codex": "tools/hooks"})
    assert registration_file_for("claude", local) == ".claude/settings.local.json"
    assert install_dir_for("codex", local) == "tools/hooks"


@pytest.mark.parametrize(
    ("platform", "expected"),
    [("win32", "python"), ("darwin", "python3"), ("linux", "python3")],
)
def test_python_command_follows_installing_os(platform: str, expected: str) -> None:
    assert registrars._python_command(platform) == expected


@pytest.mark.parametrize("python", ["python", "python3"])
def test_python_runner_uses_os_interpreter_for_non_codex_agents(
    monkeypatch: pytest.MonkeyPatch, python: str
) -> None:
    monkeypatch.setattr(registrars, "_python_command", lambda: python)

    claude = build_entry("claude", "python", ".claude/hooks/x.py", {"event": "Stop"})
    cursor = build_entry("cursor", "python", ".cursor/hooks/x.py", {"event": "stop"})
    antigravity = build_entry("antigravity", "python", ".agents/hooks/x.py", {"event": "Stop"})
    codex = build_entry("codex", "python", ".codex/hooks/x.py", {"event": "Stop"})

    assert claude["command"] == python
    assert cursor["command"] == f"{python} .cursor/hooks/x.py"
    assert antigravity["command"] == f"{python} .agents/hooks/x.py"
    # Codex keeps its own per-shell split regardless of the installing OS.
    assert codex["command"].startswith("python3 ")
    assert '-Command "python ' in codex["commandWindows"]


@pytest.mark.parametrize(
    ("runner", "command", "args"),
    [
        ("python", registrars._python_command(), ["${CLAUDE_PROJECT_DIR}/.claude/hooks/x.py"]),
        ("uv-script", "uv", ["run", "--script", "${CLAUDE_PROJECT_DIR}/.claude/hooks/x.py"]),
        (
            "uv-project",
            "uv",
            [
                "run",
                "--project",
                "${CLAUDE_PROJECT_DIR}",
                "${CLAUDE_PROJECT_DIR}/.claude/hooks/x.py",
            ],
        ),
    ],
)
def test_claude_entry_uses_command_and_args(runner: str, command: str, args: list[str]) -> None:
    entry = build_entry(
        "claude", runner, ".claude/hooks/x.py", {"event": "Stop", "matcher": "*", "timeout": 5}
    )

    assert entry == {"type": "command", "command": command, "args": args, "timeout": 5}


def test_codex_entry_anchors_on_git_top_level_for_both_shells() -> None:
    entry = build_entry(
        "codex", "python", ".codex/hooks/x.py", {"event": "SessionStart", "statusMessage": "hi"}
    )

    assert entry == {
        "type": "command",
        "command": 'python3 "$(git rev-parse --show-toplevel)/.codex/hooks/x.py"',
        "commandWindows": 'powershell -NoProfile -Command "python (Join-Path '
        "(git rev-parse --show-toplevel) '.codex/hooks/x.py')\"",
        "statusMessage": "hi",
    }
    uv = build_entry("codex", "uv-script", ".codex/hooks/x.py", {"event": "Stop"})
    assert uv["command"].startswith("uv run --script ")


def test_cursor_keeps_matcher_in_entry_and_adds_version() -> None:
    document = RegistrationDocument("cursor", ".cursor/hooks.json", None)
    entry = build_entry(
        "cursor", "python", ".cursor/hooks/x.py", {"event": "postToolUse", "matcher": "Read"}
    )
    document.add("x", "postToolUse", "Read", entry)

    assert entry == {
        "command": f"{registrars._python_command()} .cursor/hooks/x.py",
        "matcher": "Read",
    }
    assert json.loads(document.content()) == {"version": 1, "hooks": {"postToolUse": [entry]}}
    assert document.remove("x", "postToolUse", "Read", entry_hash(entry))
    assert document.content() is None


def test_antigravity_groups_only_matched_events_under_the_hook_name() -> None:
    document = RegistrationDocument("antigravity", ".agents/hooks.json", b'{"mine": {"Stop": []}}')
    matched = build_entry("antigravity", "python", ".agents/hooks/a_b.py", {"event": "PreToolUse"})
    plain = build_entry("antigravity", "python", ".agents/hooks/a_b.py", {"event": "Stop"})
    document.add("a_b", "PreToolUse", "run_command", matched)
    document.add("a_b", "Stop", None, plain)

    data = json.loads(document.content())
    assert data["mine"] == {"Stop": []}
    assert data["a-b"] == {
        "PreToolUse": [{"matcher": "run_command", "hooks": [matched]}],
        "Stop": [plain],
    }
    assert document.remove("a_b", "PreToolUse", "run_command", entry_hash(matched))
    assert document.remove("a_b", "Stop", None, entry_hash(plain))
    assert json.loads(document.content()) == {"mine": {"Stop": []}}


def test_claude_merges_into_existing_group_and_removes_only_its_entry() -> None:
    user = {"type": "command", "command": "echo mine"}
    raw = json.dumps(
        {"env": {"A": "1"}, "hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [user]}]}}
    ).encode()
    document = RegistrationDocument("claude", ".claude/settings.json", raw)
    ours = build_entry("claude", "python", ".claude/hooks/x.py", {"event": "PreToolUse"})

    document.add("x", "PreToolUse", "Read", ours)
    document.add("x", "CwdChanged", None, ours)
    data = json.loads(document.content())
    assert data["hooks"]["PreToolUse"] == [{"matcher": "Read", "hooks": [user, ours]}]
    assert data["hooks"]["CwdChanged"] == [{"hooks": [ours]}]

    assert document.remove("x", "PreToolUse", "Read", entry_hash(ours))
    assert document.remove("x", "CwdChanged", None, entry_hash(ours))
    assert not document.remove("x", "CwdChanged", None, entry_hash(ours))
    assert json.loads(document.content()) == json.loads(raw)


def test_edited_entry_is_not_removed() -> None:
    ours = build_entry("claude", "python", ".claude/hooks/x.py", {"event": "Stop"})
    edited = {**ours, "timeout": 99}
    raw = json.dumps({"hooks": {"Stop": [{"hooks": [edited]}]}}).encode()
    document = RegistrationDocument("claude", ".claude/settings.json", raw)

    assert not document.remove("x", "Stop", None, entry_hash(ours))
    assert document.foreign_commands(".claude/hooks/x.py", set()) == [
        f"{registrars._python_command()} ${{CLAUDE_PROJECT_DIR}}/.claude/hooks/x.py "
    ]
    assert document.foreign_commands(".claude/hooks/x.py", {entry_hash(edited)}) == []


@pytest.mark.parametrize("raw", [b'{\n  // comment\n  "hooks": {}\n}', b"[1]", b'{"hooks": []}'])
def test_unsupported_documents_are_rejected(raw: bytes) -> None:
    with pytest.raises(InstallError):
        document = RegistrationDocument("claude", ".claude/settings.json", raw)
        document.add("x", "Stop", None, {"type": "command", "command": "x"})


# --- remove -------------------------------------------------------------------

_TARGET = {"type": "command", "command": "target"}
_OTHER = {"type": "command", "command": "other"}
_LAST = {"type": "command", "command": "last"}


def _document(agent: str, events: list) -> RegistrationDocument:
    raw = json.dumps({"hooks": {"Stop": events}}).encode()
    return RegistrationDocument(agent, "hooks.json", raw)


@pytest.mark.parametrize("raw", [None, b'{"hooks": {}}'])
def test_remove_without_event_list_leaves_document_untouched(raw: bytes | None) -> None:
    document = RegistrationDocument("cursor", ".cursor/hooks.json", raw)
    before = json.loads(raw) if raw else {}

    assert document.remove("x", "Stop", None, entry_hash(_TARGET)) is False
    assert document.data == before
    assert document.changed is False


@pytest.mark.parametrize(
    ("agent", "events"),
    [
        ("cursor", []),
        ("claude", []),
        ("claude", [{"hooks": []}]),
        ("cursor", [_OTHER]),
        ("claude", [{"hooks": [_OTHER, _LAST]}]),
        ("claude", [{"matcher": "Write", "hooks": [_TARGET]}]),
        ("claude", ["text", {"hooks": "text"}, {"matcher": "Write"}]),
    ],
)
def test_remove_returns_false_when_nothing_matches(agent: str, events: list) -> None:
    document = _document(agent, events)

    assert document.remove("x", "Stop", None, entry_hash(_TARGET)) is False
    assert document.data == {"hooks": {"Stop": events}}
    assert document.changed is False


@pytest.mark.parametrize(
    ("agent", "events"),
    [("cursor", ["text"]), ("claude", [{"hooks": ["text"]}])],
)
def test_remove_never_matches_non_dict_entries(agent: str, events: list) -> None:
    document = _document(agent, events)

    assert document.remove("x", "Stop", None, entry_hash("text")) is False
    assert document.data == {"hooks": {"Stop": events}}


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ([_TARGET, _OTHER, _LAST], [_OTHER, _LAST]),
        ([_OTHER, _TARGET, _LAST], [_OTHER, _LAST]),
        ([_OTHER, _LAST, _TARGET], [_OTHER, _LAST]),
        ([_TARGET, _OTHER, _TARGET, "text"], [_TARGET, _OTHER, "text"]),
    ],
)
@pytest.mark.parametrize("grouped", [False, True])
def test_remove_deletes_only_the_last_match(grouped: bool, before: list, after: list) -> None:
    agent = "claude" if grouped else "cursor"
    document = _document(agent, [{"hooks": before}] if grouped else before)

    assert document.remove("x", "Stop", None, entry_hash(_TARGET)) is True
    expected = [{"hooks": after}] if grouped else after
    assert document.data == {"hooks": {"Stop": expected}}
    assert document.changed is True


def test_remove_searches_groups_from_the_end_and_skips_unusable_ones() -> None:
    earlier = {"matcher": "Read", "hooks": [_OTHER, _TARGET]}
    target = {"matcher": "Read", "hooks": [_TARGET]}
    tail = [
        {"matcher": "Read", "hooks": [_OTHER]},
        {"matcher": "Read", "hooks": []},
        {"matcher": "Read", "hooks": "text"},
        {"matcher": "Write", "hooks": [_TARGET]},
        {"hooks": [_TARGET]},
        "text",
    ]
    document = _document("claude", [earlier, target, *tail])

    assert document.remove("x", "Stop", "Read", entry_hash(_TARGET)) is True
    assert document.data == {"hooks": {"Stop": [earlier, *tail]}}


# --- --global -----------------------------------------------------------------


def test_global_locations_ignore_project_settings() -> None:
    config = HooksConfig(
        claude_settings_file="local",
        destinations={"claude": "tools/hooks"},
        global_destinations={"codex": ".codex/my-hooks"},
    )
    assert install_dir_for("claude", config, global_scope=True) == ".claude/hooks"
    assert install_dir_for("codex", config, global_scope=True) == ".codex/my-hooks"
    assert install_dir_for("kilo", config, global_scope=True) == ".config/kilo/plugin"
    assert install_dir_for("antigravity", config, global_scope=True) == ".gemini/config/hooks"
    assert registration_file_for("claude", config, global_scope=True) == ".claude/settings.json"
    assert registration_file_for("antigravity", config, global_scope=True) == (
        ".gemini/config/hooks.json"
    )
    assert registration_file_for("kilo", config, global_scope=True) is None
    assert supports_global("antigravity")


def test_global_claude_entry_uses_absolute_paths(tmp_path) -> None:
    home = tmp_path / "my home"
    home.mkdir()
    absolute = f"{home.resolve().as_posix()}/.claude/hooks/x.py"
    entry = build_entry("claude", "python", ".claude/hooks/x.py", {"event": "Stop"}, home=home)
    assert entry == {"type": "command", "command": PY, "args": [absolute]}
    project = build_entry(
        "claude", "uv-project", ".claude/hooks/x.py", {"event": "Stop"}, home=home
    )
    assert project["args"] == ["run", "--project", home.resolve().as_posix(), absolute]


def test_global_codex_entry_quotes_for_both_shells(tmp_path) -> None:
    home = tmp_path / "O'Neil home"
    home.mkdir()
    absolute = f"{home.resolve().as_posix()}/.codex/hooks/x.py"
    entry = build_entry("codex", "python", ".codex/hooks/x.py", {"event": "Stop"}, home=home)
    sh = "'" + absolute.replace("'", "'\\''") + "'"
    ps = "'" + absolute.replace("'", "''") + "'"
    assert entry == {
        "type": "command",
        "command": f"python3 {sh}",
        "commandWindows": f'powershell -NoProfile -Command "python {ps}"',
    }


def test_global_antigravity_entry_uses_absolute_path(tmp_path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    absolute = f"{home.resolve().as_posix()}/.gemini/config/hooks/x.py"
    entry = build_entry(
        "antigravity",
        "python",
        ".gemini/config/hooks/x.py",
        {"event": "PreInvocation"},
        home=home,
    )
    assert entry == {"type": "command", "command": f"{PY} {absolute}"}
    matched = build_entry(
        "antigravity",
        "python",
        ".gemini/config/hooks/x.py",
        {"event": "PreToolUse", "matcher": "view_file"},
        home=home,
    )
    assert matched["command"] == f"{PY} {absolute}"
    assert "matcher" not in matched


def test_global_cursor_entry_is_relative_to_dot_cursor(tmp_path) -> None:
    entry = build_entry(
        "cursor",
        "python",
        ".cursor/hooks/x.py",
        {"event": "stop", "matcher": "Read"},
        home=tmp_path,
    )
    assert entry == {"command": f"{PY} hooks/x.py", "matcher": "Read"}
    outside = build_entry("cursor", "python", "my hooks/x.py", {"event": "stop"}, home=tmp_path)
    assert outside == {"command": f'{PY} "{tmp_path.resolve().as_posix()}/my hooks/x.py"'}


def test_project_entries_keep_their_command_text() -> None:
    # Widening the quoting rules must not change (and so re-hash) plain project entries.
    entry = build_entry("cursor", "python", ".cursor/hooks/x.py", {"event": "stop"})
    assert entry == {"command": f"{PY} .cursor/hooks/x.py"}
    spaced = build_entry("antigravity", "python", "my hooks/x.py", {"event": "PreInvocation"})
    assert spaced["command"] == f'{PY} "my hooks/x.py"'
    with pytest.raises(InstallError, match="double quote"):
        build_entry("cursor", "python", 'a"b/x.py', {"event": "stop"})


def test_codex_entry_passes_async_through() -> None:
    entry = build_entry("codex", "python", ".codex/hooks/x.py", {"event": "Stop", "async": True})

    assert entry["async"] is True


# --- copilot --------------------------------------------------------------------


def test_copilot_locations() -> None:
    config = HooksConfig()
    assert install_dir_for("copilot", config) == ".github/hooks/agent-tooling"
    assert registration_file_for("copilot", config) == ".github/hooks/agent-tooling.json"
    assert install_dir_for("copilot", config, global_scope=True) == (".copilot/hooks/agent-tooling")
    assert registration_file_for("copilot", config, global_scope=True) == (
        ".copilot/hooks/agent-tooling.json"
    )
    assert supports_global("copilot")


def test_copilot_entry_is_flat_with_type_cwd_and_matcher() -> None:
    entry = build_entry(
        "copilot",
        "python",
        ".github/hooks/agent-tooling/notify.py",
        {"event": "notification", "matcher": "permission_prompt", "timeout": 5},
    )
    assert entry == {
        "type": "command",
        "command": f"{PY} .github/hooks/agent-tooling/notify.py",
        "cwd": ".",
        "matcher": "permission_prompt",
        "timeout": 5,
    }


def test_copilot_document_merges_with_foreign_entries_and_prunes() -> None:
    foreign = {"type": "command", "command": "echo mine"}
    raw = json.dumps({"version": 1, "hooks": {"agentStop": [foreign]}}).encode()
    document = RegistrationDocument("copilot", ".github/hooks/agent-tooling.json", raw)
    stop = build_entry(
        "copilot", "python", ".github/hooks/agent-tooling/n.py", {"event": "agentStop"}
    )
    start = build_entry(
        "copilot", "python", ".github/hooks/agent-tooling/n.py", {"event": "sessionStart"}
    )
    document.add("n", "agentStop", None, stop)
    document.add("n", "sessionStart", None, start)
    assert json.loads(document.content()) == {
        "version": 1,
        "hooks": {"agentStop": [foreign, stop], "sessionStart": [start]},
    }
    assert document.remove("n", "agentStop", None, entry_hash(stop))
    assert document.remove("n", "sessionStart", None, entry_hash(start))
    assert json.loads(document.content()) == {"version": 1, "hooks": {"agentStop": [foreign]}}

    fresh = RegistrationDocument("copilot", ".github/hooks/agent-tooling.json", None)
    fresh.add("n", "sessionStart", None, start)
    assert json.loads(fresh.content())["version"] == 1
    assert fresh.remove("n", "sessionStart", None, entry_hash(start))
    assert fresh.content() is None


def test_global_copilot_entry_uses_absolute_path_without_cwd(tmp_path) -> None:
    home = tmp_path / "my home"
    home.mkdir()
    absolute = f"{home.resolve().as_posix()}/.copilot/hooks/agent-tooling/x.py"
    entry = build_entry(
        "copilot",
        "python",
        ".copilot/hooks/agent-tooling/x.py",
        {"event": "notification", "matcher": "elicitation_dialog"},
        home=home,
    )
    assert entry == {
        "type": "command",
        "command": f'{PY} "{absolute}"',
        "matcher": "elicitation_dialog",
    }


# --- a hook that cannot start ---------------------------------------------------

# agent-hook-kit builds the same commands for its `snippet` and cannot import this package.
# KIT/tests/test_registration.py holds the same values: change both.
GUARD = (
    "import os,sys;p=sys.argv[1];del sys.argv[0];sys.path[0]=os.path.dirname(p);"
    "os.path.isfile(p) or sys.exit('hook file not found: '+p);"
    "import runpy;runpy.run_path(p,run_name='__main__')"
)
GUARD_EXIT_0 = (
    "import os,sys;p=sys.argv[1];del sys.argv[0];sys.path[0]=os.path.dirname(p);"
    "os.path.isfile(p) or sys.exit(print('hook file not found: '+p,file=sys.stderr));"
    "import runpy;runpy.run_path(p,run_name='__main__')"
)
UV_GUARD = (
    "import os,sys;del sys.path[0];import subprocess;p=sys.argv[-1];"
    "os.path.isfile(p) or sys.exit('hook file not found: '+p);"
    "sys.exit(subprocess.call(sys.argv[1:]) and 1)"
)
NOT_FOR_COPILOT = {"bash": "exit 0", "powershell": "exit 0"}
CODEX_WINDOWS = (
    'powershell -NoProfile -Command "python (Join-Path (git rev-parse --show-toplevel) '
    "'hooks/x.py')\""
)
PASS_ENTRIES = {
    ("claude", "darwin"): {
        "type": "command",
        "command": "python3",
        "args": ["-c", GUARD, "${CLAUDE_PROJECT_DIR}/hooks/x.py"],
        **NOT_FOR_COPILOT,
    },
    ("claude", "win32"): {
        "type": "command",
        "command": "python",
        "args": ["-c", GUARD, "${CLAUDE_PROJECT_DIR}/hooks/x.py"],
        **NOT_FOR_COPILOT,
    },
    ("codex", "darwin"): {
        "type": "command",
        "command": 'python3 "$(git rev-parse --show-toplevel)/hooks/x.py" || exit 1',
        "commandWindows": CODEX_WINDOWS,
    },
    ("codex", "win32"): {
        "type": "command",
        "command": 'python3 "$(git rev-parse --show-toplevel)/hooks/x.py" || exit 1',
        "commandWindows": CODEX_WINDOWS,
    },
    ("cursor", "darwin"): {"command": "python3 hooks/x.py || exit 1"},
    ("cursor", "win32"): {"command": f'python -c "{GUARD}" hooks/x.py'},
    ("antigravity", "darwin"): {"type": "command", "command": "python3 hooks/x.py"},
    ("antigravity", "win32"): {"type": "command", "command": "python hooks/x.py"},
    ("copilot", "darwin"): {
        "type": "command",
        "command": "python3 hooks/x.py || exit 0",
        "cwd": ".",
    },
    ("copilot", "win32"): {
        "type": "command",
        "command": f'python -c "{GUARD_EXIT_0}" hooks/x.py',
        "cwd": ".",
    },
}


@pytest.mark.parametrize(("agent", "platform"), PASS_ENTRIES)
def test_pass_entries(monkeypatch: pytest.MonkeyPatch, agent: str, platform: str) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    entry = build_entry(agent, "python", "hooks/x.py", {"event": "e"}, on_error="pass")
    assert entry == PASS_ENTRIES[agent, platform]


@pytest.mark.parametrize("agent", ["claude", "codex", "cursor", "antigravity", "copilot"])
@pytest.mark.parametrize("runner", ["python", "uv-script", "uv-project"])
def test_deny_entries_keep_the_plain_command(agent: str, runner: str) -> None:
    plain = build_entry(agent, runner, "hooks/x.py", {"event": "e"})
    deny = build_entry(agent, runner, "hooks/x.py", {"event": "e"}, on_error="deny")
    assert deny == ({**plain, **NOT_FOR_COPILOT} if agent == "claude" else plain)


def test_pass_entries_of_the_uv_runners(monkeypatch: pytest.MonkeyPatch) -> None:
    def entry(agent: str, runner: str) -> dict:
        return build_entry(agent, runner, "hooks/x.py", {"event": "e"}, on_error="pass")

    monkeypatch.setattr(sys, "platform", "linux")
    root = "${CLAUDE_PROJECT_DIR}"
    claude = entry("claude", "uv-project")
    assert claude["command"] == "python3"
    assert claude["args"] == ["-c", UV_GUARD, "uv", "run", "--project", root, f"{root}/hooks/x.py"]
    assert entry("cursor", "uv-script")["command"] == "uv run --script hooks/x.py || exit 1"
    monkeypatch.setattr(sys, "platform", "win32")
    assert entry("cursor", "uv-script")["command"] == (
        f'python -c "{UV_GUARD}" uv run --script hooks/x.py'
    )
    assert 'and 0)" uv run' in entry("copilot", "uv-script")["command"]


HOOK = "import json, sys\nprint(json.dumps([sys.argv, __file__, __name__, json.load(sys.stdin)]))\n"


def _start(entry: dict, root: Path) -> subprocess.CompletedProcess[str]:
    """Run an entry the way the agent does: with ``args`` directly, else in a shell."""

    command: str | list[str] = entry["command"]
    if "args" in entry:
        words = [entry["command"], *entry["args"]]
        command = [word.replace("${CLAUDE_PROJECT_DIR}", str(root)) for word in words]
    return subprocess.run(
        command,
        shell=isinstance(command, str),
        cwd=root,
        input='{"a": true}',
        capture_output=True,
        text=True,
    )


@pytest.mark.skipif(sys.platform == "win32", reason="runs the commands in a POSIX shell")
@pytest.mark.parametrize("scope", ["project", "global"])
@pytest.mark.parametrize(
    ("agent", "windows", "missing"),
    [
        ("claude", False, 1),
        ("codex", False, 1),
        ("cursor", False, 1),
        ("copilot", False, 0),
        ("cursor", True, 1),
        ("copilot", True, 0),
    ],
)
def test_a_missing_file_does_not_block(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    agent: str,
    windows: bool,
    missing: int,
    scope: str,
) -> None:
    root = tmp_path / "my repo"
    hook = root / "my hooks" / "x.py"
    hook.parent.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    # With ``-c`` the working folder would come first in the search path.
    (root / "json.py").write_text("raise SystemExit(2)\n", encoding="utf-8")
    (root / "runpy.py").write_text("raise SystemExit(2)\n", encoding="utf-8")
    home = root if scope == "global" else None
    if windows:
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(registrars, "_python_command", lambda: "python3")
    entry = build_entry(
        agent, "python", "my hooks/x.py", {"event": "e"}, home=home, on_error="pass"
    )
    denying = build_entry(
        agent, "python", "my hooks/x.py", {"event": "e"}, home=home, on_error="deny"
    )
    monkeypatch.undo()

    result = _start(entry, root)
    assert (result.returncode, result.stdout) == (missing, "")
    assert "x.py" in result.stderr
    assert _start(denying, root).returncode == 2

    hook.write_text(HOOK, encoding="utf-8")
    result = _start(entry, root)
    assert result.returncode == 0, result.stderr
    argv, file, name, payload = json.loads(result.stdout)
    assert (len(argv), name, payload) == (1, "__main__", {"a": True})
    assert Path(root, argv[0]).resolve() == Path(root, file).resolve() == hook.resolve()


@pytest.mark.skipif(sys.platform == "win32", reason="puts a shell script named uv on PATH")
def test_a_failing_uv_does_not_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    uv = tmp_path / "bin" / "uv"
    uv.parent.mkdir()
    uv.write_text('#!/bin/sh\necho "$@"\nexit 2\n', encoding="utf-8")
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", f"{uv.parent}{os.pathsep}{os.environ['PATH']}")
    entry = build_entry("claude", "uv-script", "x.py", {"event": "e"}, on_error="pass")
    (tmp_path / "subprocess.py").write_text("raise SystemExit(2)\n", encoding="utf-8")

    assert (_start(entry, tmp_path).returncode, _start(entry, tmp_path).stdout) == (1, "")
    (tmp_path / "x.py").write_text("", encoding="utf-8")
    started = _start(entry, tmp_path)
    assert (started.returncode, started.stdout) == (1, f"run --script {tmp_path}/x.py\n")
