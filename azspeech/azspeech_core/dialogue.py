"""Dialogue script -> SSML requests (split at line boundaries).

Splitting is the normal path, not an exception: one request holds at most
``MAX_VOICES`` ``<voice>`` elements and about ``MAX_MINUTES`` of audio (Azure's limits are
50 and 10 minutes; audio past 10 minutes is silently cut). A line is never split; a
single line over the limit is an error. Consecutive lines by the same speaker with the
same delivery share one ``<voice>`` (``<break>`` between them).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from azspeech_core import ssml
from azspeech_core.script import Delivery, Line, Script

MAX_VOICES = 40
MAX_MINUTES = 8.0


class DialogueError(ValueError):
    pass


@dataclass
class Group:
    """Lines that go into one ``<voice>`` element."""

    speaker: str
    voice: str
    delivery: Delivery
    lines: list[Line] = field(default_factory=list)

    def accepts(self, line: Line) -> bool:
        return line.speaker == self.speaker and line.delivery == self.delivery

    def to_ssml(self) -> str:
        parts: list[str] = []
        for line in self.lines:
            if line.pause_ms:
                parts.append(ssml.break_element(line.pause_ms))
            parts.append(ssml.escape_text(line.text))
        d = self.delivery
        return ssml.wrap_voice(
            self.voice,
            "".join(parts),
            rate=d.rate,
            pitch=d.pitch,
            style=d.style,
            style_degree=d.style_degree,
        )


@dataclass
class Chunk:
    """One synthesis request."""

    groups: list[Group] = field(default_factory=list)
    minutes: float = 0.0

    @property
    def lines(self) -> list[Line]:
        return [line for g in self.groups for line in g.lines]

    def would_merge(self, line: Line) -> bool:
        return bool(self.groups) and self.groups[-1].accepts(line)

    def add(self, line: Line, minutes: float) -> None:
        if not self.would_merge(line):
            self.groups.append(Group(line.speaker, line.voice, line.delivery))
        self.groups[-1].lines.append(line)
        self.minutes += minutes

    def to_ssml(self, lang: str) -> str:
        return ssml.speak_document("".join(g.to_ssml() for g in self.groups), lang)


WpmLookup = Callable[[str], float | None]


def line_minutes(line: Line, wpm: WpmLookup) -> float:
    locale = ssml.locale_from_voice(line.voice)
    speech = ssml.estimate_minutes(line.text, locale, wpm(line.voice))
    speech /= ssml.rate_factor(line.delivery.rate)
    return speech + (line.pause_ms or 0) / 60000.0


def plan_chunks(
    script: Script,
    wpm: WpmLookup = lambda _voice: None,
    *,
    max_voices: int = MAX_VOICES,
    max_minutes: float = MAX_MINUTES,
) -> list[Chunk]:
    chunks = [Chunk()]
    for line in script.lines:
        minutes = line_minutes(line, wpm)
        if minutes > max_minutes:
            raise DialogueError(
                f"lines[{line.number}]（{line.speaker}）だけで約 {minutes:.1f} 分になり、"
                f"1 回の合成の目安 {max_minutes:g} 分を超えます。セリフを複数の行に分けてください"
            )
        current = chunks[-1]
        voices_after = len(current.groups) + (0 if current.would_merge(line) else 1)
        if current.groups and (
            voices_after > max_voices or current.minutes + minutes > max_minutes
        ):
            current = Chunk()
            chunks.append(current)
        current.add(line, minutes)
    return chunks
