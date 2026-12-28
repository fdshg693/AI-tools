import io

import httpx
import pytest

import azspeech_cli
from azspeech_core.client import SpeechClient


@pytest.fixture
def configured(isolated, monkeypatch):
    repo, home = isolated
    (home / "config.toml").write_text('key = "k"\nregion = "southeastasia"\n', encoding="utf-8")
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/voices/list"):
            return httpx.Response(
                200,
                json=[
                    {
                        "ShortName": "ja-JP-NanamiNeural",
                        "Locale": "ja-JP",
                        "Gender": "Female",
                        "VoiceType": "Neural",
                        "StyleList": ["chat"],
                        "WordsPerMinute": "305",
                    },
                    {
                        "ShortName": "en-US-AvaNeural",
                        "Locale": "en-US",
                        "Gender": "Female",
                        "VoiceType": "Neural",
                    },
                ],
            )
        return httpx.Response(200, content=b"AUDIO")

    real_init = SpeechClient.__init__

    def init(self, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        kw["sleep"] = lambda s: None
        real_init(self, **kw)

    monkeypatch.setattr(SpeechClient, "__init__", init)
    return repo, requests


def test_version(capsys):
    assert azspeech_cli.main(["--version"]) == 0
    out = capsys.readouterr()
    assert out.out.strip() == f"azspeech {azspeech_cli.tool_version()}"
    assert out.err == ""


def test_ai_help_includes_subcommands(capsys):
    assert azspeech_cli.main(["--ai-help"]) == 0
    out = capsys.readouterr().out
    assert "## azspeech say" in out and "## azspeech voices" in out and "DragonHD" in out


def test_say_writes_default_output_and_prints_path(configured, capsys):
    repo, requests = configured
    assert azspeech_cli.main(["say", "こんにちは"]) == 0
    path = capsys.readouterr().out.strip()
    assert path.startswith(str(repo.resolve() / "temp" / "azspeech" / "say-"))
    assert path.endswith(".mp3")
    with open(path, "rb") as f:
        assert f.read() == b"AUDIO"
    assert requests[-1].headers["X-Microsoft-OutputFormat"] == "audio-24khz-96kbitrate-mono-mp3"
    assert "こんにちは" in requests[-1].content.decode()


def test_say_wav_output(configured, capsys, tmp_path):
    _, requests = configured
    target = tmp_path / "o.wav"
    assert azspeech_cli.main(["say", "x", "-o", str(target)]) == 0
    assert capsys.readouterr().out.strip() == str(target.resolve())
    assert requests[-1].headers["X-Microsoft-OutputFormat"] == "riff-24khz-16bit-mono-pcm"


def test_say_hd_with_style_is_usage_error(configured, capsys):
    _, requests = configured
    code = azspeech_cli.main(
        ["say", "x", "--voice", "ja-JP-Nanami:DragonHDLatestNeural", "--style", "chat"]
    )
    assert code == 2
    assert "HD 音声" in capsys.readouterr().err
    assert requests == []


def test_say_ssml_conflicts_with_voice(configured, tmp_path, capsys):
    f = tmp_path / "a.ssml"
    f.write_text("<speak/>", encoding="utf-8")
    assert azspeech_cli.main(["say", "--ssml", str(f), "--voice", "v"]) == 2


def test_say_ssml_file_sent_as_is(configured, tmp_path, capsys):
    _, requests = configured
    doc = (
        '<speak version="1.0" xml:lang="ja-JP"><voice name="ja-JP-KeitaNeural">はい</voice></speak>'
    )
    f = tmp_path / "a.ssml"
    f.write_text(doc, encoding="utf-8")
    assert azspeech_cli.main(["say", "--ssml", str(f)]) == 0
    assert requests[-1].content.decode() == doc


def test_print_ssml_needs_no_settings(isolated, capsys):
    assert azspeech_cli.main(["say", "テスト", "--print-ssml"]) == 0
    out = capsys.readouterr()
    assert out.out.startswith("<speak ")
    assert "課金文字数" in out.err


def test_long_text_warns(configured, capsys):
    _, requests = configured
    assert azspeech_cli.main(["say", "あ" * 3500]) == 0
    err = capsys.readouterr().err
    assert "警告" in err
    assert any(r.url.path.endswith("/voices/list") for r in requests)


def test_missing_settings_exit_1(isolated, capsys):
    assert azspeech_cli.main(["say", "x"]) == 1
    assert "AZURE_SPEECH_KEY" in capsys.readouterr().err


def test_voices_filter_and_json(configured, capsys):
    import json

    assert azspeech_cli.main(["voices", "--locale", "ja", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [v["ShortName"] for v in data] == ["ja-JP-NanamiNeural"]


SCRIPT = """
cast:
  A: ja-JP-NanamiNeural
  B: ja-JP-KeitaNeural
defaults: {pause: 200ms}
lines:
  - A: こんにちは
  - B: やあ
  - A: 元気？
    style: chat
"""


def test_dialogue_dry_run_without_settings(isolated, capsys, tmp_path):
    path = tmp_path / "s.yaml"
    path.write_text(SCRIPT, encoding="utf-8")
    assert azspeech_cli.main(["dialogue", str(path), "--dry-run"]) == 0
    out = capsys.readouterr()
    assert "<!-- request 1/1: lines 1-3" in out.out
    assert '<break time="200ms"/>' in out.out
    assert "声の存在とスタイルの確認を省きます" in out.err
    assert "3 行・1 リクエスト" in out.err


def test_dialogue_synthesizes_and_validates(configured, capsys, tmp_path, monkeypatch):
    repo, requests = configured
    path = tmp_path / "s.yaml"
    # en-US-AvaNeural stands in for a second voice that exists in the mocked list
    path.write_text(SCRIPT.replace("ja-JP-KeitaNeural", "en-US-AvaNeural"), encoding="utf-8")
    monkeypatch.setattr(
        azspeech_cli.dialogue.plan_chunks, "__kwdefaults__", {"max_voices": 1, "max_minutes": 8.0}
    )
    assert azspeech_cli.main(["dialogue", str(path)]) == 0
    out = capsys.readouterr().out.strip()
    assert out.startswith(str(repo.resolve() / "temp" / "azspeech" / "dialogue-"))
    synth = [r for r in requests if r.url.path.endswith("/v1")]
    assert len(synth) == 3
    with open(out, "rb") as f:
        assert f.read() == b"AUDIO" * 3


def test_dialogue_rejects_unknown_style_and_voice(configured, capsys, tmp_path):
    path = tmp_path / "s.yaml"
    ok_voices = SCRIPT.replace("ja-JP-KeitaNeural", "en-US-AvaNeural")
    path.write_text(ok_voices.replace("style: chat", "style: sad"), encoding="utf-8")
    assert azspeech_cli.main(["dialogue", str(path)]) == 2
    assert "スタイル 'sad'" in capsys.readouterr().err
    path.write_text(SCRIPT, encoding="utf-8")  # KeitaNeural is not in the mocked list
    assert azspeech_cli.main(["dialogue", str(path)]) == 2
    assert "ja-JP-KeitaNeural" in capsys.readouterr().err


def test_dialogue_split_needs_concat_format(configured, capsys, tmp_path, monkeypatch):
    path = tmp_path / "s.yaml"
    path.write_text(SCRIPT.replace("ja-JP-KeitaNeural", "en-US-AvaNeural"), encoding="utf-8")
    monkeypatch.setattr(
        azspeech_cli.dialogue.plan_chunks, "__kwdefaults__", {"max_voices": 1, "max_minutes": 8.0}
    )
    code = azspeech_cli.main(
        ["dialogue", str(path), "--format", "ogg-24khz-16bit-mono-opus", "-o", str(tmp_path / "x")]
    )
    assert code == 2
    assert ".mp3 か .wav" in capsys.readouterr().err


def _two_voice_script(tmp_path):
    path = tmp_path / "s.yaml"
    path.write_text(SCRIPT.replace("ja-JP-KeitaNeural", "en-US-AvaNeural"), encoding="utf-8")
    return path


def _limit_chunks(monkeypatch, max_voices=40, max_minutes=8.0):
    monkeypatch.setattr(
        azspeech_cli.dialogue.plan_chunks,
        "__kwdefaults__",
        {"max_voices": max_voices, "max_minutes": max_minutes},
    )


def test_dialogue_dry_run_numbers_each_request(isolated, capsys, tmp_path, monkeypatch):
    _limit_chunks(monkeypatch, max_voices=1)
    path = _two_voice_script(tmp_path)
    assert azspeech_cli.main(["dialogue", str(path), "--dry-run"]) == 0
    out = capsys.readouterr()
    headers = [line for line in out.out.splitlines() if line.startswith("<!--")]
    assert [h.split(", <voice>")[0] for h in headers] == [
        "<!-- request 1/3: lines 1-1",
        "<!-- request 2/3: lines 2-2",
        "<!-- request 3/3: lines 3-3",
    ]
    assert "azspeech: 3 行・3 リクエスト・約 " in out.err


@pytest.mark.parametrize("from_stdin", [False, True])
def test_dialogue_too_long_line_is_usage_error(isolated, capsys, tmp_path, monkeypatch, from_stdin):
    _limit_chunks(monkeypatch, max_minutes=0.000001)
    path = _two_voice_script(tmp_path)
    source = str(path)
    if from_stdin:
        monkeypatch.setattr("sys.stdin", io.StringIO(path.read_text(encoding="utf-8")))
        source = "-"
    assert azspeech_cli.main(["dialogue", source, "--dry-run"]) == 2
    out = capsys.readouterr()
    assert f"azspeech: エラー: {source}: lines[1]（A）だけで約 " in out.err
    assert out.out == ""


def test_dialogue_unknown_output_extension_is_usage_error(configured, capsys, tmp_path):
    _, requests = configured
    path = _two_voice_script(tmp_path)
    target = tmp_path / "o.ogg"
    assert azspeech_cli.main(["dialogue", str(path), "-o", str(target)]) == 2
    out = capsys.readouterr()
    assert "azspeech: エラー: 拡張子 .ogg から出力形式を決められません" in out.err
    assert out.out == ""
    assert not target.exists()
    assert not [r for r in requests if r.url.path.endswith("/v1")]


def test_dialogue_two_requests_reject_non_concat_format(configured, capsys, tmp_path, monkeypatch):
    _, requests = configured
    _limit_chunks(monkeypatch, max_voices=2)
    path = _two_voice_script(tmp_path)
    code = azspeech_cli.main(["dialogue", str(path), "--format", "ogg-24khz-16bit-mono-opus"])
    assert code == 2
    assert "この台本は 2 リクエストに分かれるため" in capsys.readouterr().err
    assert not [r for r in requests if r.url.path.endswith("/v1")]


def test_dialogue_single_request_allows_non_concat_format(configured, capsys, tmp_path):
    _, requests = configured
    path = _two_voice_script(tmp_path)
    target = tmp_path / "x"
    code = azspeech_cli.main(
        ["dialogue", str(path), "--format", "ogg-24khz-16bit-mono-opus", "-o", str(target)]
    )
    assert code == 0
    out = capsys.readouterr()
    written = tmp_path.resolve() / "x.ogg"
    assert out.out == f"{written}\n"
    assert written.read_bytes() == b"AUDIO"
    assert "azspeech: 合成します: 3 行・1 リクエスト・約 " in out.err
    assert "azspeech: リクエスト " not in out.err
    assert requests[-1].headers["X-Microsoft-OutputFormat"] == "ogg-24khz-16bit-mono-opus"


def test_dialogue_reports_progress_per_request(configured, capsys, tmp_path, monkeypatch):
    _limit_chunks(monkeypatch, max_voices=2)
    path = _two_voice_script(tmp_path)
    assert azspeech_cli.main(["dialogue", str(path), "-o", str(tmp_path / "o.mp3")]) == 0
    progress = [
        line
        for line in capsys.readouterr().err.splitlines()
        if line.startswith("azspeech: リクエスト ")
    ]
    assert progress == ["azspeech: リクエスト 1/2", "azspeech: リクエスト 2/2"]


def test_dialogue_concat_failure_writes_nothing(configured, capsys, tmp_path, monkeypatch):
    _limit_chunks(monkeypatch, max_voices=2)
    path = _two_voice_script(tmp_path)
    target = tmp_path / "o.wav"
    # the mocked audio is not a RIFF file, so joining the two pieces fails
    assert azspeech_cli.main(["dialogue", str(path), "-o", str(target)]) == 1
    out = capsys.readouterr()
    assert "azspeech: エラー: 1 個目の音声を wav として読めません" in out.err
    assert out.out == ""
    assert not target.exists()


def test_dialogue_without_settings_exit_1(isolated, capsys, tmp_path):
    path = _two_voice_script(tmp_path)
    assert azspeech_cli.main(["dialogue", str(path)]) == 1
    out = capsys.readouterr()
    assert "AZURE_SPEECH_KEY" in out.err
    assert out.out == ""


def test_dialogue_script_error_exit_2(isolated, capsys, tmp_path):
    path = tmp_path / "s.yaml"
    path.write_text("cast: {A: ja-JP-NanamiNeural}\nlines: [{Z: x}]\n", encoding="utf-8")
    assert azspeech_cli.main(["dialogue", str(path), "--dry-run"]) == 2
    assert "cast にありません" in capsys.readouterr().err


@pytest.mark.parametrize("command", [["say", "--ssml"], ["dialogue"]])
def test_non_utf8_input_file_exit_1(configured, capsys, tmp_path, command):
    _, requests = configured
    path = tmp_path / "input.txt"
    path.write_bytes("こんにちは".encode("cp932"))
    assert azspeech_cli.main([*command, str(path)]) == 1
    err = capsys.readouterr().err
    assert str(path) in err
    assert "を読めません" in err
    assert requests == []


def test_dialogue_dry_run_continues_with_non_utf8_config(isolated, capsys, tmp_path):
    _, home = isolated
    (home / "config.toml").write_bytes('region = "東日本"\n'.encode("cp932"))
    assert azspeech_cli.main(["dialogue", str(_two_voice_script(tmp_path)), "--dry-run"]) == 0
    assert "<speak" in capsys.readouterr().out
