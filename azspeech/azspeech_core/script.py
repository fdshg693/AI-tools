"""Loading and validating dialogue scripts (YAML).

Format::

    cast:                       # speaker name -> voice (string) or settings (mapping)
      A: ja-JP-KeitaNeural
      B:
        voice: ja-JP-NanamiNeural
        style: cheerful         # optional: style, style_degree, rate, pitch
    defaults:                   # optional
      pause: 300ms              # silence before every line except the first
    lines:
      - A: こんにちは            # shorthand: <speaker>: <text>
      - B: やあ
        style: chat             # per-line overrides (null clears the cast's value)
        pause: 1s               # silence before this line (overrides defaults.pause)
      - speaker: A              # explicit form
        text: 元気？

Validation that needs no API call happens here (unknown speakers, empty lines, option
formats, options HD voices cannot honour). ``check_voices`` adds the checks against the
voice list (the voice exists, the style is in its ``StyleList``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import yaml

from azspeech_core import ssml

DELIVERY_KEYS = ("style", "style_degree", "rate", "pitch")
CAST_KEYS = frozenset({"voice", *DELIVERY_KEYS})
DEFAULTS_KEYS = frozenset({"pause"})
LINE_KEYS = frozenset({"speaker", "text", "pause", *DELIVERY_KEYS})
TOP_KEYS = frozenset({"cast", "defaults", "lines"})

_PAUSE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s)\s*$", re.IGNORECASE)


class ScriptError(ValueError):
    """The script is malformed or asks for something the voices cannot do."""


@dataclass(frozen=True)
class Delivery:
    style: str | None = None
    style_degree: float | None = None
    rate: str | None = None
    pitch: str | None = None


@dataclass(frozen=True)
class CastMember:
    name: str
    voice: str
    delivery: Delivery


@dataclass(frozen=True)
class Line:
    number: int  # 1-based position in ``lines``
    speaker: str
    voice: str
    text: str
    delivery: Delivery
    pause_ms: int | None  # silence before this line; None = no <break>


@dataclass(frozen=True)
class Script:
    cast: dict[str, CastMember]
    lines: list[Line]

    @property
    def lang(self) -> str:
        return ssml.locale_from_voice(self.lines[0].voice)


def parse_pause(value: Any, where: str) -> int:
    """``300`` / ``"300ms"`` / ``"1.5s"`` -> milliseconds (0..20000)."""
    if isinstance(value, bool):
        raise ScriptError(f"{where}: pause に真偽値は使えません（例: 300ms、1s）")
    if isinstance(value, int | float):
        ms = float(value)
    elif isinstance(value, str) and (m := _PAUSE_RE.match(value)):
        ms = float(m.group(1)) * (1000 if m.group(2).lower() == "s" else 1)
    else:
        raise ScriptError(f"{where}: pause {value!r} は使えません（例: 300ms、1s、500）")
    if not 0 <= ms <= ssml.MAX_BREAK_MS:
        raise ScriptError(f"{where}: pause は 0〜{ssml.MAX_BREAK_MS}ms の範囲で指定してください")
    return round(ms)


def _str_option(value: Any, key: str, where: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise ScriptError(f"{where}: {key} は文字列で指定してください")
    return str(value)


def _degree(value: Any, where: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ScriptError(f"{where}: style_degree は数値で指定してください（0.01〜2）")
    return float(value)


def _delivery_fields(raw: dict[str, Any], where: str) -> dict[str, Any]:
    """Only the delivery keys present in ``raw`` (an explicit null stays as None)."""
    fields: dict[str, Any] = {}
    for key in DELIVERY_KEYS:
        if key in raw:
            value = raw[key]
            fields[key] = (
                _degree(value, where) if key == "style_degree" else _str_option(value, key, where)
            )
    return fields


def _check_delivery(voice: str, delivery: Delivery, where: str) -> None:
    try:
        ssml.check_options(
            voice,
            rate=delivery.rate,
            pitch=delivery.pitch,
            style=delivery.style,
            style_degree=delivery.style_degree,
            names={k: k for k in DELIVERY_KEYS},
        )
    except ssml.SsmlOptionError as exc:
        raise ScriptError(f"{where}: {exc}") from exc


def _unknown(keys: set[str], allowed: frozenset[str], where: str) -> None:
    extra = sorted(keys - allowed)
    if extra:
        raise ScriptError(
            f"{where}: 知らないキー {', '.join(extra)}（使えるのは {', '.join(sorted(allowed))}）"
        )


def _parse_cast(raw: Any) -> dict[str, CastMember]:
    if not isinstance(raw, dict) or not raw:
        raise ScriptError("cast: 話者名 → 声 の対応を 1 人以上書いてください")
    cast: dict[str, CastMember] = {}
    for name_raw, spec in raw.items():
        name = str(name_raw)
        where = f"cast.{name}"
        if isinstance(spec, str):
            spec = {"voice": spec}
        if not isinstance(spec, dict):
            raise ScriptError(f"{where}: 声の名前か、voice を含むマッピングを書いてください")
        _unknown(set(map(str, spec)), CAST_KEYS, where)
        voice = spec.get("voice")
        if not isinstance(voice, str) or not voice.strip():
            raise ScriptError(f"{where}: voice（例: ja-JP-NanamiNeural）が必要です")
        voice = voice.strip()
        try:
            ssml.locale_from_voice(voice)
        except ssml.SsmlOptionError as exc:
            raise ScriptError(f"{where}: {exc}") from exc
        delivery = Delivery(**_delivery_fields(spec, where))
        _check_delivery(voice, delivery, where)
        cast[name] = CastMember(name=name, voice=voice, delivery=delivery)
    return cast


def _parse_line(
    raw: Any, number: int, cast: dict[str, CastMember], default_pause: int | None
) -> Line:
    where = f"lines[{number}]"
    if not isinstance(raw, dict) or not raw:
        raise ScriptError(
            f"{where}: 「話者名: セリフ」か speaker と text のマッピングを書いてください"
        )
    raw = {str(k): v for k, v in raw.items()}
    shorthand = [k for k in raw if k not in LINE_KEYS]
    if shorthand:
        if len(shorthand) > 1 or "speaker" in raw or "text" in raw:
            unknown = ", ".join(k for k in shorthand if k not in cast) or ", ".join(shorthand)
            raise ScriptError(
                f"{where}: 話者の指定が曖昧です（{unknown}）。「話者名: セリフ」は 1 行に 1 つだけ書き、"
                "speaker/text と混ぜないでください"
            )
        speaker, text = shorthand[0], raw[shorthand[0]]
    else:
        speaker, text = raw.get("speaker"), raw.get("text")
        if speaker is None:
            raise ScriptError(f"{where}: speaker がありません")
        speaker = str(speaker)
    if speaker not in cast:
        raise ScriptError(
            f"{where}: 話者 {speaker!r} が cast にありません（cast: {', '.join(cast)}）"
        )
    where = f"{where}（{speaker}）"
    if isinstance(text, bool) or not isinstance(text, str | int | float):
        raise ScriptError(f"{where}: セリフは文字列で書いてください")
    text = str(text).strip()
    if not text:
        raise ScriptError(f"{where}: セリフが空です")

    member = cast[speaker]
    base = member.delivery
    overrides = _delivery_fields(raw, where)
    delivery = Delivery(**{k: overrides.get(k, getattr(base, k)) for k in DELIVERY_KEYS})
    _check_delivery(member.voice, delivery, where)

    if "pause" in raw:
        pause = parse_pause(raw["pause"], where)
        if ssml.is_omni_voice(member.voice):
            raise ScriptError(
                f"{where}: DragonHDOmni の声 {member.voice} は間合い（break）に対応しません。pause を外してください"
            )
    else:
        # The first line gets no default pause; Omni voices cannot take <break> at all.
        pause = None if number == 1 or ssml.is_omni_voice(member.voice) else default_pause
    return Line(
        number=number,
        speaker=speaker,
        voice=member.voice,
        text=text,
        delivery=delivery,
        pause_ms=pause or None,
    )


def parse_script(data: Any) -> Script:
    if not isinstance(data, dict):
        raise ScriptError("台本のトップレベルは cast・lines（と任意の defaults）のマッピングです")
    data = {str(k): v for k, v in data.items()}
    _unknown(set(data), TOP_KEYS, "トップレベル")
    cast = _parse_cast(data.get("cast"))

    defaults = data.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise ScriptError("defaults: マッピングで書いてください（例: pause: 300ms）")
    defaults = {str(k): v for k, v in defaults.items()}
    _unknown(set(defaults), DEFAULTS_KEYS, "defaults")
    default_pause = parse_pause(defaults["pause"], "defaults") if "pause" in defaults else None

    raw_lines = data.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise ScriptError("lines: セリフを 1 行以上、リストで書いてください")
    lines = [_parse_line(raw, i, cast, default_pause) for i, raw in enumerate(raw_lines, start=1)]
    return Script(cast=cast, lines=lines)


def load_script(text: str, source: str = "台本") -> Script:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ScriptError(f"{source} を YAML として読めません: {exc}") from exc
    return parse_script(data)


def check_voices(script: Script, voice_list: list[dict[str, Any]]) -> None:
    """Every cast voice exists, and every style used is in that voice's ``StyleList``."""
    by_name = {v.get("ShortName"): v for v in voice_list}
    for member in script.cast.values():
        if member.voice not in by_name:
            raise ScriptError(
                f"cast.{member.name}: 声 {member.voice} がこのリージョンにありません"
                "（`azspeech voices --locale ja-JP` で確認）"
            )
    for line in script.lines:
        style = line.delivery.style
        if style is None:
            continue
        styles = by_name[line.voice].get("StyleList") or []
        if style not in styles:
            available = ", ".join(styles) if styles else "なし"
            raise ScriptError(
                f"lines[{line.number}]（{line.speaker}）: 声 {line.voice} はスタイル {style!r} に対応しません"
                f"（対応するスタイル: {available}）。Azure は未対応のスタイルを黙って無視します"
            )
