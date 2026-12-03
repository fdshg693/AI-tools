import io
import wave
import xml.dom.minidom

import pytest

from azspeech_core import concat, dialogue, script


def make(lines: str, pause: str | None = None):
    head = "cast:\n  A: ja-JP-KeitaNeural\n  B: {voice: ja-JP-NanamiNeural, style: cheerful}\n"
    if pause:
        head += f"defaults: {{pause: {pause}}}\n"
    return script.load_script(head + "lines:\n" + lines)


def test_merges_same_speaker_and_delivery_with_breaks():
    s = make(
        "  - A: 一つ目\n  - A: 二つ目\n  - B: やあ & <ok>\n  - B: 次\n    style: chat\n", "200ms"
    )
    [chunk] = dialogue.plan_chunks(s)
    assert len(chunk.groups) == 3
    doc = chunk.to_ssml(s.lang)
    xml.dom.minidom.parseString(doc)
    assert '<voice name="ja-JP-KeitaNeural">一つ目<break time="200ms"/>二つ目</voice>' in doc
    assert "やあ &amp; &lt;ok&gt;" in doc
    assert '<mstts:express-as style="chat">' in doc
    assert doc.count("<voice ") == 3


def test_split_by_voice_count():
    s = make("".join(f"  - {'AB'[i % 2]}: 行{i}\n" for i in range(7)))
    chunks = dialogue.plan_chunks(s, max_voices=3)
    assert [len(c.groups) for c in chunks] == [3, 3, 1]
    assert [line.number for c in chunks for line in c.lines] == list(range(1, 8))


def test_merge_does_not_count_as_new_voice_at_boundary():
    s = make("  - A: x\n  - B: y\n  - B: z\n")
    [chunk] = dialogue.plan_chunks(s, max_voices=2)
    assert len(chunk.groups) == 2


def test_split_by_minutes_and_pause_counts():
    # 300 chars at the fallback 300 chars/min = 1 minute per line
    s = make("".join(f"  - A: {'あ' * 300}\n" for _ in range(5)))
    chunks = dialogue.plan_chunks(s, max_minutes=2.0)
    assert [len(c.lines) for c in chunks] == [2, 2, 1]
    s = make("  - A: x\n  - A: y\n    pause: 20s\n")
    assert dialogue.plan_chunks(s, max_minutes=1.0)[0].minutes == pytest.approx(
        sum(dialogue.line_minutes(line, lambda v: None) for line in s.lines)
    )


def test_wpm_and_rate_affect_estimate():
    s = make(f"  - A: {'あ' * 600}\n    rate: '+100%'\n")
    line = s.lines[0]
    assert dialogue.line_minutes(line, lambda v: 300) == pytest.approx(1.0)
    assert dialogue.line_minutes(line, lambda v: 600) == pytest.approx(0.5)


def test_single_long_line_is_error():
    s = make(f"  - A: {'あ' * 3000}\n")
    with pytest.raises(dialogue.DialogueError, match=r"lines\[1\]"):
        dialogue.plan_chunks(s)


def test_pause_in_new_chunk_stays_with_its_line():
    s = make("  - A: x\n  - B: y\n    pause: 500ms\n")
    chunks = dialogue.plan_chunks(s, max_voices=1)
    assert chunks[1].to_ssml("ja-JP").count('<break time="500ms"/>') == 1


# --- concat ------------------------------------------------------------------------------

# MPEG2 Layer III, 96 kbps, 24 kHz, mono: 288-byte frames (matches Azure's mp3)
HEADER = bytes([0xFF, 0xF3, 0xA4, 0xC4])


def frame(fill: int) -> bytes:
    return HEADER + bytes([fill]) * 284


def test_concat_mp3_plain_frames():
    a, b = frame(1) * 2, frame(2)
    assert concat.concat_audio([a, b], ".mp3") == a + b


def test_concat_mp3_strips_tags_and_xing():
    xing = HEADER + bytes(9) + b"Xing" + bytes(288 - 17)
    id3 = b"ID3\x04\x00\x00\x00\x00\x00\x05" + b"12345"
    tail = b"TAG" + bytes(125)
    piece = id3 + xing + frame(3) + tail
    assert concat.concat_mp3([frame(1), piece]) == frame(1) + frame(3)


def wav(n: int, rate: int = 24000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * n)
    return out.getvalue()


def test_concat_wav():
    joined = concat.concat_audio([wav(10), wav(5)], ".wav")
    with wave.open(io.BytesIO(joined)) as r:
        assert r.getnframes() == 15 and r.getframerate() == 24000
    with pytest.raises(concat.ConcatError, match="形式"):
        concat.concat_wav([wav(1), wav(1, rate=16000)])


def test_concat_other_format():
    assert concat.concat_audio([b"x"], ".ogg") == b"x"
    with pytest.raises(concat.ConcatError):
        concat.concat_audio([b"x", b"y"], ".ogg")
