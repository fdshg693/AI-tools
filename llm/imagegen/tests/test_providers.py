import json

import httpx
import pytest

from imagegen_core.providers.base import ImageRequest, ProviderError
from imagegen_core.providers.gemini import GeminiProvider
from imagegen_core.providers.openai import OpenAIProvider


def make(cls, handler):
    return cls(
        api_key="secret-key",
        user_agent="t",
        timeout=5,
        transport=httpx.MockTransport(handler),
        sleep=lambda s: None,
    )


def test_openai_body_and_cost(make_image, b64):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "data": [{"b64_json": b64(make_image())}, {"b64_json": b64(make_image())}],
                "output_format": "png",
                "usage": {
                    "input_tokens": 10,
                    "input_tokens_details": {"text_tokens": 10, "image_tokens": 0},
                    "output_tokens": 1000,
                },
            },
        )

    req = ImageRequest(
        prompt="a cat",
        model="gpt-image-2.5-flare",
        n=2,
        format="png",
        quality="low",
        background="transparent",
        size=(1536, 1024),
        params={"moderation": "low"},
    )
    p = make(OpenAIProvider, handler)
    result = p.generate(req)
    body = json.loads(seen[0].content)
    assert seen[0].url.path == "/v1/images/generations"
    assert seen[0].headers["authorization"] == "Bearer secret-key"
    assert body == {
        "model": "gpt-image-2.5-flare",
        "prompt": "a cat",
        "n": 2,
        "size": "1536x1024",
        "output_format": "png",
        "quality": "low",
        "background": "transparent",
        "moderation": "low",
    }
    assert len(result.images) == 2
    assert result.cost_basis == "usage"
    assert result.cost_usd == pytest.approx((10 * 5 + 1000 * 30) / 1e6)
    assert "prompt" not in result.request_body


def test_openai_retry_then_error_hides_key():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(403, json={"error": {"message": "verify org"}})

    req = ImageRequest(
        prompt="x", model="gpt-image-2.5-flare", n=1, format="png", size=(1024, 1024)
    )
    with pytest.raises(ProviderError) as err:
        make(OpenAIProvider, handler).generate(req)
    assert len(calls) == 2
    assert err.value.status == 403
    assert "Organization Verification" in str(err.value)
    assert "secret-key" not in str(err.value)


def test_openai_no_images():
    req = ImageRequest(
        prompt="x", model="gpt-image-2.5-flare", n=1, format="png", size=(1024, 1024)
    )
    with pytest.raises(ProviderError, match="画像"):
        make(OpenAIProvider, lambda r: httpx.Response(200, json={"data": []})).generate(req)


def gemini_response(b64data, tokens=1120):
    return {
        "id": "i1",
        "status": "completed",
        "steps": [
            {"type": "thought", "content": []},
            {
                "type": "model_output",
                "content": [
                    {"type": "text", "text": "Here you go"},
                    {"type": "image", "data": b64data, "mime_type": "image/png"},
                ],
            },
        ],
        "usage": {
            "total_output_tokens": tokens + 50,
            "output_tokens_by_modality": [
                {"modality": "text", "tokens": 50},
                {"modality": "image", "tokens": tokens},
            ],
        },
    }


def test_gemini_body_parallel_and_cost(make_image, b64):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=gemini_response(b64(make_image())))

    req = ImageRequest(
        prompt="a fox",
        model="gemini-nano-banana-2.1",
        n=3,
        format="jpeg",
        aspect="16:9",
        image_size="2K",
        params={"thinking_level": "high"},
    )
    result = make(GeminiProvider, handler).generate(req)
    assert len(seen) == 3
    assert seen[0].url.path == "/v1beta/interactions"
    assert seen[0].headers["x-goog-api-key"] == "secret-key"
    body = json.loads(seen[0].content)
    assert body == {
        "model": "gemini-nano-banana-2.1",
        "input": "a fox",
        "response_format": {
            "type": "image",
            "mime_type": "image/jpeg",
            "aspect_ratio": "16:9",
            "image_size": "2K",
        },
        "generation_config": {"thinking_level": "high"},
    }
    assert len(result.images) == 3
    assert result.images[0].text == "Here you go"
    assert result.cost_usd == pytest.approx(3 * 1120 * 30 / 1e6)
    assert result.cost_basis == "usage"


def test_gemini_png_omits_mime_and_table_cost(make_image, b64):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        data = gemini_response(b64(make_image()))
        del data["usage"]
        return httpx.Response(200, json=data)

    req = ImageRequest(
        prompt="x", model="gemini-nano-banana-2.1", n=1, format="png", aspect="1:1", image_size="1K"
    )
    result = make(GeminiProvider, handler).generate(req)
    assert "mime_type" not in seen[0]["response_format"]
    assert result.cost_basis == "table"
    assert result.cost_usd == pytest.approx(0.0336)


def test_gemini_no_image():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "steps": [{"type": "model_output", "content": [{"type": "text", "text": "No."}]}],
            },
        )

    req = ImageRequest(prompt="x", model="gemini-nano-banana-2.1", n=1, format="png")
    with pytest.raises(ProviderError, match="No."):
        make(GeminiProvider, handler).generate(req)
