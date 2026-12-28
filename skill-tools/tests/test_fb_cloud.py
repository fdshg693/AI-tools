"""Fetching feedback from the maintainer's table: reading, storing, and matching local copies."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired

import pytest

from skill_tools.cli import main
from skill_tools.config import (
    cloud_feedback_dir,
    fetch_feedback_enabled,
    load_config,
    my_installs,
    telemetry_dir,
    user_config_path,
)
from skill_tools.feedback import cloud
from skill_tools.feedback.cloud import CloudFeedbackError, fetch_feedback, without_local_copies
from skill_tools.feedback.records import FbRecord, iter_records, read_record, resolve_record
from skill_tools.models import ConfigError

INSTALL_ID = "11111111-1111-4111-8111-111111111111"
OTHER_INSTALL = "22222222-2222-4222-8222-222222222222"


def _id(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


def _item(number: int = 1, **changes: str | None) -> dict:
    texts = {
        "id": _id(number),
        "type": "fb",
        "kind": "skill",
        "target": "plugins/one/skills/alpha/SKILL.md",
        "folder": "alpha",
        "version": "1.2.0",
        "cli_version": "0.34.2",
        "title": "題名",
        "body": "本文\n\t2 行目\n",
        "install_id": OTHER_INSTALL,
        **changes,
    }
    item: dict = {name: {"S": value} for name, value in texts.items() if value is not None}
    return {**item, "at": {"N": "1790000000"}, "body_truncated": {"BOOL": False}}


class FakeAws:
    def __init__(self) -> None:
        self.items: list = []
        self.result: CompletedProcess | Exception | None = None
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, command, **options):
        self.calls.append((command, options))
        if isinstance(self.result, Exception):
            raise self.result
        if self.result is not None:
            return self.result
        payload = json.dumps({"Items": self.items}, ensure_ascii=False).encode("utf-8")
        return CompletedProcess(command, 0, payload, b"")


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> FakeAws:
    fake = FakeAws()
    monkeypatch.setattr(cloud, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(cloud, "run", fake)
    return fake


@pytest.fixture
def root() -> Path:
    return cloud_feedback_dir()


def _local(body: str, record_id: str | None = None, kind: str = "skill") -> FbRecord:
    frontmatter = {"id": record_id, "target": "plugins/one/skills/alpha/SKILL.md"}
    return FbRecord(Path("x"), kind, "alpha", frontmatter, body, legacy=False)


# --- storing ----------------------------------------------------------------


def test_feedback_is_stored_as_readable_files(aws, root) -> None:
    aws.items = [_item(1, user="me"), _item(2, kind="hook", folder="notify", target="notify")]
    fetched = fetch_feedback(root)
    assert fetched.skipped == 0
    first, second = fetched.records
    assert (first.kind, first.folder, first.body) == ("skill", "alpha", "本文\n\t2 行目\n")
    assert first.created == "2026-09-21T14:13:20Z"
    assert first.frontmatter["title"] == "題名"
    assert first.frontmatter["origin"] == "cloud"
    assert (first.frontmatter["user"], first.frontmatter["install_id"]) == ("me", OTHER_INSTALL)
    assert first.path.is_relative_to(root / "skills" / "alpha")
    assert second.path.is_relative_to(root / "hooks" / "notify")
    # Same second, same target: the table's records still get a file each.
    aws.items = [_item(1), _item(3)]
    assert len({record.path for record in fetch_feedback(root).records}) == 2


def test_the_aws_cli_cannot_prompt_and_answers_in_utf8(aws, root) -> None:
    fetch_feedback(root)
    [(command, options)] = aws.calls
    assert command[:3] == ["/bin/aws", "dynamodb", "scan"]
    assert options["stdin"] == cloud.DEVNULL
    assert options["timeout"] == cloud.TIMEOUT_SECONDS
    assert options["env"]["AWS_CLI_OUTPUT_ENCODING"] == "UTF-8"


def test_a_second_fetch_adds_nothing_and_keeps_the_resolution(aws, root) -> None:
    aws.items = [_item()]
    [record] = fetch_feedback(root).records
    now = datetime(2026, 12, 27, tzinfo=timezone.utc)
    resolve_record(record, resolution="wontfix", fixed_in=None, note=None, now=now)
    [again] = fetch_feedback(root).records
    assert (again.path, again.status) == (record.path, "resolved")
    assert len(list(iter_records(root))) == 1


def test_only_what_the_table_holds_now_is_returned(aws, root) -> None:
    aws.items = [_item(1), _item(2)]
    fetch_feedback(root)
    aws.items = [_item(2)]
    assert [r.frontmatter["id"] for r in fetch_feedback(root).records] == [_id(2)]
    assert len(list(iter_records(root))) == 2


def test_fetches_at_the_same_time_store_a_record_once(aws, root) -> None:
    aws.items = [_item(number) for number in range(1, 6)]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: fetch_feedback(root), range(4)))
    assert [len(result.records) for result in results] == [5] * 4
    assert len(list(iter_records(root))) == 5


# --- untrusted records ------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        _item(folder="../../escape"),
        _item(folder="."),
        _item(folder=".."),
        _item(folder="a/b"),
        _item(folder="x" * 256),
        _item(folder=None),
        _item(kind="workflow"),
        _item(id="not-a-uuid"),
        _item(body=None),
        _item(target=None),
        {**_item(), "at": {"N": "soon"}},
        {**_item(), "at": {"N": "9" * 30}},
        {**_item(), "folder": "alpha"},
        "text",
    ],
)
def test_an_unusable_record_is_skipped_and_the_rest_is_kept(aws, root, bad) -> None:
    aws.items = [bad, _item(2)]
    fetched = fetch_feedback(root)
    assert fetched.skipped == 1
    assert [record.frontmatter["id"] for record in fetched.records] == [_id(2)]
    files = [path for path in root.parent.rglob("*-fb.md")]
    assert files == [fetched.records[0].path]


def test_control_characters_are_removed(aws, root) -> None:
    aws.items = [
        _item(
            title="a\x1b[2Jb\nc",
            version="1\x9b0",
            target="t\u202ex",
            user="u\x07",
            body="x\x1b]0;y\x07\r\n\tz",
        )
    ]
    [record] = fetch_feedback(root).records
    assert record.frontmatter["title"] == "a[2Jbc"
    assert (record.version, record.target, record.frontmatter["user"]) == ("10", "tx", "u")
    assert record.body == "x]0;y\n\tz"


def test_a_body_that_looks_like_frontmatter_stays_a_body(aws, root) -> None:
    body = "---\nid: x\nstatus: resolved\nkind: tool\ntarget: y\ncreated: z\n---\nrest"
    aws.items = [_item(body=body)]
    [record] = fetch_feedback(root).records
    assert (record.status, record.kind, record.body) == ("open", "skill", body)


# --- failures ---------------------------------------------------------------


def test_a_missing_aws_cli_is_an_error(monkeypatch, root) -> None:
    monkeypatch.setattr(cloud, "which", lambda name: None)
    with pytest.raises(CloudFeedbackError, match="not on PATH"):
        fetch_feedback(root)


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (CompletedProcess([], 253, b"", b"\naws: [ERROR]: NoCredentials\n"), "NoCredentials"),
        (CompletedProcess([], 1, b"", b""), "the AWS CLI failed"),
        (TimeoutExpired("aws", 20), "no answer within 20 seconds"),
        (PermissionError("denied"), "could not run the AWS CLI"),
        (CompletedProcess([], 0, b"not json", b""), "unexpected AWS CLI output"),
        (CompletedProcess([], 0, b"[]", b""), "unexpected AWS CLI output"),
        (CompletedProcess([], 0, b'{"Items": null}', b""), "unexpected AWS CLI output"),
        (CompletedProcess([], 0, b"\x83\x65", b""), "unexpected AWS CLI output"),
    ],
)
def test_every_failure_is_one_kind_of_error(aws, root, result, message) -> None:
    aws.result = result
    with pytest.raises(CloudFeedbackError, match=message):
        fetch_feedback(root)
    assert not root.exists()


def test_errors_do_not_name_the_account_or_the_user(aws, root) -> None:
    stderr = b"User: arn:aws:iam::123456789012:user/someone is not authorized (123456789012)"
    aws.result = CompletedProcess([], 254, b"", stderr)
    with pytest.raises(CloudFeedbackError) as caught:
        fetch_feedback(root)
    assert "123456789012" not in str(caught.value)
    assert "someone" not in str(caught.value)
    assert "is not authorized" in str(caught.value)


# --- local copies -----------------------------------------------------------


def test_a_copy_is_found_by_its_id(aws, root) -> None:
    aws.items = [_item(1), _item(2)]
    records = fetch_feedback(root).records
    left = without_local_copies(records, [_local("edited later", _id(1))], None)
    assert [record.frontmatter["id"] for record in left] == [_id(2)]


@pytest.mark.parametrize(
    ("install_id", "local", "dropped"),
    [
        (INSTALL_ID, _local("same\n"), True),
        (INSTALL_ID, _local("other\n"), False),
        (INSTALL_ID, _local("same\n", kind="tool"), False),
        (INSTALL_ID, _local("same\nand more"), False),
        (OTHER_INSTALL, _local("same\n"), False),
        (None, _local("same\n"), False),
    ],
)
def test_an_older_copy_is_found_by_its_body(aws, root, install_id, local, dropped) -> None:
    aws.items = [_item(install_id=INSTALL_ID, body="same\n")]
    records = fetch_feedback(root).records
    assert (without_local_copies(records, [local], install_id) == []) is dropped


def test_a_cut_body_matches_by_its_start(aws, root) -> None:
    aws.items = [{**_item(install_id=INSTALL_ID, body="start"), "body_truncated": {"BOOL": True}}]
    records = fetch_feedback(root).records
    assert without_local_copies(records, [_local("start and the rest")], INSTALL_ID) == []
    assert without_local_copies(records, [_local("another start")], INSTALL_ID) == records


def test_a_stored_file_can_be_read_again(aws, root) -> None:
    aws.items = [_item()]
    [record] = fetch_feedback(root).records
    again = read_record(record.path, record.kind, record.folder)
    assert again == record


# --- feedback list / resolve ------------------------------------------------


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_repo, write_config):
    source = make_repo(tmp_path / "source")
    config = write_config(tmp_path / "cfg.yaml", source, tmp_path / "index.json")
    monkeypatch.setenv("SKILL_TOOLS_FB_DIR", str(tmp_path / "fb"))

    def run(*args: str) -> int:
        return main(["feedback", *args, "--config", str(config)], cwd=tmp_path)

    return run


def _write_global(text: str) -> None:
    path = user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


FETCH = "telemetry: {fetch_feedback: true}\n"
FAILED = CompletedProcess([], 253, b"", b"NoCredentials")


@pytest.mark.parametrize(
    ("config", "flags", "reads"),
    [
        (None, [], False),
        ("telemetry: {enabled: true}\n", [], False),
        (None, ["--no-cloud"], False),
        (FETCH, ["--no-cloud"], False),
        (FETCH, [], True),
        (None, ["--cloud"], True),
        ("telemetry: {fetch_feedback: false}\n", ["--cloud"], True),
    ],
)
def test_the_table_is_read_only_when_asked(env, aws, capsys, config, flags, reads) -> None:
    if config:
        _write_global(config)
    aws.items = [_item()]
    assert env("add", "alpha", "--text", "mine") == 0
    capsys.readouterr()
    assert env("list", *flags) == 0
    out = capsys.readouterr().out
    assert len(aws.calls) == (1 if reads else 0)
    assert "mine" in out
    assert ("題名" in out) is reads
    assert ("origin" in out.splitlines()[0]) is reads


def test_ci_and_the_telemetry_switch_do_not_stop_reading(env, aws, monkeypatch) -> None:
    monkeypatch.setenv("CI", "true")
    _write_global(FETCH)  # SKILL_TOOLS_TELEMETRY_DISABLE is set for every test
    assert env("list") == 0
    assert len(aws.calls) == 1


def test_a_failed_read_with_the_option_lists_nothing(env, aws, capsys) -> None:
    _write_global(FETCH)
    env("add", "alpha", "--text", "mine")
    capsys.readouterr()
    aws.result = FAILED
    assert env("list", "--cloud") == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "NoCredentials" in captured.err
    assert "aws login" in captured.err


def test_a_failed_read_with_the_config_lists_local_feedback(env, aws, capsys) -> None:
    _write_global(FETCH)
    aws.items = [_item()]
    env("add", "alpha", "--text", "mine")
    env("list")
    capsys.readouterr()
    aws.result = FAILED
    assert env("list") == 0
    captured = capsys.readouterr()
    assert "mine" in captured.out
    assert "題名" not in captured.out  # stored by the run before, but maybe outdated
    assert captured.err.count("warning:") == 1


def test_filters_apply_to_cloud_feedback(env, aws, capsys) -> None:
    aws.items = [_item(1), _item(2, kind="hook", folder="notify", target="notify", title="hook fb")]

    def titles(*args: str) -> list[str]:
        assert env("list", "--cloud", "--json", *args) == 0
        return [item["title"] for item in json.loads(capsys.readouterr().out)]

    assert sorted(titles()) == ["hook fb", "題名"]
    assert titles("--kind", "hook") == ["hook fb"]
    assert titles("alpha") == ["題名"]
    assert titles("--since", "2026-09-22") == []


def test_cloud_feedback_has_no_repository(env, aws, capsys) -> None:
    aws.items = [_item(1)]
    assert env("list", "--cloud", "--from", "owner/repo", "--json") == 0
    out, err = capsys.readouterr()
    assert json.loads(out) == []
    assert "note: 1 more without a recorded repository" in err


def test_json_tells_where_feedback_comes_from(env, aws, capsys) -> None:
    aws.items = [_item(user="me")]
    env("add", "alpha", "--text", "mine")
    capsys.readouterr()
    assert env("list", "--cloud", "--json") == 0
    items = {item["origin"]: item for item in json.loads(capsys.readouterr().out)}
    assert set(items) == {"local", "cloud"}
    assert (items["cloud"]["user"], items["cloud"]["install_id"]) == ("me", OTHER_INSTALL)
    assert "install_id" not in items["local"]


def test_a_sent_copy_stays_hidden_after_its_file_is_resolved(env, aws, capsys) -> None:
    env("add", "alpha", "--text", "mine")
    path = Path(capsys.readouterr().out.strip())
    file_id = read_record(path, "skill", "alpha").frontmatter["id"]
    aws.items = [_item(id=file_id, title="mine", body="mine")]
    # The kind filter must not hide the local file the copy is matched with.
    assert env("list", "--cloud", "--kind", "skill", "--json") == 0
    assert [i["origin"] for i in json.loads(capsys.readouterr().out)] == ["local"]
    assert env("resolve", str(path), "--as", "wontfix") == 0
    capsys.readouterr()
    assert env("list", "--cloud") == 0
    assert capsys.readouterr().out == "(no feedback)\n"


def test_an_older_copy_is_matched_without_creating_an_install_id(env, aws, capsys) -> None:
    env("add", "alpha", "--text", "mine")
    target = json.loads((env("list", "--json"), capsys.readouterr().out)[1].split("\n", 1)[1])[0]
    aws.items = [_item(target=target["target"], body="mine", install_id=INSTALL_ID)]
    assert env("list", "--cloud", "--json") == 0
    assert len(json.loads(capsys.readouterr().out)) == 2
    id_file = telemetry_dir() / "install_id"
    assert not id_file.exists()
    id_file.parent.mkdir(parents=True, exist_ok=True)
    id_file.write_text(INSTALL_ID, encoding="utf-8")
    assert env("list", "--cloud", "--json") == 0
    assert [i["origin"] for i in json.loads(capsys.readouterr().out)] == ["local"]


def test_cloud_feedback_can_be_resolved(env, aws, capsys, root) -> None:
    aws.items = [_item()]
    env("list", "--cloud", "--json")
    path = json.loads(capsys.readouterr().out)[0]["path"]
    assert env("resolve", path, "--as", "fixed", "--fixed-in", "1.3.0") == 0
    capsys.readouterr()
    env("list", "--cloud")
    assert capsys.readouterr().out == "(no feedback)\n"
    env("list", "--cloud", "--all")
    assert "resolved:fixed" in capsys.readouterr().out
    outside = root.parent / "skills" / "alpha" / Path(path).name
    outside.parent.mkdir(parents=True)
    outside.write_text("x", encoding="utf-8")
    assert env("resolve", str(outside), "--as", "invalid") == 2


def test_skipped_records_are_counted_not_quoted(env, aws, capsys) -> None:
    aws.items = [_item(folder="../secret"), _item(2)]
    assert env("list", "--cloud") == 0
    err = capsys.readouterr().err
    assert "skipped 1 unusable" in err
    assert "secret" not in err


def test_the_setting_is_global_only_and_checked(tmp_path: Path) -> None:
    assert fetch_feedback_enabled() is False
    _write_global("telemetry: {fetch_feedback: 'yes'}\n")
    with pytest.raises(ConfigError, match="fetch_feedback"):
        load_config(cwd=tmp_path)
    _write_global("{}\n")
    (tmp_path / "skill-tools.yaml").write_text(FETCH, encoding="utf-8")
    load_config(cwd=tmp_path)
    assert fetch_feedback_enabled() is False


def test_config_show_prints_the_setting_and_the_folder(env, tmp_path, capsys, root) -> None:
    _write_global(FETCH)
    assert main(["config", "show", "--config", str(tmp_path / "cfg.yaml")], cwd=tmp_path) == 0
    out = capsys.readouterr().out
    assert "telemetry.fetch_feedback: true" in out
    assert f"telemetry.cloud_feedback: {root}" in out


# --- who sent it ------------------------------------------------------------

THIRD_INSTALL = "abcdef33-3333-4333-8333-333333333333"


def _this_machine(install_id: str) -> None:
    path = telemetry_dir() / "install_id"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(install_id, encoding="utf-8")


def _own(*ids: str, fetch: bool = False) -> None:
    _write_global(json.dumps({"telemetry": {"my_installs": list(ids), "fetch_feedback": fetch}}))


def _by_column(out: str) -> dict[str, str]:
    """Title -> the ``by`` cell."""

    header, *rows = out.splitlines()
    title, origin, by, path = (header.index(name) for name in ("title", "origin", "by ", "path"))
    return {row[title:origin].strip(): row[by:path].strip() for row in rows}


def test_the_sender_is_told_by_the_install_id(env, aws, capsys) -> None:
    _this_machine(INSTALL_ID)
    _own(THIRD_INSTALL.upper())
    aws.items = [
        _item(1, title="here", install_id=INSTALL_ID),
        _item(2, title="other-device", install_id=THIRD_INSTALL, user="someone"),
        _item(3, title="poser", user="me"),
        _item(4, title="same-name", user="me", install_id="33333333" + OTHER_INSTALL[8:]),
        _item(5, title="nameless"),
        _item(6, title="no-id", install_id=None),
        _item(7, title="blank", user="  "),
    ]
    env("add", "alpha", "--text", "local-file")
    capsys.readouterr()
    assert env("list", "--cloud") == 0
    assert _by_column(capsys.readouterr().out) == {
        "local-file": "me",
        "here": "me",
        "other-device": "me",
        "poser": "me (22222222)",
        "same-name": "me (33333333)",
        "nameless": "anonymous (22222222)",
        "no-id": "anonymous (no id)",
        "blank": "anonymous (22222222)",
    }
    assert env("list", "--cloud", "--json", "--by", "me") == 0
    mine = json.loads(capsys.readouterr().out)
    assert {(item["title"], item["mine"]) for item in mine} == {
        ("local-file", True),
        ("here", True),
        ("other-device", True),
    }
    assert env("list", "--cloud", "--json", "--by", "others") == 0
    others = json.loads(capsys.readouterr().out)
    assert len(others) == 5
    assert not any(item["mine"] for item in others)


def test_without_an_id_of_its_own_no_cloud_feedback_is_mine(env, aws, capsys) -> None:
    aws.items = [_item(1, install_id=None), _item(2)]
    assert env("list", "--cloud", "--by", "me") == 0
    assert capsys.readouterr().out == "(no feedback)\n"
    assert not (telemetry_dir() / "install_id").exists()


def test_by_works_with_the_hidden_local_copies(env, aws, capsys) -> None:
    _this_machine(INSTALL_ID)
    env("add", "alpha", "--text", "mine")
    path = Path(capsys.readouterr().out.strip())
    file_id = read_record(path, "skill", "alpha").frontmatter["id"]
    aws.items = [_item(id=file_id, body="mine", install_id=INSTALL_ID), _item(2)]
    assert env("list", "--cloud", "--by", "me", "--json") == 0
    assert [i["origin"] for i in json.loads(capsys.readouterr().out)] == ["local"]
    assert env("list", "--cloud", "--by", "others", "--json") == 0
    assert [i["id"] for i in json.loads(capsys.readouterr().out)] == [_id(2)]


def test_from_counts_only_what_by_keeps(env, aws, capsys) -> None:
    aws.items = [_item(1)]
    assert env("list", "--cloud", "--by", "me", "--from", "owner/repo") == 0
    assert "note:" not in capsys.readouterr().err


def test_a_local_list_has_no_sender_column(env, aws, capsys) -> None:
    env("add", "alpha", "--text", "mine")
    capsys.readouterr()
    assert env("list") == 0
    assert " by " not in capsys.readouterr().out.splitlines()[0]
    assert env("list", "--json") == 0
    assert [item["mine"] for item in json.loads(capsys.readouterr().out)] == [True]


@pytest.mark.parametrize("flags", [[], ["--no-cloud"]])
def test_by_needs_the_cloud(env, aws, capsys, flags) -> None:
    _own(fetch=bool(flags))
    assert env("list", "--by", "others", *flags) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--cloud" in captured.err
    assert aws.calls == []


def test_by_makes_a_failed_read_an_error(env, aws, capsys) -> None:
    _write_global(FETCH)
    aws.result = FAILED
    assert env("list", "--by", "others") == 1
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "broken",
    [
        f"telemetry:\n  my_installs: ['{THIRD_INSTALL}\n".encode(),
        f"telemetry: {{my_installs: ['{THIRD_INSTALL}x']}}\n".encode(),
        b"telemetry: {user: '\x83\x65'}\n",
    ],
)
def test_an_unreadable_global_config_is_warned_about(env, aws, capsys, broken) -> None:
    _write_global("")
    user_config_path().write_bytes(broken)
    _this_machine(INSTALL_ID)
    aws.items = [_item(1, title="here", install_id=INSTALL_ID), _item(2, title="other")]
    assert env("list", "--cloud") == 0  # env passes --config, so the list goes on
    out, err = capsys.readouterr()
    assert _by_column(out) == {"here": "me", "other": "anonymous (22222222)"}
    assert "telemetry.my_installs is unreadable" in err
    assert THIRD_INSTALL not in err


@pytest.mark.parametrize("value", ["x", "[x]", "[1]", f"'{INSTALL_ID}'", f"['{INSTALL_ID}0']"])
def test_registered_ids_are_checked_and_not_quoted(tmp_path: Path, value: str) -> None:
    _write_global(f"telemetry: {{my_installs: {value}}}\n")
    with pytest.raises(ConfigError, match="my_installs") as caught:
        load_config(cwd=tmp_path)
    assert INSTALL_ID not in str(caught.value)


def test_registered_ids_may_be_missing_or_repeated() -> None:
    assert my_installs() == ()
    _write_global("telemetry: {my_installs: }\n")
    assert my_installs() == ()
    _own(THIRD_INSTALL, THIRD_INSTALL.upper())
    assert my_installs() == (THIRD_INSTALL,)


def test_config_show_prints_only_the_start_of_the_id(env, tmp_path, capsys) -> None:
    _own(THIRD_INSTALL)
    argv = ["config", "show", "--config", str(tmp_path / "cfg.yaml")]
    assert main(argv, cwd=tmp_path) == 0
    out = capsys.readouterr().out
    path = telemetry_dir() / "install_id"
    assert f"telemetry.install_id: (not created yet in {path})" in out
    assert "telemetry.my_installs: 1 registered" in out
    assert not path.exists()
    _this_machine(INSTALL_ID)
    assert main(argv, cwd=tmp_path) == 0
    out = capsys.readouterr().out
    assert f"telemetry.install_id: 11111111... (whole id in {path})" in out
    assert INSTALL_ID not in out
    assert THIRD_INSTALL not in out
