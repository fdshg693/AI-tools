import io
import json

import httpx
import pytest
from PIL import Image

from imagegen_core import models, refs
from imagegen_core.models import ModelError
from imagegen_core.providers.base import ImageRequest, InputImage
from imagegen_core.providers.gemini import GeminiProvider
from imagegen_core.providers.openai import OpenAIProvider

OPENAI = models.get_model("gpt-image-2.5-flare")
GEMINI = models.get_model("gemini-nano-banana-2.1")


def write(path, fmt="PNG", size=(64, 36), mode="RGB", color=(10, 20, 30)):
    Image.new(mode, size, color).save(path, format=fmt)
    return path


def test_load_keeps_sendable_and_converts_others(tmp_path):
    a = write(tmp_path / "a.png")
    b = write(tmp_path / "b.bmp", fmt="BMP")
    loaded = refs.load([a, b], None, OPENAI)
    assert [i.mime_type for i in loaded.images] == ["image/png", "image/jpeg"]
    assert loaded.images[0].data == a.read_bytes()
    assert loaded.images[1].name == "b.jpg"
    assert loaded.sizes == [(64, 36), (64, 36)]
    assert any("BMP" in n for n in loaded.notes)


def test_limits_and_mask_rules(tmp_path):
    a = write(tmp_path / "a.png")
    with pytest.raises(ModelError, match="14"):
        refs.load([a] * 15, None, GEMINI)
    with pytest.raises(ModelError, match="Gemini"):
        refs.load([a], a, GEMINI)
    with pytest.raises(ModelError, match="--ref"):
        refs.load([], a, OPENAI)
    with pytest.raises(ModelError, match="アルファ"):
        refs.load([a], a, OPENAI)
    small_mask = write(tmp_path / "m.png", mode="RGBA", size=(10, 10), color=(0, 0, 0, 0))
    with pytest.raises(ModelError, match="寸法"):
        refs.load([a], small_mask, OPENAI)
    with pytest.raises(OSError, match="ありません|読めません"):
        refs.load([tmp_path / "missing.png"], None, OPENAI)


def test_mask_forces_png_first_ref(tmp_path):
    a = write(tmp_path / "a.jpg", fmt="JPEG")
    mask = write(tmp_path / "m.png", mode="RGBA", color=(0, 0, 0, 0))
    loaded = refs.load([a], mask, OPENAI)
    assert loaded.images[0].mime_type == "image/png"
    assert loaded.mask is not None and loaded.mask.mime_type == "image/png"


def test_shrinks_over_budget(tmp_path, monkeypatch):
    big = tmp_path / "big.png"
    Image.effect_noise((600, 400), 80).convert("RGB").save(big)
    monkeypatch.setattr(refs, "_byte_budget", lambda spec, count: 60_000)
    monkeypatch.setattr(refs, "REF_SHRINK_EDGE", 300)
    loaded = refs.load([big], None, OPENAI)
    assert len(loaded.images[0].data) <= 60_000
    assert max(loaded.sizes[0]) <= 300
    assert "縮小" in loaded.notes[0]


def test_ref_cost_estimates():
    assert models.openai_ref_tokens(1024, 1024) == 85 + 170 * 4
    assert models.openai_ref_tokens(1360, 768) == 85 + 170 * 6  # measured: 1032
    assert models.ref_cost(OPENAI, [(1024, 1024)]) == pytest.approx((85 + 680) * 8 / 1e6)
    assert models.ref_cost(GEMINI, [(1, 1), (1, 1)]) == pytest.approx(2 * 1120 * 0.5 / 1e6)


def png(size=(32, 32)):
    buf = io.BytesIO()
    Image.new("RGB", size).save(buf, format="PNG")
    return buf.getvalue()


def test_openai_edit_is_multipart(b64):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200,
            json={"data": [{"b64_json": b64(png())}], "usage": {"output_tokens": 100}},
        )

    req = ImageRequest(
        prompt="make it night",
        model="gpt-image-2.5-flare",
        n=1,
        format="png",
        quality="low",
        size=(1024, 1024),
        params={"moderation": "low", "extra": {"a": 1}},
        refs=[InputImage(png(), "image/png", "a.png"), InputImage(png(), "image/png", "b.png")],
        mask=InputImage(png(), "image/png", "m.png"),
    )
    p = OpenAIProvider(
        api_key="k", user_agent="t", timeout=5, transport=httpx.MockTransport(handler)
    )
    result = p.generate(req)
    r = seen[0]
    assert r.url.path == "/v1/images/edits"
    assert r.headers["content-type"].startswith("multipart/form-data")
    body = r.content
    assert body.count(b'name="image[]"') == 2 and b'name="mask"' in body
    assert b'name="prompt"' in body and b"make it night" in body
    assert b'{"a": 1}' in body
    assert result.request_body["endpoint"] == "images/edits"
    assert [i["name"] for i in result.request_body["image"]] == ["a.png", "b.png"]
    assert "prompt" not in result.request_body


def test_gemini_refs_become_input_blocks(b64):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "steps": [
                    {"type": "model_output", "content": [{"type": "image", "data": b64(png())}]}
                ],
                "usage": {
                    "output_tokens_by_modality": [{"modality": "image", "tokens": 1120}],
                    "input_tokens_by_modality": [{"modality": "image", "tokens": 1000}],
                },
            },
        )

    req = ImageRequest(
        prompt="same style",
        model="gemini-nano-banana-2.1",
        n=1,
        format="png",
        aspect="16:9",
        image_size="1K",
        refs=[InputImage(b"abc", "image/jpeg", "a.jpg")],
    )
    p = GeminiProvider(
        api_key="k", user_agent="t", timeout=5, transport=httpx.MockTransport(handler)
    )
    result = p.generate(req)
    assert seen[0]["input"] == [
        {"type": "text", "text": "same style"},
        {"type": "image", "data": b64(b"abc"), "mime_type": "image/jpeg"},
    ]
    assert result.cost_usd == pytest.approx((1120 * 30 + 1000 * 0.5) / 1e6)
    assert result.request_body["input_images"][0]["name"] == "a.jpg"
    assert "input" not in result.request_body
