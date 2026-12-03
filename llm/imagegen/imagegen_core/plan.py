"""Turn CLI options into a validated ``ImageRequest`` plus a pre-call cost estimate.

Options a provider cannot honour are rejected here, before any API call. Conversions the
CLI performs on the user's behalf are returned as ``notes`` (printed to stderr) so nothing
changes silently.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from . import models
from .models import ModelError
from .providers.base import ImageRequest

QUALITY_CHOICES = ("low", "medium", "high", "xhigh", "max", "auto")
BACKGROUND_CHOICES = ("transparent", "opaque", "auto")


@dataclass
class Options:
    prompt: str
    provider: str
    model: str
    format: str
    n: int = 1
    quality: str | None = None  # None: use the settings default (OpenAI) / nothing (Gemini)
    default_quality: str = "medium"
    compression: int | None = None
    background: str | None = None
    size: str | None = None
    aspect: str | None = None
    resolution: str | None = None
    params: list[str] = field(default_factory=list)
    # Sizes of the reference images as they will be sent (for the input-cost estimate).
    # The images themselves are attached to ``Plan.request`` by the caller.
    ref_sizes: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class Plan:
    request: ImageRequest
    provider: str
    estimate_usd: float
    expected_size: tuple[int, int]  # what the provider will return
    requested_size: tuple[int, int] | None  # --size, when it differs from expected_size
    notes: list[str]


def parse_params(items: list[str]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for item in items:
        key, sep, raw = item.partition("=")
        if not sep or not key.strip():
            raise ModelError(f"--param は key=value で指定してください: {item!r}")
        try:
            value: Any = json.loads(raw)
        except ValueError:
            value = raw
        params[key.strip()] = value
    return params


def build_plan(opts: Options) -> Plan:
    spec = models.get_model(opts.model)
    if spec.provider != opts.provider:
        raise ModelError(
            f"モデル {opts.model} は {spec.provider} のモデルです（--provider {opts.provider} と合いません）"
        )
    if opts.format not in spec.formats:
        raise ModelError(
            f"{opts.model} は形式 {opts.format} を書けません（{', '.join(spec.formats)}）"
        )
    if not 1 <= opts.n <= spec.max_n:
        raise ModelError(f"-n は 1〜{spec.max_n} にしてください（{opts.model}）")
    if opts.compression is not None:
        if not 0 <= opts.compression <= 100:
            raise ModelError("--compression は 0〜100 にしてください")
        if opts.format == "png":
            raise ModelError("--compression は jpeg / webp のときだけ使えます")
    if opts.size and (opts.aspect or opts.resolution):
        raise ModelError("--size と --aspect / --resolution は同時に使えません")

    params = parse_params(opts.params)
    notes: list[str] = []
    if opts.provider == "openai":
        return _plan_openai(opts, spec, params, notes)
    return _plan_gemini(opts, spec, params, notes)


def _plan_openai(opts: Options, spec: models.ModelSpec, params: dict, notes: list[str]) -> Plan:
    quality = opts.quality or opts.default_quality
    if quality != "auto" and quality not in spec.qualities:
        raise ModelError(
            f"{spec.id} の --quality は {', '.join(spec.qualities)}, auto のどれか: {quality!r}"
        )
    if opts.background == "transparent" and opts.format == "jpeg":
        raise ModelError("透過背景は png か webp で出力してください（jpeg は透過できない）")
    if opts.size:
        size = models.parse_size(opts.size)
        models.check_openai_size(*size)
    elif opts.aspect or opts.resolution:
        ratio = models.parse_aspect(opts.aspect or "1:1")
        size = models.openai_size_from_aspect(ratio, (opts.resolution or "1K").upper())
        notes.append(
            f"--aspect {opts.aspect or '1:1'} --resolution {(opts.resolution or '1K').upper()} を "
            f"OpenAI の寸法 {size[0]}x{size[1]} に変換しました"
        )
    else:
        size = models.OPENAI_DEFAULT_SIZE
    tokens = models.openai_estimate_tokens(spec, quality, *size)
    estimate = tokens * opts.n * models.OPENAI_IMAGE_OUTPUT_PER_M / 1_000_000
    estimate += models.ref_cost(spec, opts.ref_sizes)  # one call carries all n images
    request = ImageRequest(
        prompt=opts.prompt,
        model=spec.id,
        n=opts.n,
        format=opts.format,
        quality=quality,
        compression=opts.compression,
        background=opts.background,
        size=size,
        params=params,
    )
    return Plan(request, "openai", estimate, size, None, notes)


def _plan_gemini(opts: Options, spec: models.ModelSpec, params: dict, notes: list[str]) -> Plan:
    if opts.background == "transparent":
        raise ModelError(
            "Gemini は透過背景を作れません。透過が要るなら --provider openai（png / webp）を使ってください"
        )
    if opts.quality and opts.quality != "auto":
        raise ModelError(
            "Gemini には品質の段階がありません（--quality は auto だけ）。"
            "細かさは --resolution で、考える量は --param thinking_level=high で調整します"
        )
    requested: tuple[int, int] | None = None
    if opts.size:
        requested = models.parse_size(opts.size)
        aspect, image_size = models.gemini_nearest(spec, *requested)
        expected = models.gemini_dimensions(aspect, image_size)
        if expected != requested:
            notes.append(
                f"Gemini は {requested[0]}x{requested[1]} を直接作れないため、"
                f"アスペクト比 {aspect}・{image_size}（{expected[0]}x{expected[1]}）で生成します"
            )
        else:
            requested = None
    else:
        aspect = opts.aspect or "1:1"
        image_size = models.normalize_gemini_size(opts.resolution or "1K")
        expected = None  # set below
    if aspect not in spec.aspects:
        raise ModelError(f"{spec.id} の --aspect は {', '.join(spec.aspects)} のどれか: {aspect!r}")
    if image_size not in spec.image_sizes:
        raise ModelError(
            f"{spec.id} の --resolution は {', '.join(spec.image_sizes)} のどれか: {image_size!r}"
        )
    expected = models.gemini_dimensions(aspect, image_size)
    if opts.format == "webp":
        notes.append("Gemini は WebP を返せないため、受け取った画像を WebP に変換して書き出します")
    if opts.compression is not None and opts.format == "jpeg":
        notes.append(
            "Gemini の JPEG は圧縮率を指定できないため、受け取った画像を指定の圧縮率で再エンコードします"
        )
    if opts.n > 1:
        notes.append(f"Gemini は 1 回 1 枚のため、{opts.n} 回並列に呼びます")
    # one call per image, each carrying every reference image
    estimate = (
        models.gemini_estimate_cost(spec, image_size) + models.ref_cost(spec, opts.ref_sizes)
    ) * opts.n
    request = ImageRequest(
        prompt=opts.prompt,
        model=spec.id,
        n=opts.n,
        format=opts.format,
        compression=opts.compression,
        aspect=aspect,
        image_size=image_size,
        params=params,
    )
    return Plan(request, "gemini", estimate, expected, requested, notes)
