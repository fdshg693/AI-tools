"""Fetching feedback from the maintainer's table: reading, storing, and matching local copies."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired

import pytest

from skill_tools.config import cloud_feedback_dir
from skill_tools.feedback import cloud
from skill_tools.feedback.cloud import CloudFeedbackError, fetch_feedback, without_local_copies
from skill_tools.feedback.records import FbRecord, iter_records, read_record, resolve_record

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
