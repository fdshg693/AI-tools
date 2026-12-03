"""Pillow post-processing: fit to a target size, encode, and the downscaled preview.

The preview is a separate small file meant for an agent to Read instead of the original
(``<name>.preview.jpg``, or ``.webp`` when the image has transparency). It is always saved
as RGB / RGBA (never CMYK) so Claude Code's Read can decode it.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageColor, ImageOps

FIT_CHOICES = ("none", "crop", "pad")
DEFAULT_PREVIEW_SIZE = 768
PREVIEW_QUALITY = 80
PIL_FORMAT = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}
ALPHA_FORMATS = frozenset({"png", "webp"})


class PostprocessError(ValueError):
    """A usage problem with the post-processing options (exit code 2)."""


def open_image(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def has_alpha(img: Image.Image) -> bool:
    if img.mode in ("RGBA", "LA", "PA"):
        return img.getchannel("A").getextrema()[0] < 255
    if img.mode == "P" and "transparency" in img.info:
        return True
    return False


def parse_color(value: str | None, fmt: str) -> tuple[int, ...]:
    """``--pad-color``: a CSS colour or ``transparent``. Default: transparent for png/webp, else white."""
    if value is None:
        value = "transparent" if fmt in ALPHA_FORMATS else "white"
    if value.lower() == "transparent":
        if fmt not in ALPHA_FORMATS:
            raise PostprocessError("透明の余白は png か webp のときだけ使えます")
        return (0, 0, 0, 0)
    try:
        return ImageColor.getcolor(value, "RGBA")
    except ValueError as exc:
        raise PostprocessError(f"--pad-color の色が読めません: {value!r}") from exc


def fit(
    img: Image.Image, target: tuple[int, int], mode: str, color: tuple[int, ...]
) -> Image.Image:
    """``crop``: scale to cover and centre-crop. ``pad``: scale to fit and fill the rest."""
    if mode == "none" or img.size == target:
        return img
    if mode == "crop":
        return ImageOps.fit(img, target, method=Image.Resampling.LANCZOS)
    if mode == "pad":
        base = img.convert("RGBA") if len(color) == 4 and color[3] < 255 else img
        if base.mode not in ("RGB", "RGBA"):
            base = base.convert("RGBA" if has_alpha(base) else "RGB")
        fill = color if base.mode == "RGBA" else color[:3]
        return ImageOps.pad(base, target, method=Image.Resampling.LANCZOS, color=fill)
    raise PostprocessError(f"--fit は {', '.join(FIT_CHOICES)} のどれか: {mode!r}")


def encode(img: Image.Image, fmt: str, compression: int | None) -> bytes:
    if fmt == "jpeg" and img.mode not in ("RGB", "L"):
        img = _flatten(img) if has_alpha(img) else img.convert("RGB")
    elif fmt in ALPHA_FORMATS and img.mode == "CMYK":
        img = img.convert("RGB")
    buf = io.BytesIO()
    kwargs: dict[str, Any] = {}
    if fmt in ("jpeg", "webp"):
        kwargs["quality"] = compression if compression is not None else 90
    img.save(buf, format=PIL_FORMAT[fmt], **kwargs)
    return buf.getvalue()


def _flatten(img: Image.Image, background: tuple[int, int, int] = (255, 255, 255)) -> Image.Image:
    rgba = img.convert("RGBA")
    canvas = Image.new("RGB", rgba.size, background)
    canvas.paste(rgba, mask=rgba.getchannel("A"))
    return canvas


@dataclass
class Processed:
    data: bytes
    image: Image.Image
    converted: bool  # re-encoded (format change, compression, or fit)
    fitted: bool


def process(
    data: bytes,
    fmt: str,
    compression: int | None,
    *,
    fit_mode: str = "none",
    target: tuple[int, int] | None = None,
    pad_color: str | None = None,
) -> Processed:
    """Apply ``--fit`` and the output format; keep the provider's bytes when nothing changes."""
    img = open_image(data)
    actual = (img.format or "").upper()
    fitted = False
    if fit_mode != "none" and target is not None and img.size != target:
        img = fit(img, target, fit_mode, parse_color(pad_color, fmt))
        fitted = True
    if not fitted and actual == PIL_FORMAT[fmt] and (compression is None or fmt == "png"):
        return Processed(data, img, False, False)
    return Processed(encode(img, fmt, compression), img, True, fitted)


def preview_path(image: Path, transparent: bool) -> Path:
    return image.with_name(f"{image.stem}.preview{'.webp' if transparent else '.jpg'}")


def preview_dims(width: int, height: int, max_edge: int = DEFAULT_PREVIEW_SIZE) -> tuple[int, int]:
    """Approximate size ``make_preview`` produces (for dry runs; Pillow may differ by 1 px)."""
    scale = min(1.0, max_edge / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def make_preview(
    img: Image.Image, max_edge: int = DEFAULT_PREVIEW_SIZE
) -> tuple[bytes, str, int, int]:
    """Downscale (never upscale) to ``max_edge`` on the long side.

    Returns ``(bytes, format, width, height)``; JPEG unless the image has transparency.
    """
    if max_edge < 16:
        raise PostprocessError("--preview-size は 16 以上にしてください")
    transparent = has_alpha(img)
    small = img.copy()  # the current (first) frame only
    small.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    small = small.convert("RGBA") if transparent else _to_rgb(small)
    buf = io.BytesIO()
    fmt = "webp" if transparent else "jpeg"
    small.save(buf, format=PIL_FORMAT[fmt], quality=PREVIEW_QUALITY)
    return buf.getvalue(), fmt, small.width, small.height


def _to_rgb(img: Image.Image) -> Image.Image:
    if img.mode == "RGB":
        return img
    if has_alpha(img):
        return _flatten(img)
    return img.convert("RGB")
