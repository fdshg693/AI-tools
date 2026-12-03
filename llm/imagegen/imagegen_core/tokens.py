"""Estimate how many tokens an image costs when Claude reads it (no API call).

Source (checked 2026-11-24):
  https://platform.claude.com/docs/en/build-with-claude/vision
  https://platform.claude.com/docs/en/build-with-claude/vision-coordinates

- tokens = ceil(w/28) * ceil(h/28) (one visual token per 28x28 patch)
- Images over a tier's limits are scaled down, keeping the aspect ratio, to the largest
  size where both the 28-padded long edge and the token count fit. ``resized_size`` ports
  the reference implementation (binary search on the long edge, ``round()`` for the short
  edge). Tokens are counted on the resized size.
- Claude Code's Read also downscales to the model's limit before sending (the exact
  threshold is undocumented; we assume the API rule).

When the rules change, edit ``TIERS`` / the constants below (and the README section
"トークン推定").
"""

from __future__ import annotations

import math
from dataclasses import dataclass

PATCH = 28


@dataclass(frozen=True)
class Tier:
    name: str
    max_edge: int
    max_tokens: int
    models: str


TIERS: dict[str, Tier] = {
    "high": Tier("high", 2576, 4784, "Claude 4.7 以降"),
    "standard": Tier("standard", 1568, 1568, "それ以前（Haiku 4.5・Sonnet 4.6・Opus 4.6 など）"),
}
DEFAULT_TIER = "high"

# Request-level limits (same source).
MANY_IMAGES_SAFE_EDGE = 3000  # with >20 images in one request, larger images may be rejected
MANY_IMAGES_COUNT = 20
MAX_DIMENSION = 8000
MAX_API_BYTES = 10 * 1024 * 1024
READ_MAX_BYTES = 128 * 1024 * 1024  # Claude Code's Read refuses image files above this
CLAUDE_FORMATS = frozenset({"JPEG", "PNG", "GIF", "WEBP"})


def get_tier(name: str) -> Tier:
    try:
        return TIERS[name]
    except KeyError:
        raise ValueError(f"token tier は {', '.join(TIERS)} のどれか: {name!r}") from None


def patch_tokens(width: int, height: int) -> int:
    return math.ceil(width / PATCH) * math.ceil(height / PATCH)


def _fits(width: int, height: int, tier: Tier) -> bool:
    return (
        math.ceil(width / PATCH) * PATCH <= tier.max_edge
        and math.ceil(height / PATCH) * PATCH <= tier.max_edge
        and patch_tokens(width, height) <= tier.max_tokens
    )


def resized_size(width: int, height: int, tier: Tier) -> tuple[int, int]:
    """The size Claude scales an image to before reading it (unchanged if it fits)."""
    if width <= 0 or height <= 0:
        raise ValueError(f"寸法が不正です: {width}x{height}")
    if _fits(width, height, tier):
        return width, height
    landscape = width >= height
    long_edge, short_edge = (width, height) if landscape else (height, width)

    def dims(long_px: int) -> tuple[int, int]:
        short_px = max(1, round(long_px * short_edge / long_edge))
        return (long_px, short_px) if landscape else (short_px, long_px)

    lo, hi = 1, long_edge  # dims(lo) fits; find the largest fitting long edge
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _fits(*dims(mid), tier):
            lo = mid
        else:
            hi = mid - 1
    return dims(lo)


@dataclass(frozen=True)
class Estimate:
    tier: str
    tokens: int
    read_size: tuple[int, int]  # after Claude's downscaling
    resized: bool


def estimate(width: int, height: int, tier_name: str = DEFAULT_TIER) -> Estimate:
    tier = get_tier(tier_name)
    rw, rh = resized_size(width, height, tier)
    return Estimate(tier.name, patch_tokens(rw, rh), (rw, rh), (rw, rh) != (width, height))


def read_warnings(
    width: int,
    height: int,
    est: Estimate,
    *,
    pil_format: str | None = None,
    mode: str | None = None,
    frames: int = 1,
    size_bytes: int | None = None,
) -> list[str]:
    """Things to know before an agent Reads this image (empty when nothing stands out)."""
    out: list[str] = []
    if est.resized:
        rw, rh = est.read_size
        out.append(
            f"読むと {rw}x{rh} に自動縮小され {est.tokens} トークン（{est.tier} の段階）を使う。"
            "細部は縮小後の解像度でしか見えないので、目視は縮小版で行う"
        )
    if max(width, height) > MANY_IMAGES_SAFE_EDGE:
        out.append(
            f"長辺が {MANY_IMAGES_SAFE_EDGE}px を超える。会話内の画像が {MANY_IMAGES_COUNT} 枚を"
            "超えると API に拒否されうる"
        )
    if max(width, height) > MAX_DIMENSION:
        out.append(f"長辺が API の上限 {MAX_DIMENSION}px を超える")
    if pil_format is not None and pil_format.upper() not in CLAUDE_FORMATS:
        out.append(f"形式 {pil_format} は Claude が読めない（JPEG・PNG・GIF・WebP に変換する）")
    if mode == "CMYK":
        out.append("CMYK の画像は Claude Code の Read が decode できずに失敗することがある")
    if frames > 1:
        if (pil_format or "").upper() == "GIF":
            out.append("アニメーション GIF は先頭のフレームしか読まれない")
        else:
            out.append(
                "アニメーション画像は Claude Code の Read が decode できずに失敗することがある"
            )
    if size_bytes is not None and size_bytes > READ_MAX_BYTES:
        out.append("128MB を超えるので Claude Code の Read は読めない")
    elif size_bytes is not None and size_bytes > MAX_API_BYTES:
        out.append("10MB を超える（Read は再圧縮して送るが、API に直接送ると拒否される）")
    return out
