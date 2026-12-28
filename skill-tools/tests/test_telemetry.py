"""Usage records: what is queued, when it is sent, and that it never disturbs a command."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from skill_tools import telemetry
from skill_tools.cli import main
from skill_tools.config import (
    default_config_text,
    load_config,
    telemetry_dir,
    telemetry_settings,
    user_config_path,
)
from skill_tools.feedback.records import FbRecord
from skill_tools.models import ConfigError
from skill_tools.projects import Event, read_events
from skill_tools.telemetry import identity, outbox, transport
from skill_tools.telemetry.records import (
    BODY_MAX_BYTES,
    RECORD_MAX_BYTES,
    clean_user,
    encode,
    event_record,
    feedback_record,
)
from skill_tools.telemetry.transport import Reply

ALPHA = "plugins/one/skills/alpha/SKILL.md"
INSTALL_ID = "00000000-0000-4000-8000-000000000000"


class FakeApi:
    """Stands in for ``transport.post``: records requests and gives a set reply."""

    def __init__(self) -> None:
        self.reply: Reply | None = Reply(202, b'{"accepted":1,"duplicate":0,"rejected":[]}')
        self.requests: list[list[dict]] = []

    def __call__(self, endpoint, key, records):
        self.requests.append(records)
        return self.reply


OPTED_IN = "telemetry: {enabled: true}\n"


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeApi:
    """No environment switch, and a global config that opts in; tests may rewrite it."""

    _write_global(OPTED_IN)
    monkeypatch.delenv("SKILL_TOOLS_TELEMETRY_DISABLE")
    monkeypatch.delenv("CI", raising=False)
    fake = FakeApi()
    monkeypatch.setattr(transport, "post", fake)
    return fake


@pytest.fixture
def consented(api: FakeApi) -> FakeApi:
    outbox.write_state({"consented_at": 1})
    return api


@pytest.fixture
def env(tmp_path: Path, monkeypatch, make_repo, make_hook_repo, hook_catalog, write_config):
    source = make_hook_repo(make_repo(tmp_path / "source"), hook_catalog)
    _set_version(source, "1.2.0")
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(tmp_path / "fb"))
    return source, project, write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")


def _set_version(source: Path, version: str) -> None:
    (source / ALPHA).write_text(
        f"---\nname: alpha\ndescription: d\nmeta:\n  version: {version}\n---\n", encoding="utf-8"
    )


def _run(env, *argv: str) -> int:
    _, project, config = env
    return main([*argv[:2], "--config", str(config), *argv[2:]], cwd=project)


def _waiting() -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in outbox.pending()]


def _sent() -> list[dict]:
    path = telemetry_dir() / "sent.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _write_global(text: str) -> None:
    path = user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _queue(count: int = 1) -> list[str]:
    """Queue ``count`` events with distinct ages; their ids, oldest first."""

    ids = []
    for number in range(count):
        record = event_record(
            Event("skill", "install", f"skill-{number}", "global", at=1.0), INSTALL_ID, None
        )
        outbox.add(record)
        os.utime(outbox.outbox_dir() / f"{record['id']}.json", (1000 + number, 1000 + number))
        ids.append(record["id"])
    return ids


# --- settings ---------------------------------------------------------------


@pytest.mark.parametrize("text", [None, "", "telemetry: {user: me}\n"])
def test_off_by_default_and_not_written_by_config_init(api, text) -> None:
    if text is None:
        user_config_path().unlink()
    else:
        _write_global(text)
    settings = telemetry_settings()
    assert (settings.enabled, settings.reason, settings.undecided) == (False, "default", True)
    assert "telemetry" not in default_config_text()


@pytest.mark.parametrize(
    ("name", "value", "enabled"),
    [
        ("SKILL_TOOLS_TELEMETRY_DISABLE", "1", False),
        ("SKILL_TOOLS_TELEMETRY_DISABLE", "0", True),
        ("CI", "true", False),
        ("CI", "false", True),
        ("SKILL_TOOLS_TELEMETRY_ENDPOINT", "file:///etc/passwd", False),
    ],
)
def test_environment_switches(api, monkeypatch, name, value, enabled) -> None:
    monkeypatch.setenv(name, value)
    settings = telemetry_settings()
    assert (settings.enabled, settings.undecided) == (enabled, False)


def test_the_global_config_and_environment_set_the_values(api, monkeypatch) -> None:
    _write_global("telemetry:\n  enabled: true\n  user: me\n  endpoint: https://a.example/x\n")
    settings = telemetry_settings()
    assert (settings.reason, settings.user, settings.endpoint) == (
        "global config",
        "me",
        "https://a.example/x",
    )
    monkeypatch.setenv("SKILL_TOOLS_TELEMETRY_ENDPOINT", "https://b.example/y")
    monkeypatch.setenv("SKILL_TOOLS_TELEMETRY_KEY", "k")
    settings = telemetry_settings()
    assert (settings.endpoint, settings.key) == ("https://b.example/y", "k")


@pytest.mark.parametrize("text", ["telemetry: [", "telemetry: {enabled: 'no'}\n"])
def test_a_broken_global_config_turns_sending_off(api, text) -> None:
    _write_global(text)
    settings = telemetry_settings()
    assert (settings.enabled, settings.undecided) == (False, False)


@pytest.mark.parametrize(
    "value", ["yes", "{enabled: 1}", "{user: 3}", "{endpoint: 'ftp://x'}", "{other: 1}"]
)
def test_invalid_values_are_config_errors(tmp_path: Path, value: str) -> None:
    _write_global(f"telemetry: {value}\n")
    with pytest.raises(ConfigError, match="telemetry"):
        load_config(cwd=tmp_path)


def test_a_project_config_cannot_set_telemetry(api, tmp_path: Path) -> None:
    (tmp_path / "skill-tools.yaml").write_text(OPTED_IN, encoding="utf-8")
    _write_global("")
    assert any("`telemetry`" in warning for warning in load_config(cwd=tmp_path).warnings)
    assert telemetry_settings().enabled is False


def test_config_show_reports_the_state(env, api, capsys) -> None:
    _write_global("telemetry: {enabled: false, user: me}\n")
    _queue(2)
    assert _run(env, "config", "show") == 0
    out = capsys.readouterr().out
    assert "telemetry.enabled: false (global config)" in out
    assert "telemetry.user: me" in out
    assert "telemetry.outbox: 2 waiting" in out


# --- records ----------------------------------------------------------------


def test_the_user_is_cleaned() -> None:
    assert clean_user(" a\x00\nb ") == "ab"
    assert clean_user("あ" * 100) == "あ" * 64
    assert clean_user("\t") is None


def test_a_project_is_sent_as_a_salted_hash(tmp_path: Path) -> None:
    event = Event("skill", "install", ALPHA, "project", at=12.9, root=tmp_path)
    record = event_record(event, INSTALL_ID, None)
    other = event_record(event, INSTALL_ID.replace("8000", "9000"), None)
    assert record["at"] == 12
    assert re.fullmatch(r"[0-9a-f]{16}", record["project"])
    assert record["project"] != other["project"]
    assert tmp_path.name not in json.dumps(record)


@pytest.mark.parametrize("char", ["あ", "\x01", "\n"])
def test_a_long_feedback_body_is_cut_to_fit(char: str) -> None:
    feedback = FbRecord(Path("x"), "skill", "alpha", {"title": ""}, char * 50_000, legacy=False)
    record = feedback_record(feedback, "local", INSTALL_ID, None)
    assert record["body_truncated"] is True
    assert 0 < len(record["body"].encode("utf-8")) <= BODY_MAX_BYTES
    assert len(encode(record)) <= RECORD_MAX_BYTES
    assert record["title"]


@pytest.mark.parametrize("file_id", [None, "not-a-uuid", INSTALL_ID.upper() + "x"])
def test_feedback_without_a_usable_id_gets_a_new_one(file_id: str | None) -> None:
    feedback = FbRecord(Path("x"), "skill", "alpha", {"id": file_id}, "body", legacy=False)
    record = feedback_record(feedback, "local", INSTALL_ID, None)
    assert re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", record["id"])


def test_feedback_is_sent_with_the_id_of_its_file() -> None:
    file_id = "0b9f3c52-6c1d-4f0e-9a57-3d2b8f1e4c60"
    feedback = FbRecord(Path("x"), "skill", "alpha", {"id": file_id}, "body", legacy=False)
    assert feedback_record(feedback, "local", INSTALL_ID, None)["id"] == file_id


def test_the_repository_feedback_was_written_in_is_not_sent() -> None:
    frontmatter = {"title": "t", "from": "owner/private-repo"}
    feedback = FbRecord(Path("x"), "skill", "alpha", frontmatter, "body", legacy=False)
    record = feedback_record(feedback, "local", INSTALL_ID, None)
    assert "from" not in record
    assert b"private-repo" not in encode(record)


# --- what commands queue ----------------------------------------------------


def test_skill_operations_are_queued_with_their_version(env, api) -> None:
    api.reply = None
    source, _, _ = env
    assert _run(env, "skills", "install", "alpha") == 0
    _set_version(source, "1.3.0")
    assert _run(env, "skills", "update") == 0
    assert main(["skills", "remove", "alpha"], cwd=env[1]) == 0

    expected = [("install", "1.2.0"), ("update", "1.3.0"), ("remove", "1.3.0")]
    assert sorted((r["operation"], r["version"]) for r in _waiting()) == sorted(expected)
    assert [(e.operation, e.version) for e in read_events()] == expected
    assert {r["target"] for r in _waiting()} == {ALPHA}
    assert {r["source"] for r in _waiting()} == {"local"}


def test_store_updates_carry_the_new_version(env, api) -> None:
    source, _, _ = env
    assert _run(env, "skills", "install", "--mode", "link", "alpha") == 0
    _set_version(source, "1.3.0")
    api.reply = None
    assert _run(env, "store", "update") == 0
    event = read_events()[-1]
    assert (event.scope, event.version) == ("store", "1.3.0")


def test_hooks_are_queued(env, api) -> None:
    api.reply = None
    assert _run(env, "hooks", "install", "nested_rules", "--agent", "claude") == 0
    (record,) = _waiting()
    assert (record["kind"], record["target"], record["agent"]) == ("hook", "nested_rules", "claude")


def test_dry_run_and_failures_queue_nothing(env, api) -> None:
    assert _run(env, "skills", "install", "--dry-run", "alpha") == 0
    assert _run(env, "skills", "install", "missing") != 0
    assert _waiting() == []
    assert not outbox.outbox_dir().exists()


def test_local_recording_and_telemetry_are_independent(env, api, monkeypatch) -> None:
    api.reply = None
    monkeypatch.setenv("SKILL_TOOLS_PROJECTS_DISABLE", "1")
    assert _run(env, "skills", "install", "alpha") == 0
    assert read_events() == ()
    assert len(_waiting()) == 1


def test_turned_off_nothing_is_queued_or_sent(env, consented, monkeypatch) -> None:
    _queue()
    monkeypatch.setenv("SKILL_TOOLS_TELEMETRY_DISABLE", "1")
    assert _run(env, "skills", "install", "alpha") == 0
    assert len(_waiting()) == 1
    assert consented.requests == []
    assert len(read_events()) == 1


def test_feedback_is_queued_without_local_paths(env, api, tmp_path: Path) -> None:
    api.reply = None
    _write_global("telemetry: {enabled: true, user: me}\n")
    argv = ["alpha", "--kind", "skill", "--title", "題", "--text", "本文"]
    assert _run(env, "feedback", "add", *argv) == 0
    (record,) = _waiting()
    assert (record["type"], record["kind"], record["target"]) == ("fb", "skill", ALPHA)
    assert (record["title"], record["body"], record["body_truncated"]) == ("題", "本文", False)
    assert (record["folder"], record["version"], record["user"]) == ("alpha", "1.2.0", "me")
    assert str(tmp_path) not in json.dumps(record, ensure_ascii=False)


def _add_feedback(env, capsys) -> tuple[str | None, str]:
    """``(name in the sent record, stderr)`` of one `feedback add`."""

    assert _run(env, "feedback", "add", "alpha", "--text", "body") == 0
    record = _waiting()[-1] if _waiting() else None
    assert record is not None
    for path in outbox.pending():
        path.unlink()
    return record["user"], capsys.readouterr().err


@pytest.fixture
def git_name(api, isolated_git_config: Path) -> Path:
    """A global Git config whose name is in an included file; nothing is sent, so it waits."""

    api.reply = None
    isolated_git_config.write_text("[include]\n\tpath = included\n", encoding="utf-8")
    included = isolated_git_config.with_name("included")
    included.write_text("[user]\n\tname = Git 名\n\temail = a@b.example\n", encoding="utf-8")
    return isolated_git_config


def test_the_git_name_is_announced_before_it_is_sent(env, git_name, capsys) -> None:
    name, err = _add_feedback(env, capsys)
    assert name is None
    assert err.count("note:") == 1
    assert '"Git 名"' in err
    assert str(user_config_path()) in err
    assert _add_feedback(env, capsys) == ("Git 名", "")
    # Events still carry only telemetry.user.
    assert _run(env, "skills", "install", "alpha") == 0
    (event,) = _waiting()
    assert (event["type"], event["user"]) == ("event", None)


@pytest.mark.parametrize(
    ("user", "sent"), [("me", "me"), ('""', None), ('"  "', None), ("'\t'", None)]
)
def test_the_setting_wins_over_the_git_name(env, git_name, capsys, monkeypatch, user, sent) -> None:
    monkeypatch.setattr(identity.subprocess, "run", _no_name_lookup)
    _write_global(f"telemetry: {{enabled: true, user: {user}}}\n")
    assert _add_feedback(env, capsys) == (sent, "")


def test_an_empty_yaml_value_is_not_a_refusal(env, git_name, capsys) -> None:
    _write_global("telemetry:\n  enabled: true\n  user:\n")
    assert "note:" in _add_feedback(env, capsys)[1]
    assert _add_feedback(env, capsys)[0] == "Git 名"


def test_the_name_of_the_repository_is_not_used(env, git_name, capsys) -> None:
    project = env[1]
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    subprocess.run(["git", "-C", str(project), "config", "user.name", "work"], check=True)
    work = git_name.with_name("work")
    work.write_text("[user]\n\tname = conditional\n", encoding="utf-8")
    with git_name.open("a", encoding="utf-8") as handle:
        handle.write(f'[includeIf "gitdir:{project.resolve().as_posix()}/"]\n\tpath = work\n')
    _add_feedback(env, capsys)
    assert _add_feedback(env, capsys)[0] == "Git 名"


def test_without_a_git_name_feedback_is_anonymous(env, api, capsys) -> None:
    api.reply = None
    assert _add_feedback(env, capsys) == (None, "")


@pytest.mark.parametrize(
    "failure", [FileNotFoundError("git"), subprocess.TimeoutExpired("git", 2), PermissionError()]
)
def test_a_failing_git_does_not_stop_the_feedback(
    env, git_name, capsys, monkeypatch, failure
) -> None:
    real = subprocess.run

    def run(command, *args, **kwargs):
        if "user.name" not in command:
            return real(command, *args, **kwargs)
        assert kwargs["timeout"] == identity.GIT_TIMEOUT_SECONDS
        raise failure

    monkeypatch.setattr(identity.subprocess, "run", run)
    assert _add_feedback(env, capsys) == (None, "")


def _no_name_lookup(command, *args, _real=subprocess.run, **kwargs):
    assert "user.name" not in command
    return _real(command, *args, **kwargs)


@pytest.mark.parametrize("text", ["", "telemetry: {enabled: false}\n"])
def test_without_consent_git_is_not_asked(env, git_name, capsys, monkeypatch, text) -> None:
    monkeypatch.setattr(identity.subprocess, "run", _no_name_lookup)
    _write_global(text)
    assert _run(env, "feedback", "add", "alpha", "--text", "body") == 0
    assert _waiting() == []
    assert "Git" not in capsys.readouterr().err
    assert _run(env, "config", "show") == 0
    assert "telemetry.user: (not set; once sending is on" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (OPTED_IN, "Git 名 (global Git user.name; sent with feedback only)"),
        ("telemetry: {enabled: true, user: me}\n", "me (global config)"),
        ("telemetry: {enabled: true, user: ''}\n", "(anonymous: global config)"),
    ],
)
def test_config_show_tells_the_name_and_its_origin(env, git_name, capsys, text, shown) -> None:
    _write_global(text)
    assert _run(env, "config", "show") == 0
    assert f"telemetry.user: {shown}\n" in capsys.readouterr().out
    assert "git_name_told_at" not in outbox.read_state()


def test_a_notice_that_cannot_be_shown_keeps_the_name_back(git_name, monkeypatch) -> None:
    class Closed:
        def write(self, text: str) -> int:
            raise ValueError("closed")

    settings = telemetry_settings()
    monkeypatch.setattr("sys.stderr", Closed())
    assert identity.name_for_feedback(settings) is None
    assert identity.name_for_feedback(settings) is None


def test_templates_are_queued_in_the_shape_the_api_accepts(
    template_project, api, monkeypatch
) -> None:
    project = template_project
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(project.tmp_path / "fb"))
    api.reply = None
    assert project.templates("install", "plans")[0] == 0
    assert project.run("feedback", "add", "plans", "--text", "body")[0] == 0
    records = {record["type"]: record for record in _waiting()}
    event, feedback = records["event"], records["fb"]
    assert (event["kind"], event["operation"], event["target"], event["version"]) == (
        "template",
        "install",
        "plans",
        "1.0.0",
    )
    assert (event["scope"], event["mode"], event["agent"]) == ("project", None, None)
    assert re.fullmatch(r"[0-9a-f]{16}", event["project"])
    assert (feedback["kind"], feedback["target"], feedback["folder"]) == (
        "template",
        "plans",
        "plans",
    )
    assert (feedback["version"], feedback["installed_version"]) == ("1.0.0", "1.0.0")
    assert project.tmp_path.name not in json.dumps(records)

    monkeypatch.setenv("SKILL_TOOLS_TELEMETRY_DISABLE", "1")
    assert project.templates("remove", "plans")[0] == 0
    assert len(_waiting()) == 2


# --- sending ----------------------------------------------------------------


def test_with_consent_the_first_record_is_sent_at_once(env, api, capsys) -> None:
    assert _run(env, "skills", "install", "alpha") == 0
    assert "note:" not in capsys.readouterr().err
    ((record,),) = api.requests
    assert record["target"] == ALPHA
    assert _waiting() == []
    assert [(e["status"], e["record"]) for e in _sent()] == [("sent", record)]

    assert _run(env, "skills", "list") == 0
    assert len(api.requests) == 1


def test_one_command_sends_one_small_batch_oldest_first(consented) -> None:
    ids = _queue(12)
    telemetry.finish()
    assert [[r["id"] for r in request] for request in consented.requests] == [ids[:10]]
    telemetry.finish()
    assert [r["id"] for r in consented.requests[1]] == ids[10:]


def test_a_batch_stays_below_the_size_limit(consented) -> None:
    feedback = FbRecord(Path("x"), "skill", "a", {"title": "t"}, "a" * 40_000, legacy=False)
    for _ in range(3):
        outbox.add(feedback_record(feedback, None, INSTALL_ID, None))
    telemetry.finish()
    (request,) = consented.requests
    assert len(request) == 1
    assert len(encode({"records": request})) <= 64 * 1024
    assert len(_waiting()) == 2


def test_rejected_records_are_not_sent_again(consented) -> None:
    ids = _queue(2)
    rejected = [{"index": 1, "id": ids[1], "error": "kind: unsupported"}]
    consented.reply = Reply(202, json.dumps({"rejected": rejected}).encode())
    telemetry.finish()
    assert _waiting() == []
    assert [(e["status"], e.get("error")) for e in _sent()] == [
        ("sent", None),
        ("rejected", "kind: unsupported"),
    ]


@pytest.mark.parametrize("status", [400, 413])
def test_a_refused_request_is_dropped(consented, status: int) -> None:
    _queue()
    consented.reply = Reply(status)
    telemetry.finish()
    assert _waiting() == []
    assert _sent()[0]["status"] == "rejected"


@pytest.mark.parametrize("reply", [None, Reply(200), Reply(403), Reply(429), Reply(500)])
def test_other_failures_keep_the_records_and_back_off(consented, monkeypatch, reply) -> None:
    _queue()
    before = _waiting()
    consented.reply = reply
    telemetry.finish()
    telemetry.finish()
    assert len(consented.requests) == 1
    assert _waiting() == before

    later = time.time() + telemetry.BACKOFF_SECONDS + 1
    monkeypatch.setattr(telemetry.time, "time", lambda: later)
    consented.reply = Reply(202, b"{}")
    telemetry.finish()
    assert consented.requests[1] == before
    assert _waiting() == []


def test_a_failure_changes_neither_exit_code_nor_output(
    env, consented, monkeypatch, capsys
) -> None:
    def explode(*_):
        raise RuntimeError("boom")

    monkeypatch.setattr(transport, "post", explode)
    assert _run(env, "skills", "install", "alpha") == 0
    assert "boom" not in capsys.readouterr().err


def test_an_unwritable_state_directory_is_ignored(env, api) -> None:
    telemetry_dir().parent.mkdir(parents=True, exist_ok=True)
    telemetry_dir().write_text("a file", encoding="utf-8")
    assert _run(env, "skills", "install", "alpha") == 0
    assert api.requests == []


# --- consent ----------------------------------------------------------------

NOTE = "sends no usage records unless you opt in"


@pytest.mark.parametrize(
    ("config", "ci", "told", "requests", "waiting"),
    [
        (None, False, True, 0, 0),
        (OPTED_IN, False, False, 1, 0),
        ("telemetry: {enabled: false}\n", False, False, 0, 1),
        ("telemetry: [", False, False, 0, 1),
        (OPTED_IN, True, False, 0, 1),
        (None, True, False, 0, 1),
    ],
    ids=["unset", "true", "false", "broken", "ci", "unset-in-ci"],
)
def test_each_state_after_consent(
    api, monkeypatch, capsys, config, ci, told, requests, waiting
) -> None:
    """One record waits from a time with consent; then the config or environment changes."""

    outbox.write_state({"consented_at": 1})
    _queue()
    if config is None:
        user_config_path().unlink()
    else:
        _write_global(config)
    if ci:
        monkeypatch.setenv("CI", "true")
    for _ in range(2):
        telemetry.queue_event(Event("skill", "install", ALPHA, "global", at=1.0))
        telemetry.finish()
    assert capsys.readouterr().err.count(NOTE) == int(told)
    assert len(api.requests) == (2 if requests else 0)
    assert len(_waiting()) == waiting
    assert ("consented_at" in outbox.read_state()) is not told


def test_an_update_from_sending_by_default_stops_and_tells(env, api, capsys) -> None:
    user_config_path().unlink()
    outbox.write_state({"notified_at": 1, "retry_at": 2})
    _queue(2)
    assert _run(env, "skills", "install", "alpha") == 0
    assert NOTE in capsys.readouterr().err
    assert (_waiting(), api.requests, _sent()) == ([], [], [])
    assert _run(env, "skills", "list") == 0
    assert NOTE not in capsys.readouterr().err
    assert len(read_events()) == 1


def test_records_from_before_consent_are_never_sent(env, api) -> None:
    outbox.write_state({"notified_at": 1})
    old = _queue(2)
    assert _run(env, "skills", "install", "alpha") == 0
    ((record,),) = api.requests
    assert record["id"] not in old
    assert _waiting() == []


def test_nothing_is_sent_while_an_older_record_cannot_be_dropped(api, monkeypatch) -> None:
    _queue()

    def refuse(*_, **__):
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", refuse)
        telemetry.queue_event(Event("skill", "install", ALPHA, "global", at=1.0))
        telemetry.finish()
    assert api.requests == []
    assert "consented_at" not in outbox.read_state()
    assert len(_waiting()) == 1


# --- outbox -----------------------------------------------------------------


def test_the_oldest_records_beyond_the_limit_are_dropped(consented, monkeypatch) -> None:
    monkeypatch.setattr(outbox, "MAX_PENDING", 2)
    ids = _queue(3)
    telemetry.finish()
    assert [r["id"] for r in consented.requests[0]] == ids[1:]


def test_damaged_files_do_not_block_the_outbox(consented) -> None:
    ids = _queue()
    (outbox.outbox_dir() / "broken.json").write_text("{", encoding="utf-8")
    telemetry.finish()
    assert [r["id"] for r in consented.requests[0]] == ids
    assert outbox.pending_count() == 0


def test_the_install_id_is_kept_and_repaired(api) -> None:
    results: list[str] = []
    threads = [threading.Thread(target=lambda: results.append(outbox.install_id())) for _ in "1234"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(results)) == 1
    assert outbox.install_id() == results[0]
    (telemetry_dir() / "install_id").write_text("", encoding="utf-8")
    assert outbox.install_id() == outbox.install_id() != results[0]


def test_the_sent_log_rotates(consented, monkeypatch) -> None:
    monkeypatch.setattr(outbox, "SENT_MAX_BYTES", 10)
    _queue(2)
    telemetry.finish()
    assert len(_sent()) == 1
    assert (telemetry_dir() / "sent.1.jsonl").is_file()


# --- transport --------------------------------------------------------------


@pytest.fixture
def server():
    seen: list[tuple[str | None, bytes]] = []
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["content-length"]))
            seen.append((self.headers["x-ingest-key"], body))
            if self.path == "/slow":
                release.wait(10)
            self.send_response(429 if self.path == "/busy" else 202)
            self.end_headers()
            try:
                self.wfile.write(b'{"rejected":[{"index":0,"id":null,"error":"e"}]}')
            except OSError:
                pass

        def log_message(self, *_) -> None:
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}", seen
    release.set()
    httpd.shutdown()
    httpd.server_close()


def test_post_sends_utf8_json_and_reads_the_reply(server, monkeypatch) -> None:
    monkeypatch.setenv("no_proxy", "*")
    url, seen = server
    reply = transport.post(url, "key", [{"body": "あ"}])
    assert reply is not None and reply.status == 202
    assert reply.rejected() == {0: "e"}
    assert seen == [("key", '{"records":[{"body":"あ"}]}'.encode())]
    busy = transport.post(f"{url}/busy", "key", [])
    assert busy is not None and busy.status == 429


def test_post_gives_up_in_time(server, monkeypatch) -> None:
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setattr(transport, "TIMEOUT_SECONDS", 0.2)
    started = time.monotonic()
    assert transport.post(f"{server[0]}/slow", "key", []) is None
    assert time.monotonic() - started < 2
