import pytest

from imagegen_core import tokens


@pytest.mark.parametrize(
    ("size", "tier", "read_size", "expected"),
    [
        # Values from the official vision docs table.
        ((1000, 1000), "high", (1000, 1000), 1296),
        ((1920, 1080), "high", (1920, 1080), 2691),
        ((1920, 1080), "standard", (1456, 819), 1560),
        ((3840, 2160), "high", (2576, 1449), 4784),
        ((1075, 1520), "standard", (924, 1307), None),
        # Preview sizes used as defaults (16:9).
        ((512, 288), "high", (512, 288), 209),
        ((768, 432), "high", (768, 432), 448),
        ((1024, 576), "high", (1024, 576), 777),
    ],
)
def test_official_examples(size, tier, read_size, expected):
    est = tokens.estimate(*size, tier)
    assert est.read_size == read_size
    assert est.resized == (read_size != size)
    if expected is not None:
        assert est.tokens == expected


def test_resized_always_within_limits():
    for w, h in [(8000, 100), (100, 8000), (4096, 4096), (2752, 1536), (1536, 2752), (3000, 2999)]:
        for tier in tokens.TIERS.values():
            rw, rh = tokens.resized_size(w, h, tier)
            assert tokens.patch_tokens(rw, rh) <= tier.max_tokens
            assert max(rw, rh) <= tier.max_edge
            assert rw <= w and rh <= h


def test_unknown_tier():
    with pytest.raises(ValueError):
        tokens.estimate(10, 10, "ultra")


def test_read_warnings():
    small = tokens.estimate(768, 432)
    assert tokens.read_warnings(768, 432, small, pil_format="JPEG", mode="RGB") == []
    big = tokens.estimate(3840, 2160)
    warnings = tokens.read_warnings(3840, 2160, big, pil_format="PNG", mode="CMYK", frames=2)
    joined = "\n".join(warnings)
    assert "2576x1449" in joined and "3000px" in joined
    assert "CMYK" in joined and "アニメーション" in joined
    assert "Claude が読めない" in "\n".join(
        tokens.read_warnings(10, 10, tokens.estimate(10, 10), pil_format="TIFF")
    )
