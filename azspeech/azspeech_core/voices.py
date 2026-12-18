"""Filtering and display of the voice list."""

from __future__ import annotations

from typing import Any


def voice_kind(voice: dict[str, Any]) -> str:
    return "hd" if voice.get("VoiceType") == "NeuralHD" else "neural"


def filter_voices(
    voices: list[dict[str, Any]],
    *,
    locale: str | None = None,
    gender: str | None = None,
    kind: str | None = None,
    with_styles: bool = False,
    name: str | None = None,
) -> list[dict[str, Any]]:
    """``locale`` matches the full locale (``ja-JP``) or just the language (``ja``)."""
    result = []
    for v in voices:
        loc = str(v.get("Locale", "")).lower()
        if locale:
            want = locale.lower()
            if loc != want and loc.split("-")[0] != want:
                continue
        if gender and str(v.get("Gender", "")).lower() != gender.lower():
            continue
        if kind and voice_kind(v) != kind:
            continue
        if with_styles and not v.get("StyleList"):
            continue
        if name and name.lower() not in str(v.get("ShortName", "")).lower():
            continue
        result.append(v)
    return sorted(
        result, key=lambda v: (v.get("Locale", ""), voice_kind(v), v.get("ShortName", ""))
    )


def find_voice(voices: list[dict[str, Any]], short_name: str) -> dict[str, Any] | None:
    return next((v for v in voices if v.get("ShortName") == short_name), None)


def words_per_minute(voice: dict[str, Any] | None) -> float | None:
    try:
        return float(voice["WordsPerMinute"]) if voice else None
    except (KeyError, TypeError, ValueError):
        return None


def format_table(voices: list[dict[str, Any]]) -> str:
    headers = ("ShortName", "Gender", "Type", "Status", "Styles", "LocalName")
    rows = [
        (
            str(v.get("ShortName", "")),
            str(v.get("Gender", "")),
            voice_kind(v),
            str(v.get("Status", "")),
            ",".join(v.get("StyleList") or []) or "-",
            str(v.get("LocalName", "")),
        )
        for v in voices
    ]
    widths = [
        max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)
    ]
    lines = ["  ".join(h.ljust(w) for h, w in zip(headers, widths, strict=False)).rstrip()]
    lines += ["  ".join(c.ljust(w) for c, w in zip(r, widths, strict=False)).rstrip() for r in rows]
    return "\n".join(lines)
