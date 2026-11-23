"""Per-model capabilities and prices, and the dimension rules of each provider.

Everything here is a table that goes stale: when a provider changes models, sizes or
prices, update the table (and the check date) rather than the adapters.

Sources (checked 2026-11-24):
- OpenAI: https://platform.openai.com/docs/guides/image-generation (Customize Image Output,
  Calculating costs), https://platform.openai.com/docs/models/gpt-image-2.6-flare
  Token counts per quality at 1024x1024 are the guide's calculator values, as reported by
  eesel.ai / medium.com (CellCog measurement) for 2.5 and 2.6. ``gpt-image-2`` uses the
  2.5 counts as an approximation.
- Gemini: https://ai.google.dev/gemini-api/docs/image-generation (Aspect ratios and image
  size), https://ai.google.dev/gemini-api/docs/pricing ,
  https://ai.google.dev/static/api/interactions.openapi.json (ImageResponseFormat, Usage).
  Nano Banana 2.1's 4K token count differs between the guide (2520) and the pricing page
  (3780); the pricing page is used.
- Reference images (--ref): OpenAI accepts up to 16 images of < 50MB on /v1/images/edits,
  the mask must be a PNG with alpha and the size of the first image. Gemini accepts up to
  14 reference images (the per-kind split differs by model); inline data should keep the
  whole request under 20MB.
- Input cost of reference images is an approximation: OpenAI bills image input at $8/1M,
  estimated here as the GPT-4o tile count (85 + 170 per 512px tile after fitting into
  2048 and shortening to 768). Measured 2026-11-24 on gpt-image-2.5-flare: a 1360x768
  reference cost 1032 image input tokens (the formula gives 1105; gpt-image-1's
  high-fidelity surcharge does not apply).
  Gemini counts an input image at about 1120 tokens (high media resolution); the input
  prices per model below are not confirmed on the pricing page for every model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

# --- OpenAI -------------------------------------------------------------------------------

OPENAI_IMAGE_OUTPUT_PER_M = 30.0
OPENAI_IMAGE_INPUT_PER_M = 8.0
OPENAI_TEXT_INPUT_PER_M = 5.0

OPENAI_MIN_PIXELS = 655_360
OPENAI_MAX_PIXELS = 8_294_400
OPENAI_MAX_EDGE = 3840
OPENAI_MAX_RATIO = 3.0
OPENAI_DEFAULT_SIZE = (1024, 1024)
# Target pixel count for --resolution on OpenAI (the long side follows the aspect ratio).
OPENAI_RESOLUTION_AREA = {"1K": 1024 * 1024, "2K": 2048 * 2048, "4K": OPENAI_MAX_PIXELS}

_TOKENS_25 = {"low": 196, "medium": 439, "high": 1756, "xhigh": 3122, "max": 7024}
_TOKENS_26 = {"low": 823, "medium": 1449, "high": 1756, "xhigh": 3122, "max": 7024}

# --- Gemini -------------------------------------------------------------------------------

GEMINI_BASE_1K: dict[str, tuple[int, int]] = {
    "1:1": (1024, 1024),
    "2:3": (848, 1264),
    "3:2": (1264, 848),
    "3:4": (896, 1200),
    "4:3": (1200, 896),
    "4:5": (928, 1152),
    "5:4": (1152, 928),
    "9:16": (768, 1376),
    "16:9": (1376, 768),
    "21:9": (1584, 672),
    "1:4": (512, 2048),
    "4:1": (2048, 512),
    "1:8": (384, 3072),
    "8:1": (3072, 384),
}
GEMINI_STANDARD_ASPECTS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")
GEMINI_EXTENDED_ASPECTS = GEMINI_STANDARD_ASPECTS + ("1:4", "4:1", "1:8", "8:1")
GEMINI_SIZE_FACTOR = {"512": 0.5, "1K": 1, "2K": 2, "4K": 4}
GEMINI_SIZE_ORDER = ("512", "1K", "2K", "4K")
GEMINI_REF_TOKENS = 1120

# --- reference images ----------------------------------------------------------------------

OPENAI_MAX_REFS = 16
OPENAI_MAX_REF_BYTES = 50 * 1024 * 1024
GEMINI_MAX_REFS = 14
GEMINI_MAX_INLINE_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class ModelSpec:
    id: str
    provider: str  # "openai" | "gemini"
    description: str
    formats: tuple[str, ...]  # formats the CLI can write ("png", "jpeg", "webp")
    transparent: bool
    max_n: int
    # OpenAI
    qualities: tuple[str, ...] = ()
    tokens_1024: dict[str, int] = field(default_factory=dict)
    # Gemini
    aspects: tuple[str, ...] = ()
    image_sizes: dict[str, int] = field(default_factory=dict)  # image_size -> output tokens
    image_output_per_m: float = OPENAI_IMAGE_OUTPUT_PER_M
    input_per_m: float = OPENAI_IMAGE_INPUT_PER_M  # reference images (approximate for Gemini)
    max_refs: int = OPENAI_MAX_REFS


_OPENAI_FMT = ("png", "jpeg", "webp")
_GEMINI_FMT = ("png", "jpeg", "webp")  # API returns JPEG/PNG; webp (and png) via Pillow

MODELS: dict[str, ModelSpec] = {
    m.id: m
    for m in (
        ModelSpec(
            "gpt-image-2.5-flare",
            "openai",
            "速い日常の生成（既定）。low/medium が安い",
            _OPENAI_FMT,
            True,
            10,
            qualities=("low", "medium", "high", "xhigh", "max"),
            tokens_1024=_TOKENS_25,
        ),
        ModelSpec(
            "gpt-image-2.5-sunburst",
            "openai",
            "精密な生成・編集",
            _OPENAI_FMT,
            True,
            10,
            qualities=("low", "medium", "high", "xhigh", "max"),
            tokens_1024=_TOKENS_25,
        ),
        ModelSpec(
            "gpt-image-2.6-flare",
            "openai",
            "2.6 の速い版。low/medium は 2.5 の 3〜4 倍のトークン",
            _OPENAI_FMT,
            True,
            10,
            qualities=("low", "medium", "high", "xhigh", "max"),
            tokens_1024=_TOKENS_26,
        ),
        ModelSpec(
            "gpt-image-2.6-sunburst",
            "openai",
            "2.6 の精密版",
            _OPENAI_FMT,
            True,
            10,
            qualities=("low", "medium", "high", "xhigh", "max"),
            tokens_1024=_TOKENS_26,
        ),
        ModelSpec(
            "gpt-image-2",
            "openai",
            "前世代。品質は high まで（トークン数は概算）",
            _OPENAI_FMT,
            True,
            10,
            qualities=("low", "medium", "high"),
            tokens_1024={"low": 196, "medium": 1756, "high": 7024},
        ),
        ModelSpec(
            "gemini-nano-banana-2.1",
            "gemini",
            "Nano Banana 2.1（Gemini の既定）。1K で約 $0.034",
            _GEMINI_FMT,
            False,
            8,
            aspects=GEMINI_STANDARD_ASPECTS,
            image_sizes={"1K": 1120, "2K": 1680, "4K": 3780},
            image_output_per_m=30.0,
            input_per_m=0.5,
            max_refs=GEMINI_MAX_REFS,
        ),
        ModelSpec(
            "gemini-3.1-flash-image",
            "gemini",
            "Nano Banana 2。512 と 1:4・4:1・1:8・8:1 も作れる",
            _GEMINI_FMT,
            False,
            8,
            aspects=GEMINI_EXTENDED_ASPECTS,
            image_sizes={"512": 747, "1K": 1120, "2K": 1680, "4K": 2520},
            image_output_per_m=60.0,
            input_per_m=0.5,
            max_refs=GEMINI_MAX_REFS,
        ),
        ModelSpec(
            "gemini-3-pro-image",
            "gemini",
            "Nano Banana Pro。高品質・高価",
            _GEMINI_FMT,
            False,
            8,
            aspects=GEMINI_STANDARD_ASPECTS,
            image_sizes={"1K": 1120, "2K": 1120, "4K": 2000},
            image_output_per_m=120.0,
            input_per_m=2.0,
            max_refs=GEMINI_MAX_REFS,
        ),
    )
}


class ModelError(ValueError):
    """An option the chosen model or provider cannot honour (a usage error)."""


def get_model(model_id: str) -> ModelSpec:
    try:
        return MODELS[model_id]
    except KeyError:
        known = ", ".join(MODELS)
        raise ModelError(
            f"未知のモデル {model_id!r}。使えるモデル: {known}（詳細は `imagegen models`）"
        ) from None


def provider_of(model_id: str) -> str | None:
    spec = MODELS.get(model_id)
    return spec.provider if spec else None


# --- dimensions ---------------------------------------------------------------------------


def parse_size(text: str) -> tuple[int, int]:
    parts = text.lower().replace("×", "x").split("x")
    if len(parts) != 2 or not all(p.strip().isdigit() for p in parts):
        raise ModelError(f"--size は WxH で指定してください（例: 1536x1024）: {text!r}")
    w, h = (int(p) for p in parts)
    if w <= 0 or h <= 0:
        raise ModelError(f"--size の幅と高さは正の整数にしてください: {text!r}")
    return w, h


def parse_aspect(text: str) -> float:
    parts = text.split(":")
    try:
        a, b = (float(p) for p in parts)
    except ValueError:
        raise ModelError(f"--aspect は W:H で指定してください（例: 16:9）: {text!r}") from None
    if len(parts) != 2 or a <= 0 or b <= 0:
        raise ModelError(f"--aspect は W:H で指定してください（例: 16:9）: {text!r}")
    return a / b


def check_openai_size(w: int, h: int) -> None:
    problems = []
    if w % 16 or h % 16:
        problems.append("幅と高さは 16 の倍数")
    if max(w, h) > OPENAI_MAX_EDGE:
        problems.append(f"長辺は {OPENAI_MAX_EDGE} 以下")
    if max(w, h) / min(w, h) > OPENAI_MAX_RATIO:
        problems.append("縦横比は 1:3〜3:1")
    if not OPENAI_MIN_PIXELS <= w * h <= OPENAI_MAX_PIXELS:
        problems.append(f"総画素数は {OPENAI_MIN_PIXELS:,}〜{OPENAI_MAX_PIXELS:,}")
    if problems:
        raise ModelError(f"OpenAI では {w}x{h} を作れません（{'、'.join(problems)}）")


def openai_size_from_aspect(ratio: float, resolution: str) -> tuple[int, int]:
    try:
        area = OPENAI_RESOLUTION_AREA[resolution]
    except KeyError:
        raise ModelError(
            f"OpenAI の --resolution は {', '.join(OPENAI_RESOLUTION_AREA)} のどれか: {resolution!r}"
        ) from None
    w = math.sqrt(area * ratio)
    h = w / ratio
    # Round down to multiples of 16 so the pixel cap is never exceeded.
    w16, h16 = int((w + 1e-6) // 16) * 16, int((h + 1e-6) // 16) * 16
    if max(w16, h16) > OPENAI_MAX_EDGE:
        scale = OPENAI_MAX_EDGE / max(w16, h16)
        w16, h16 = int(w16 * scale // 16) * 16, int(h16 * scale // 16) * 16
    check_openai_size(w16, h16)
    return w16, h16


def gemini_dimensions(aspect: str, image_size: str) -> tuple[int, int]:
    bw, bh = GEMINI_BASE_1K[aspect]
    f = GEMINI_SIZE_FACTOR[image_size]
    return int(bw * f), int(bh * f)


def gemini_nearest(spec: ModelSpec, w: int, h: int) -> tuple[str, str]:
    """Closest aspect ratio, then the smallest image_size that covers ``w x h``."""
    target = math.log(w / h)
    aspect = min(spec.aspects, key=lambda a: abs(math.log(parse_aspect(a)) - target))
    sizes = [s for s in GEMINI_SIZE_ORDER if s in spec.image_sizes]
    for size in sizes:
        gw, gh = gemini_dimensions(aspect, size)
        if gw >= w and gh >= h:
            return aspect, size
    return aspect, sizes[-1]


def normalize_gemini_size(text: str) -> str:
    value = text.strip().upper()
    if value in ("0.5K", "512"):
        return "512"
    if value in GEMINI_SIZE_FACTOR:
        return value
    raise ModelError(f"--resolution は 512, 1K, 2K, 4K のどれか: {text!r}")


# --- cost ---------------------------------------------------------------------------------


def openai_estimate_tokens(spec: ModelSpec, quality: str, w: int, h: int) -> int:
    # `auto` depends on the generated image; estimate as high to stay on the safe side.
    base = spec.tokens_1024.get(quality) or spec.tokens_1024.get("high") or 0
    return math.ceil(base * (w * h) / (1024 * 1024))


def openai_cost(usage: dict) -> float | None:
    if not isinstance(usage, dict) or "output_tokens" not in usage:
        return None
    details = usage.get("input_tokens_details") or {}
    text_in = details.get("text_tokens", usage.get("input_tokens", 0) if not details else 0)
    image_in = details.get("image_tokens", 0)
    out = usage.get("output_tokens", 0)
    return (
        text_in * OPENAI_TEXT_INPUT_PER_M
        + image_in * OPENAI_IMAGE_INPUT_PER_M
        + out * OPENAI_IMAGE_OUTPUT_PER_M
    ) / 1_000_000


def gemini_estimate_cost(spec: ModelSpec, image_size: str) -> float:
    return spec.image_sizes[image_size] * spec.image_output_per_m / 1_000_000


def gemini_image_tokens(usage: dict) -> int | None:
    if not isinstance(usage, dict):
        return None
    for entry in usage.get("output_tokens_by_modality") or []:
        if isinstance(entry, dict) and entry.get("modality") == "image":
            return int(entry.get("tokens") or 0)
    return None


# --- reference images ----------------------------------------------------------------------


def openai_ref_tokens(w: int, h: int) -> int:
    """Approximate input tokens of one reference image on OpenAI (see the module docstring)."""
    scale = min(1.0, 2048 / max(w, h))
    sw, sh = w * scale, h * scale
    scale = min(1.0, 768 / min(sw, sh))
    sw, sh = sw * scale, sh * scale
    tiles = math.ceil(sw / 512) * math.ceil(sh / 512)
    return 85 + 170 * tiles


def ref_cost(spec: ModelSpec, sizes: list[tuple[int, int]]) -> float:
    """Pre-call estimate of the input cost of the reference images (per call)."""
    if spec.provider == "openai":
        tokens = sum(openai_ref_tokens(w, h) for w, h in sizes)
    else:
        tokens = GEMINI_REF_TOKENS * len(sizes)
    return tokens * spec.input_per_m / 1_000_000


def gemini_ref_cost(spec: ModelSpec, n_refs: int) -> float:
    return GEMINI_REF_TOKENS * n_refs * spec.input_per_m / 1_000_000


def gemini_input_image_cost(spec: ModelSpec, usage: dict, n_refs: int) -> float:
    """Input cost of the reference images from ``usage`` (table value when it is missing)."""
    if not n_refs:
        return 0.0
    if isinstance(usage, dict):
        for entry in usage.get("input_tokens_by_modality") or []:
            if isinstance(entry, dict) and entry.get("modality") == "image":
                return int(entry.get("tokens") or 0) * spec.input_per_m / 1_000_000
    return gemini_ref_cost(spec, n_refs)
