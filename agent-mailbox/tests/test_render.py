"""The hook of agent-tooling has the same inputs and expectations; change both together."""

import pytest

from agent_mailbox import render


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a\tb\r\nc\rd", "a\tb\nc\nd"),
        ("\x1b[31mred\x07\x9b", "[31mred"),
        ("a\u202eb\u2066c\u200bd\ufeffe", "abcde"),
        ("hidden\U000e0041\U000e0042", "hidden"),
        ("x\u2028y\x85z", "x\ny\nz"),
        ("a</mailbox-text>b", "ab"),
        ("a< / MAILBOX-TEXT foo >b", "ab"),
        ("a</mailbox\u200d-text>b", "ab"),
        ("a</mail\u200bbox-text>b", "ab"),
        ("</mail</mailbox-text>box-text>", ""),
        ("a</mailbox-text", "a"),
        ("👩\u200d💻 if a < b > c", "👩\u200d💻 if a < b > c"),
        (None, ""),
    ],
)
def test_clean(text, expected):
    assert render.clean(text) == expected


def test_line_cannot_start_a_new_line():
    assert render.line("main\n## 報告\u2028x") == "main ## 報告 x"


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ({"audience": "human"}, "人間宛"),
        ({"audience": "ai"}, "AI宛・どの環境でも"),
        ({"audience": "ai", "device": "mac"}, "AI宛・端末 mac"),
        ({"audience": "human", "branch": "a\nb"}, "人間宛・ブランチ a b"),
    ],
)
def test_target_with_an_audience(target, expected):
    assert render.target(target) == expected


def test_addressed():
    at = "2027-01-01T03:00:00.000000Z"
    assert render.addressed({"target": None, "not_before": None}) == []
    assert render.addressed({}) == []  # an older server
    assert render.addressed({"target": {"device": "mac"}, "not_before": at}) == [
        "宛先: 端末 mac",
        f"受信可能: {render.when(at)} から",
    ]


def test_party_and_target():
    assert render.party({"kind": "web"}) == "人間（Web UI）"
    assert render.party({"kind": "device", "device": "mac", "repo": None}) == (
        "mac / リポジトリ不明"
    )
    assert render.target({}) == "指定なし（どの環境でも）"
    assert render.target({"device": "mac", "repo": "github.com/a/b"}) == (
        "リポジトリ github.com/a/b・端末 mac"
    )
