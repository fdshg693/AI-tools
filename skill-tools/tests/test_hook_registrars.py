from __future__ import annotations

import json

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
