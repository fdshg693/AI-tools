"""SSML building, option checks, and estimates (billing characters, audio length).

Step4 (``dialogue``) reuses ``escape_text``, ``voice_element`` and the estimators.
"""

from __future__ import annotations

import re
from xml.sax.saxutils import escape

SSML_NS = "http://www.w3.org/2001/10/synthesis"
MSTTS_NS = "https://www.w3.org/2001/mstts"

_RATE_RE = re.compile(
    r"^(x-slow|slow|medium|fast|x-fast|default|[+-]?\d+(\.\d+)?%|\d+(\.\d+)?)$", re.IGNORECASE
)
_PITCH_RE = re.compile(
    r"^(x-low|low|medium|high|x-high|default|[+-]?\d+(\.\d+)?(%|st|Hz)|\d+(\.\d+)?Hz)$",
    re.IGNORECASE,
)
_STYLE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


class SsmlOptionError(ValueError):
    """Options that the voice cannot honour, or that are malformed."""


def escape_text(text: str) -> str:
    return escape(text, {'"': "&quot;", "'": "&apos;"})


def locale_from_voice(voice: str) -> str:
    """``ja-JP-NanamiNeural`` / ``ja-JP-Nanami:DragonHDLatestNeural`` -> ``ja-JP``."""
    parts = voice.split("-")
    if len(parts) < 3:
        raise SsmlOptionError(
            f"声の名前 {voice!r} からロケールを読めません（例: ja-JP-NanamiNeural）"
        )
    return f"{parts[0]}-{parts[1]}"


def is_hd_voice(voice: str) -> bool:
    return ":DragonHD" in voice


def check_options(
    voice: str,
    *,
    rate: str | None = None,
    pitch: str | None = None,
    style: str | None = None,
    style_degree: float | None = None,
) -> None:
    """Fail before synthesis instead of letting Azure silently ignore an option."""
    if is_hd_voice(voice):
        given = [
            flag
            for flag, value in (("--style", style), ("--rate", rate), ("--pitch", pitch))
            if value is not None
        ]
        if given:
            raise SsmlOptionError(
                f"HD 音声 {voice} は {', '.join(given)} に対応しません（express-as・prosody は無視される）。"
                "これらを外すか、ja-JP-NanamiNeural などの標準の声を使ってください。"
            )
    if rate is not None and not _RATE_RE.match(rate):
        raise SsmlOptionError(f"--rate {rate!r} は使えません（例: +10%、-20%、1.2、slow）")
    if pitch is not None and not _PITCH_RE.match(pitch):
        raise SsmlOptionError(f"--pitch {pitch!r} は使えません（例: +5%、-2st、+50Hz、high）")
    if style is not None and not _STYLE_RE.match(style):
        raise SsmlOptionError(f"--style {style!r} は使えません（例: cheerful）")
    if style_degree is not None:
        if style is None:
            raise SsmlOptionError("--style-degree は --style と一緒に指定してください")
        if not 0.01 <= style_degree <= 2:
            raise SsmlOptionError("--style-degree は 0.01〜2 の範囲で指定してください")


def voice_element(
    voice: str,
    text: str,
    *,
    rate: str | None = None,
    pitch: str | None = None,
    style: str | None = None,
    style_degree: float | None = None,
) -> str:
    """One ``<voice>`` element with optional ``express-as`` / ``prosody`` around escaped text."""
    body = escape_text(text)
    prosody_attrs = "".join(
        f' {name}="{escape_text(value)}"'
        for name, value in (("rate", rate), ("pitch", pitch))
        if value is not None
    )
    if prosody_attrs:
        body = f"<prosody{prosody_attrs}>{body}</prosody>"
    if style is not None:
        degree = f' styledegree="{style_degree:g}"' if style_degree is not None else ""
        body = f'<mstts:express-as style="{escape_text(style)}"{degree}>{body}</mstts:express-as>'
    return f'<voice name="{escape_text(voice)}">{body}</voice>'


def speak_document(inner: str, lang: str) -> str:
    return (
        f'<speak version="1.0" xmlns="{SSML_NS}" xmlns:mstts="{MSTTS_NS}" '
        f'xml:lang="{escape_text(lang)}">{inner}</speak>'
    )


def build_ssml(
    text: str,
    voice: str,
    *,
    rate: str | None = None,
    pitch: str | None = None,
    style: str | None = None,
    style_degree: float | None = None,
) -> str:
    check_options(voice, rate=rate, pitch=pitch, style=style, style_degree=style_degree)
    element = voice_element(
        voice, text, rate=rate, pitch=pitch, style=style, style_degree=style_degree
    )
    return speak_document(element, locale_from_voice(voice))


# --- estimates ---------------------------------------------------------------------------

_SPEAK_VOICE_TAG_RE = re.compile(r"</?(speak|voice)\b[^>]*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]*>")


def _is_ideograph(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF  # CJK Unified Ideographs
        or 0x3400 <= code <= 0x4DBF  # Extension A
        or 0xF900 <= code <= 0xFAFF  # Compatibility Ideographs
        or 0x20000 <= code <= 0x3134F  # Extensions B-G
    )


def billable_characters(ssml: str) -> int:
    """Azure's rule: markup counts except ``<speak>``/``<voice>``; each ideograph counts 2."""
    body = _SPEAK_VOICE_TAG_RE.sub("", ssml).strip()
    return sum(2 if _is_ideograph(ch) else 1 for ch in body)


_CHAR_COUNTED_LANGS = {"ja", "zh", "yue", "wuu"}
FALLBACK_WPM = {"ja": 300, "zh": 250}
DEFAULT_WPM = 150


def spoken_units(text: str, locale: str) -> int:
    """Characters for languages written without spaces, words otherwise (matches WordsPerMinute)."""
    lang = locale.split("-")[0].lower()
    plain = _TAG_RE.sub(" ", text)
    if lang in _CHAR_COUNTED_LANGS:
        return sum(1 for ch in plain if not ch.isspace())
    return len(plain.split())


def estimate_minutes(text: str, locale: str, wpm: float | None) -> float:
    lang = locale.split("-")[0].lower()
    rate = wpm or FALLBACK_WPM.get(lang, DEFAULT_WPM)
    return spoken_units(text, locale) / rate
