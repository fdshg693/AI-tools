"""Read ``--ref`` / ``--mask`` files and fit them to the provider's input limits.

Nothing changes silently: every conversion or downscale is returned as a note (printed to
stderr). Limits live in ``models`` (``OPENAI_MAX_REFS`` etc.).
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from . import models, postprocess
from .models import ModelError
from .providers.base import InputImage

# Long edge a too-large reference is shrunk to (both providers downscale internally anyway).
REF_SHRINK_EDGE = 2048
SENDABLE = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


@dataclass
class LoadedRefs:
    images: list[InputImage] = field(default_factory=list)
    mask: InputImage | None = None
    sizes: list[tuple[int, int]] = field(default_factory=list)  # as sent
    notes: list[str] = field(default_factory=list)


def _open(path: Path, what: str) -> tuple[bytes, Image.Image]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise OSError(f"{what} {path} を読めません: {exc}") from exc
    try:
        img = postprocess.open_image(data)
    except (UnidentifiedImageError, OSError) as exc:
        raise OSError(f"{what} {path} を画像として読めません: {exc}") from exc
    return data, img


def _encode(img: Image.Image, fmt: str) -> bytes:
    return postprocess.encode(img, fmt, None)


def _byte_budget(spec: models.ModelSpec, count: int) -> int:
    if spec.provider == "openai":
        return models.OPENAI_MAX_REF_BYTES - 1
    # inline base64 grows by 4/3; keep 10% headroom for the rest of the request
    return int(models.GEMINI_MAX_INLINE_BYTES * 0.75 * 0.9 / max(count, 1))


def load(ref_paths: list[Path], mask_path: Path | None, spec: models.ModelSpec) -> LoadedRefs:
    """Validate counts and the mask, read the files, shrink what exceeds the input limit."""
    out = LoadedRefs()
    if mask_path is not None:
        if spec.provider != "openai":
            raise ModelError(
                "Gemini はマスク画像を受けません。--mask を外し、編集する場所をプロンプトで"
                "指定してください（例: 「左の人物だけ消して、ほかはそのまま」）"
            )
        if not ref_paths:
            raise ModelError("--mask には編集元の画像 --ref が要ります（マスクは 1 枚目にかかる）")
    if len(ref_paths) > spec.max_refs:
        raise ModelError(
            f"{spec.id} に渡せる参照画像は {spec.max_refs} 枚までです（{len(ref_paths)} 枚）"
        )
    budget = _byte_budget(spec, len(ref_paths))
    first_original: tuple[int, int] | None = None
    for i, path in enumerate(ref_paths):
        data, img = _open(path, "参照画像")
        original = img.size
        if i == 0:
            first_original = original
        pil_format = (img.format or "").upper()
        as_png = mask_path is not None and i == 0  # the masked image must match the PNG mask
        if pil_format not in SENDABLE or (as_png and pil_format != "PNG"):
            fmt = "png" if as_png or postprocess.has_alpha(img) else "jpeg"
            data = _encode(img, fmt)
            out.notes.append(
                f"参照画像 {path.name}: {pil_format or '不明な形式'} を {fmt} に変換して送ります"
            )
            pil_format = postprocess.PIL_FORMAT[fmt].upper()
        if len(data) > budget:
            fmt = "png" if as_png or postprocess.has_alpha(img) else "jpeg"
            small = img.copy()
            edge = REF_SHRINK_EDGE
            while True:
                small.thumbnail((edge, edge), Image.Resampling.LANCZOS)
                data = _encode(small, fmt)
                if len(data) <= budget or edge <= 256:
                    break
                edge //= 2
            if len(data) > budget:
                raise OSError(f"参照画像 {path.name} を入力の上限まで小さくできません")
            img = small
            pil_format = postprocess.PIL_FORMAT[fmt].upper()
            out.notes.append(
                f"参照画像 {path.name}: 入力の上限（{budget // (1024 * 1024)}MB）を超えるため "
                f"{original[0]}x{original[1]} → {img.width}x{img.height} に縮小して送ります"
            )
        out.images.append(InputImage(data, SENDABLE[pil_format], _name(path, pil_format)))
        out.sizes.append(img.size)

    if mask_path is not None:
        assert first_original is not None
        out.mask = _load_mask(mask_path, first_original, out.sizes[0], out.notes)
    return out


def _name(path: Path, pil_format: str) -> str:
    ext = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}[pil_format]
    return path.with_suffix(ext).name


def _load_mask(
    path: Path, original: tuple[int, int], sent: tuple[int, int], notes: list[str]
) -> InputImage:
    data, img = _open(path, "マスク")
    if img.mode not in ("RGBA", "LA", "PA") and not (
        img.mode == "P" and "transparency" in img.info
    ):
        raise ModelError(
            f"マスク {path.name} にアルファチャンネルがありません。編集したい場所を透明にした "
            "PNG（RGBA）を渡してください"
        )
    if img.size != original:
        raise ModelError(
            f"マスク {path.name} の寸法 {img.width}x{img.height} が 1 枚目の参照画像 "
            f"{original[0]}x{original[1]} と違います（同じ寸法にしてください）"
        )
    changed = (img.format or "").upper() != "PNG"
    if sent != original:
        img = img.convert("RGBA").resize(sent, Image.Resampling.LANCZOS)
        notes.append(
            f"マスク {path.name}: 参照画像に合わせて {sent[0]}x{sent[1]} に縮小して送ります"
        )
        changed = True
    if changed:
        buf = io.BytesIO()
        img.convert("RGBA").save(buf, format="PNG")
        data = buf.getvalue()
    if len(data) > models.OPENAI_MAX_REF_BYTES:
        raise OSError(f"マスク {path.name} が 50MB を超えています")
    return InputImage(data, "image/png", path.with_suffix(".png").name)
