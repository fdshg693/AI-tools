import pytest

from imagegen_core import models, output, plan
from imagegen_core.models import ModelError


def opts(**kw):
    base = dict(prompt="a cat", provider="openai", model="gpt-image-2.5-flare", format="png")
    base.update(kw)
    return plan.Options(**base)


def test_openai_defaults():
    p = plan.build_plan(opts())
    assert p.request.size == (1024, 1024)
    assert p.request.quality == "medium"
    assert p.estimate_usd == pytest.approx(439 * 30 / 1e6)


def test_openai_aspect_resolution():
    p = plan.build_plan(opts(aspect="16:9", resolution="1K"))
    w, h = p.request.size
    assert (w, h) == (1360, 768)
    assert p.notes
    w, h = plan.build_plan(opts(aspect="16:9", resolution="4K")).request.size
    assert (w, h) == (3840, 2160)
    w, h = plan.build_plan(opts(aspect="1:1", resolution="4K")).request.size
    assert w == h and w % 16 == 0 and w * h <= models.OPENAI_MAX_PIXELS


@pytest.mark.parametrize("size", ["1000x1000", "4000x1000", "512x512", "3000x900"])
def test_openai_bad_sizes(size):
    with pytest.raises(ModelError):
        plan.build_plan(opts(size=size))


def test_openai_quality_and_background():
    with pytest.raises(ModelError, match="quality"):
        plan.build_plan(opts(model="gpt-image-2", quality="max"))
    with pytest.raises(ModelError, match="透過"):
        plan.build_plan(opts(format="jpeg", background="transparent"))
    p = plan.build_plan(opts(format="webp", background="transparent", compression=80))
    assert p.request.background == "transparent"


def test_compression_rules():
    with pytest.raises(ModelError, match="jpeg / webp"):
        plan.build_plan(opts(compression=50))
    with pytest.raises(ModelError, match="0〜100"):
        plan.build_plan(opts(format="jpeg", compression=101))


def test_size_and_aspect_exclusive():
    with pytest.raises(ModelError, match="同時"):
        plan.build_plan(opts(size="1024x1024", aspect="1:1"))


def test_provider_model_mismatch():
    with pytest.raises(ModelError, match="gemini"):
        plan.build_plan(opts(model="gemini-3-pro-image"))


def test_params_json_and_string():
    p = plan.build_plan(opts(params=["moderation=low", "partial_images=2", "x.y=true"]))
    assert p.request.params == {"moderation": "low", "partial_images": 2, "x.y": True}
    with pytest.raises(ModelError):
        plan.build_plan(opts(params=["novalue"]))


def gopts(**kw):
    return opts(provider="gemini", model="gemini-nano-banana-2.1", **kw)


def test_gemini_defaults_and_estimate():
    p = plan.build_plan(gopts())
    assert (p.request.aspect, p.request.image_size) == ("1:1", "1K")
    assert p.expected_size == (1024, 1024)
    assert p.estimate_usd == pytest.approx(0.0336)


def test_gemini_size_mapping():
    p = plan.build_plan(gopts(size="1920x1080"))
    assert (p.request.aspect, p.request.image_size) == ("16:9", "2K")
    assert p.expected_size == (2752, 1536)
    assert p.requested_size == (1920, 1080)
    assert any("1920x1080" in n for n in p.notes)
    exact = plan.build_plan(gopts(size="1376x768"))
    assert exact.requested_size is None


def test_gemini_rejections():
    with pytest.raises(ModelError, match="透過"):
        plan.build_plan(gopts(background="transparent"))
    with pytest.raises(ModelError, match="品質"):
        plan.build_plan(gopts(quality="high"))
    with pytest.raises(ModelError, match="aspect"):
        plan.build_plan(gopts(aspect="1:4"))  # only 3.1 flash has 1:4
    with pytest.raises(ModelError, match="resolution"):
        plan.build_plan(gopts(resolution="512"))
    p = plan.build_plan(
        opts(provider="gemini", model="gemini-3.1-flash-image", aspect="1:4", resolution="512")
    )
    assert p.expected_size == (256, 1024)


def test_gemini_notes_for_conversions():
    p = plan.build_plan(gopts(format="webp", n=3))
    assert any("WebP" in n for n in p.notes)
    assert any("並列" in n for n in p.notes)
    assert p.estimate_usd == pytest.approx(0.0336 * 3)


def test_choose_format():
    from pathlib import Path

    assert output.choose_format(None, None) == "png"
    assert output.choose_format(Path("a.jpg"), None) == "jpeg"
    assert output.choose_format(Path("a"), "webp") == "webp"
    assert output.choose_format(Path("a.jpeg"), "jpg") == "jpeg"
    with pytest.raises(output.OutputError, match="食い違"):
        output.choose_format(Path("a.png"), "jpeg")
    with pytest.raises(output.OutputError):
        output.choose_format(Path("a.gif"), None)
