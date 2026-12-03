"""Output paths, file writing, sidecar JSON and the token fields of the JSON records."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from . import postprocess, tokens

FORMAT_BY_EXTENSION = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}
EXTENSION_BY_FORMAT = {"png": ".png", "jpeg": ".jpg", "webp": ".webp"}
FORMAT_CHOICES = ("png", "jpeg", "webp")
DEFAULT_FORMAT = "png"


class OutputError(ValueError):
    """A usage problem with -o / --format (exit code 2)."""


class OverwriteError(OSError):
    """A target file already exists and --force was not given (exit code 1)."""


def normalize_format(name: str) -> str:
    value = name.lower().strip()
    if value == "jpg":
        value = "jpeg"
    if value not in FORMAT_CHOICES:
        raise OutputError(f"--format は {', '.join(FORMAT_CHOICES)} のどれか: {name!r}")
    return value


def choose_format(output: Path | None, explicit: str | None) -> str:
    """``--format`` and the ``-o`` extension must agree; either decides; else png."""
    fmt = normalize_format(explicit) if explicit else None
    if output is not None and output.suffix:
        ext = output.suffix.lower()
        if ext not in FORMAT_BY_EXTENSION:
            raise OutputError(
                f"拡張子 {ext} は書けません（対応: {', '.join(FORMAT_BY_EXTENSION)}）"
            )
        from_ext = FORMAT_BY_EXTENSION[ext]
        if fmt and fmt != from_ext:
            raise OutputError(f"--format {fmt} と -o の拡張子 {ext} が食い違っています")
        return from_ext
    return fmt or DEFAULT_FORMAT


def slugify(prompt: str, limit: int = 40) -> str:
    words = re.findall(r"[a-z0-9]+", prompt.lower())
    slug = ""
    for word in words:
        candidate = f"{slug}-{word}" if slug else word
        if len(candidate) > limit:
            break
        slug = candidate
    return slug or "image"


def resolve_paths(
    output: Path | None,
    fmt: str,
    n: int,
    output_dir: Path,
    prompt: str,
    now: datetime | None = None,
) -> list[Path]:
    """Target image paths. ``-o`` is relative to the cwd; n>1 adds ``-1``, ``-2``, ...

    Without ``-o``: ``<output_dir>/<slug>-<timestamp>.<ext>``, never clashing with an
    existing file.
    """
    ext = EXTENSION_BY_FORMAT[fmt]
    if output is not None:
        base = output.expanduser()
        if not base.suffix:
            base = base.with_suffix(ext)
        base = base.resolve()
        if n == 1:
            return [base]
        return [base.with_name(f"{base.stem}-{i}{base.suffix}") for i in range(1, n + 1)]
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    stem = f"{slugify(prompt)}-{stamp}"
    k = 1
    while True:
        name = stem if k == 1 else f"{stem}-{k}"
        if n == 1:
            paths = [output_dir / f"{name}{ext}"]
        else:
            paths = [output_dir / f"{name}-{i}{ext}" for i in range(1, n + 1)]
        if not any(c.exists() for p in paths for c in companions(p)):
            return [p.resolve() for p in paths]
        k += 1


def sidecar_path(image: Path) -> Path:
    return image.with_suffix(".json")


def preview_candidates(image: Path) -> list[Path]:
    """Both possible preview names (``.jpg``, or ``.webp`` for transparent images)."""
    return [postprocess.preview_path(image, transparent) for transparent in (False, True)]


def companions(image: Path, sidecar: bool = True, preview: bool = True) -> list[Path]:
    out = [image]
    if sidecar:
        out.append(sidecar_path(image))
    if preview:
        out += preview_candidates(image)
    return out


def check_overwrite(paths: list[Path], force: bool, sidecar: bool, preview: bool = False) -> None:
    if force:
        return
    existing = [c for p in paths for c in companions(p, sidecar, preview) if c.exists()]
    if existing:
        listed = ", ".join(str(p) for p in existing)
        raise OverwriteError(f"既にファイルがあります: {listed}（上書きするなら --force）")


def token_fields(
    width: int,
    height: int,
    tier: str,
    *,
    pil_format: str | None = None,
    mode: str | None = None,
    frames: int = 1,
    size_bytes: int | None = None,
) -> dict[str, Any]:
    """``tokens_estimate`` / ``read_size`` / ``read_warnings`` for one image."""
    est = tokens.estimate(width, height, tier)
    fields: dict[str, Any] = {"tokens_estimate": est.tokens, "token_tier": est.tier}
    if est.resized:
        fields["read_size"] = "x".join(map(str, est.read_size))
    warnings = tokens.read_warnings(
        width,
        height,
        est,
        pil_format=pil_format,
        mode=mode,
        frames=frames,
        size_bytes=size_bytes,
    )
    if warnings:
        fields["read_warnings"] = warnings
    return fields


def write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.part")
    tmp.write_bytes(data)
    tmp.replace(path)


def write_sidecar(image: Path, payload: dict[str, Any]) -> Path:
    path = sidecar_path(image)
    write_bytes(path, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return path
