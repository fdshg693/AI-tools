import pytest

from azspeech_core import script
from azspeech_core.script import ScriptError

BASE = """
cast:
  A: ja-JP-KeitaNeural
  B:
    voice: ja-JP-NanamiNeural
    style: cheerful
lines:
"""


def load(lines: str, head: str = BASE):
    return script.load_script(head + lines)


def test_shorthand_explicit_and_overrides():
    s = load(
        """
  - A: こんにちは
  - B: やあ
    style: chat
    pause: 1s
  - speaker: B
    text: 元気？
    style: null
"""
    )
    a, b1, b2 = s.lines
    assert (a.speaker, a.voice, a.text) == ("A", "ja-JP-KeitaNeural", "こんにちは")
    assert b1.delivery.style == "chat" and b1.pause_ms == 1000
    assert b2.delivery.style is None and b2.pause_ms is None
    assert s.lang == "ja-JP"


def test_default_pause_skips_first_line():
    s = load("  - A: x\n  - B: y\n", BASE + "")
    assert [line.pause_ms for line in s.lines] == [None, None]
    head = BASE.replace("lines:", "defaults:\n  pause: 250\nlines:")
    s = load("  - A: x\n  - B: y\n", head)
    assert [line.pause_ms for line in s.lines] == [None, 250]


@pytest.mark.parametrize(
    ("value", "ms"), [(0, 0), (500, 500), ("300ms", 300), ("1.5s", 1500), ("20s", 20000)]
)
def test_parse_pause(value, ms):
    assert script.parse_pause(value, "x") == ms


@pytest.mark.parametrize("value", ["21s", -1, "abc", True, "5 min"])
def test_parse_pause_rejects(value):
    with pytest.raises(ScriptError):
        script.parse_pause(value, "x")


@pytest.mark.parametrize(
    ("lines", "match"),
    [
        ("  - C: だれ\n", "cast にありません"),
        ("  - A: '  '\n", "空です"),
        ("  - A: x\n    B: y\n", "曖昧"),
        ("  - text: x\n", "speaker がありません"),
        ("  - A: x\n    rate: fastest\n", "rate"),
        ("  - A: x\n    style_degree: 1.2\n", "style と一緒"),
        ("  - A: x\n    pause: 30s\n", "pause"),
        ("  - just text\n", "マッピング"),
    ],
)
def test_line_errors(lines, match):
    with pytest.raises(ScriptError, match=match):
        load(lines)


def test_top_level_errors():
    with pytest.raises(ScriptError, match="知らないキー"):
        script.load_script("cast: {A: ja-JP-KeitaNeural}\nlines: [{A: x}]\nextra: 1\n")
    with pytest.raises(ScriptError, match="lines"):
        script.load_script("cast: {A: ja-JP-KeitaNeural}\n")
    with pytest.raises(ScriptError, match="cast"):
        script.load_script("lines: [{A: x}]\n")
    with pytest.raises(ScriptError, match="YAML"):
        script.load_script("cast: [\n")
    with pytest.raises(ScriptError, match="voice"):
        script.load_script("cast: {A: {style: chat}}\nlines: [{A: x}]\n")


def test_hd_voice_rejects_style_in_cast_and_line():
    head = "cast:\n  H: ja-JP-Masaru:DragonHDLatestNeural\nlines:\n"
    assert load("  - H: x\n", head).lines[0].voice.endswith("DragonHDLatestNeural")
    with pytest.raises(ScriptError, match=r"lines\[1\].*HD 音声.*rate"):
        load("  - H: x\n    rate: '+10%'\n", head)
    with pytest.raises(ScriptError, match=r"cast\.H.*HD 音声"):
        script.load_script(
            "cast:\n  H: {voice: ja-JP-Masaru:DragonHDLatestNeural, style: chat}\nlines: [{H: x}]\n"
        )


def test_omni_voice_pause():
    head = (
        "cast:\n  A: ja-JP-KeitaNeural\n  O: zh-CN-Xiaoyue:DragonHDOmniLatestNeural\n"
        "defaults: {pause: 300ms}\nlines:\n"
    )
    s = load("  - A: x\n  - O: y\n", head)
    assert s.lines[1].pause_ms is None  # default pause skipped for Omni
    with pytest.raises(ScriptError, match="Omni"):
        load("  - A: x\n  - O: y\n    pause: 1s\n", head)


VOICES = [
    {"ShortName": "ja-JP-KeitaNeural"},
    {"ShortName": "ja-JP-NanamiNeural", "StyleList": ["chat", "cheerful"]},
]


def test_check_voices():
    script.check_voices(load("  - A: x\n  - B: y\n"), VOICES)
    with pytest.raises(ScriptError, match="スタイル 'sad'"):
        script.check_voices(load("  - B: y\n    style: sad\n"), VOICES)
    with pytest.raises(ScriptError, match="ありません"):
        script.check_voices(load("  - A: x\n"), VOICES[1:])


def test_example_script_loads():
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "examples" / "dialogue.example.yaml"
    s = script.load_script(path.read_text(encoding="utf-8"))
    assert len(s.cast) == 3 and len(s.lines) == 7
