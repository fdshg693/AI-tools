"""Output format selection and audio file writing."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

FORMAT_BY_EXTENSION = {
    ".mp3": "audio-24khz-96kbitrate-mono-mp3",
    ".wav": "riff-24khz-16bit-mono-pcm",
}
DEFAULT_EXTENSION = ".mp3"


class OutputError(ValueError):
    pass


def extension_for_format(output_format: str) -> str:
    name = output_format.lower()
    if name.startswith("riff-"):
        return ".wav"
    if name.endswith("-mp3"):
        return ".mp3"
    if name.startswith("ogg-"):
        return ".ogg"
    if name.startswith("webm-"):
        return ".webm"
    return ".bin"


def choose_format(output: Path | None, explicit: str | None) -> tuple[str, str]:
    """Return ``(X-Microsoft-OutputFormat value, file extension)``.

    ``--format`` wins; otherwise the ``-o`` extension decides; otherwise mp3.
    """
    if explicit:
        return explicit, (
            output.suffix.lower() if output and output.suffix else extension_for_format(explicit)
        )
    if output is None or not output.suffix:
        return FORMAT_BY_EXTENSION[DEFAULT_EXTENSION], DEFAULT_EXTENSION
    ext = output.suffix.lower()
    if ext not in FORMAT_BY_EXTENSION:
        known = ", ".join(FORMAT_BY_EXTENSION)
        raise OutputError(
            f"拡張子 {ext} から出力形式を決められません（対応: {known}）。"
            "ほかの形式は --format に Azure の形式名を渡してください。"
        )
    return FORMAT_BY_EXTENSION[ext], ext


def resolve_output_path(
    output: Path | None, extension: str, output_dir: Path, prefix: str, now: datetime | None = None
) -> Path:
    """``-o`` as given (relative to cwd); otherwise ``<output_dir>/<prefix>-<timestamp><ext>``."""
    if output is not None:
        path = output.expanduser()
        if not path.suffix:
            path = path.with_suffix(extension)
        return path.resolve()
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    candidate = output_dir / f"{prefix}-{stamp}{extension}"
    n = 2
    while candidate.exists():
        candidate = output_dir / f"{prefix}-{stamp}-{n}{extension}"
        n += 1
    return candidate.resolve()


def write_audio(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.part")
    tmp.write_bytes(data)
    tmp.replace(path)
