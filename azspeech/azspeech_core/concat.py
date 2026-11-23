"""Joining synthesized audio pieces into one file without ffmpeg.

- mp3: Azure's mp3 is CBR MPEG frames with no ID3/Xing header, so the frames are
  concatenated as-is. ID3v2/ID3v1 tags and a leading Xing/Info frame are stripped from
  every piece in case Azure starts adding them (they would make players show the first
  piece's length).
- wav: ``wave`` reads the PCM frames and writes one RIFF file; all pieces must share
  channels, sample width and rate.
"""

from __future__ import annotations

import io
import wave

CONCAT_EXTENSIONS = (".mp3", ".wav")


class ConcatError(ValueError):
    pass


# --- mp3 ---------------------------------------------------------------------------------

# Layer III bitrates (kbps) by bitrate index.
_BITRATES_V1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_BITRATES_V2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
_SAMPLE_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def strip_id3(data: bytes) -> bytes:
    if data[:3] == b"ID3" and len(data) >= 10:
        size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
        footer = 10 if data[5] & 0x10 else 0
        data = data[10 + size + footer :]
    if len(data) >= 128 and data[-128:-125] == b"TAG":
        data = data[:-128]
    return data


def _frame_info(data: bytes) -> tuple[int, int] | None:
    """``(frame length, side-info length)`` of a Layer III frame at offset 0."""
    if len(data) < 4 or data[0] != 0xFF or (data[1] & 0xE0) != 0xE0:
        return None
    version = (data[1] >> 3) & 0x3  # 3 = MPEG1, 2 = MPEG2, 0 = MPEG2.5
    layer = (data[1] >> 1) & 0x3  # 1 = Layer III
    if version == 1 or layer != 1:
        return None
    bitrate_index = data[2] >> 4
    rate_index = (data[2] >> 2) & 0x3
    if bitrate_index in (0, 15) or rate_index == 3:
        return None
    padding = (data[2] >> 1) & 0x1
    mono = (data[3] >> 6) == 3
    kbps = (_BITRATES_V1 if version == 3 else _BITRATES_V2)[bitrate_index]
    sample_rate = _SAMPLE_RATES[version][rate_index]
    coefficient = 144 if version == 3 else 72
    length = coefficient * kbps * 1000 // sample_rate + padding
    if version == 3:
        side = 17 if mono else 32
    else:
        side = 9 if mono else 17
    return length, side


def strip_xing(data: bytes) -> bytes:
    info = _frame_info(data)
    if info is None:
        return data
    length, side = info
    tag = data[4 + side : 8 + side]
    if tag in (b"Xing", b"Info"):
        return data[length:]
    return data


def concat_mp3(pieces: list[bytes]) -> bytes:
    return b"".join(strip_xing(strip_id3(p)) for p in pieces)


# --- wav ---------------------------------------------------------------------------------


def concat_wav(pieces: list[bytes]) -> bytes:
    params = None
    frames: list[bytes] = []
    for i, piece in enumerate(pieces, start=1):
        try:
            with wave.open(io.BytesIO(piece), "rb") as reader:
                current = (reader.getnchannels(), reader.getsampwidth(), reader.getframerate())
                if params is None:
                    params = current
                elif current != params:
                    raise ConcatError(
                        f"{i} 個目の音声の形式 {current} が 1 個目 {params} と違うためつなげません"
                    )
                frames.append(reader.readframes(reader.getnframes()))
        except (wave.Error, EOFError) as exc:
            raise ConcatError(f"{i} 個目の音声を wav として読めません: {exc}") from exc
    if params is None:
        raise ConcatError("つなぐ音声がありません")
    out = io.BytesIO()
    with wave.open(out, "wb") as writer:
        writer.setnchannels(params[0])
        writer.setsampwidth(params[1])
        writer.setframerate(params[2])
        writer.writeframes(b"".join(frames))
    return out.getvalue()


def concat_audio(pieces: list[bytes], extension: str) -> bytes:
    if len(pieces) == 1:
        return pieces[0]
    if extension == ".mp3":
        return concat_mp3(pieces)
    if extension == ".wav":
        return concat_wav(pieces)
    raise ConcatError(
        f"{extension} の音声はつなげません（分割が要る台本の出力は .mp3 か .wav にしてください）"
    )
