import xml.dom.minidom

import pytest

from azspeech_core import ssml


def test_build_ssml_escapes_and_is_well_formed():
    doc = ssml.build_ssml('A & B <"こんにちは">', "ja-JP-NanamiNeural")
    xml.dom.minidom.parseString(doc)  # raises if malformed
    assert 'xml:lang="ja-JP"' in doc
    assert "A &amp; B &lt;&quot;こんにちは&quot;&gt;" in doc


def test_build_ssml_with_style_and_prosody():
    doc = ssml.build_ssml(
        "やあ", "ja-JP-NanamiNeural", rate="+10%", pitch="-2st", style="cheerful", style_degree=1.5
    )
    xml.dom.minidom.parseString(doc)
    assert '<mstts:express-as style="cheerful" styledegree="1.5">' in doc
    assert '<prosody rate="+10%" pitch="-2st">やあ</prosody>' in doc


def test_locale_from_hd_voice():
    assert ssml.locale_from_voice("ja-JP-Nanami:DragonHDLatestNeural") == "ja-JP"
    with pytest.raises(ssml.SsmlOptionError):
        ssml.locale_from_voice("Nanami")


@pytest.mark.parametrize("opt", [{"style": "cheerful"}, {"rate": "+10%"}, {"pitch": "high"}])
def test_hd_voice_rejects_style_and_prosody(opt):
    with pytest.raises(ssml.SsmlOptionError, match="HD 音声"):
        ssml.build_ssml("x", "ja-JP-Masaru:DragonHDLatestNeural", **opt)


def test_hd_voice_plain_text_ok():
    doc = ssml.build_ssml("x", "ja-JP-Masaru:DragonHDLatestNeural")
    assert 'name="ja-JP-Masaru:DragonHDLatestNeural"' in doc


@pytest.mark.parametrize(
    "opt",
    [{"rate": "fastest"}, {"pitch": "+5"}, {"style": "a b"}, {"style_degree": 1.0}],
)
def test_malformed_options(opt):
    with pytest.raises(ssml.SsmlOptionError):
        ssml.build_ssml("x", "ja-JP-NanamiNeural", **opt)


def test_billable_characters_counts_kanji_twice_and_skips_speak_voice():
    doc = ssml.build_ssml("漢字かな", "ja-JP-NanamiNeural")
    assert ssml.billable_characters(doc) == 2 * 2 + 2
    styled = ssml.build_ssml("a", "ja-JP-NanamiNeural", style="chat")
    # express-as markup is billed
    assert ssml.billable_characters(styled) > 1


def test_estimate_minutes():
    assert ssml.estimate_minutes("あ" * 300, "ja-JP", 300) == pytest.approx(1.0)
    assert ssml.estimate_minutes("あ" * 600, "ja-JP", None) == pytest.approx(2.0)
    assert ssml.estimate_minutes("one two three", "en-US", 3) == pytest.approx(1.0)
