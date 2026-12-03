from datetime import datetime
from pathlib import Path

import pytest

from azspeech_core import output, voices


def test_choose_format():
    assert output.choose_format(None, None) == ("audio-24khz-96kbitrate-mono-mp3", ".mp3")
    assert output.choose_format(Path("a.WAV"), None) == ("riff-24khz-16bit-mono-pcm", ".wav")
    assert output.choose_format(None, "riff-48khz-16bit-mono-pcm") == (
        "riff-48khz-16bit-mono-pcm",
        ".wav",
    )
    with pytest.raises(output.OutputError):
        output.choose_format(Path("a.ogg"), None)


def test_resolve_output_path_default_avoids_collision(tmp_path):
    now = datetime(2026, 11, 23, 12, 0, 0)
    first = output.resolve_output_path(None, ".mp3", tmp_path, "say", now)
    assert first == tmp_path.resolve() / "say-20261123-120000.mp3"
    output.write_audio(first, b"x")
    second = output.resolve_output_path(None, ".mp3", tmp_path, "say", now)
    assert second.name == "say-20261123-120000-2.mp3"
    assert not list(tmp_path.glob(".*.part"))


def test_resolve_output_path_adds_extension(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert output.resolve_output_path(Path("out"), ".wav", tmp_path / "x", "say") == (
        tmp_path.resolve() / "out.wav"
    )


SAMPLE = [
    {
        "ShortName": "ja-JP-NanamiNeural",
        "Locale": "ja-JP",
        "Gender": "Female",
        "VoiceType": "Neural",
        "StyleList": ["chat"],
        "WordsPerMinute": "305",
        "Status": "GA",
    },
    {
        "ShortName": "ja-JP-Masaru:DragonHDLatestNeural",
        "Locale": "ja-JP",
        "Gender": "Male",
        "VoiceType": "NeuralHD",
        "Status": "GA",
    },
    {"ShortName": "en-US-AvaNeural", "Locale": "en-US", "Gender": "Female", "VoiceType": "Neural"},
]


def test_filter_voices():
    assert len(voices.filter_voices(SAMPLE, locale="ja")) == 2
    assert len(voices.filter_voices(SAMPLE, locale="JA-jp", kind="hd")) == 1
    assert [v["ShortName"] for v in voices.filter_voices(SAMPLE, with_styles=True)] == [
        "ja-JP-NanamiNeural"
    ]
    assert len(voices.filter_voices(SAMPLE, gender="female")) == 2
    assert len(voices.filter_voices(SAMPLE, name="ava")) == 1


def test_words_per_minute_and_table():
    assert voices.words_per_minute(voices.find_voice(SAMPLE, "ja-JP-NanamiNeural")) == 305
    assert voices.words_per_minute(SAMPLE[1]) is None
    table = voices.format_table(SAMPLE[:2])
    assert "ja-JP-Masaru:DragonHDLatestNeural" in table and "hd" in table
