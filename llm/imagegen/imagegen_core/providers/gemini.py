"""Gemini Interactions API adapter (``POST /v1beta/interactions``).

One call returns one image, so ``n`` images are ``n`` calls run in parallel. The
``response_format`` image entry only accepts ``image/jpeg`` as ``mime_type``; for PNG/WebP
the mime type is omitted and the CLI converts whatever comes back.

Reference images (``--ref``) make ``input`` a list: the prompt as a text block, then one
inline ``image`` block (base64 + ``mime_type``) per reference. Gemini has no mask; edits are
described in the prompt.
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import httpx

from .. import models
from .base import (
    GeneratedImage,
    GenerationResult,
    HttpClient,
    ImageRequest,
    ProviderError,
    set_param,
)

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
# Short alias for the one Gemini-specific knob most people want.
PARAM_ALIASES = {"thinking_level": "generation_config.thinking_level"}


def _hint(status: int) -> str:
    if status in (401, 403):
        return (
            "GEMINI_API_KEY が正しいか、画像生成に課金が有効なプロジェクトのキーか確認してください"
            "（imagegen config）。"
        )
    if status == 404:
        return "モデル ID が正しいか確認してください（imagegen models）。"
    if status == 400:
        return "パラメーターの組み合わせか、プロンプトが安全フィルタで拒否された可能性があります。"
    if status == 429:
        return "レート制限か無料枠の上限です。時間を置くか、課金設定を確認してください。"
    return ""


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        user_agent: str,
        timeout: float,
        on_retry: Callable[[str], None] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        kwargs = {"sleep": sleep} if sleep else {}
        self._client = HttpClient(
            base_url=BASE_URL,
            headers={"x-goog-api-key": api_key, "User-Agent": user_agent},
            service="Gemini Interactions API",
            hint=_hint,
            transport=transport,
            timeout=timeout,
            on_retry=on_retry,
            **kwargs,
        )

    def close(self) -> None:
        self._client.close()

    @staticmethod
    def build_body(req: ImageRequest) -> dict:
        fmt: dict = {"type": "image"}
        if req.format == "jpeg":
            fmt["mime_type"] = "image/jpeg"
        if req.aspect:
            fmt["aspect_ratio"] = req.aspect
        if req.image_size:
            fmt["image_size"] = req.image_size
        prompt_input: str | list[dict] = req.prompt
        if req.refs:
            prompt_input = [{"type": "text", "text": req.prompt}] + [
                {
                    "type": "image",
                    "data": base64.b64encode(r.data).decode("ascii"),
                    "mime_type": r.mime_type,
                }
                for r in req.refs
            ]
        body: dict = {"model": req.model, "input": prompt_input, "response_format": fmt}
        for key, value in req.params.items():
            set_param(body, PARAM_ALIASES.get(key, key), value)
        return body

    @staticmethod
    def _extract(data: dict) -> GeneratedImage:
        texts: list[str] = []
        image: GeneratedImage | None = None
        for step in data.get("steps") or []:
            if not isinstance(step, dict) or step.get("type") != "model_output":
                continue
            for block in step.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text"):
                    texts.append(block["text"])
                elif block.get("type") == "image" and block.get("data"):
                    # Keep the last image: thinking may emit interim images first.
                    image = GeneratedImage(
                        data=base64.b64decode(block["data"]),
                        mime_type=block.get("mime_type") or "image/png",
                    )
        if image is None:
            status = data.get("status")
            detail = "\n".join(texts)[:1000]
            raise ProviderError(
                f"Gemini の応答に画像がありませんでした（status: {status}）。"
                + (f"\nモデルのテキスト: {detail}" if detail else "")
            )
        image.text = "\n".join(texts) or None
        return image

    def _one(self, body: dict) -> tuple[GeneratedImage, dict]:
        data = self._client.post_json("/interactions", body)
        return self._extract(data), data.get("usage") or {}

    def generate(self, req: ImageRequest) -> GenerationResult:
        body = self.build_body(req)
        if req.n == 1:
            results = [self._one(body)]
        else:
            with ThreadPoolExecutor(max_workers=min(req.n, 4)) as pool:
                results = list(pool.map(lambda _: self._one(body), range(req.n)))
        spec = models.get_model(req.model)
        cost = 0.0
        basis = "usage"
        for _, usage in results:
            tokens = models.gemini_image_tokens(usage)
            if tokens is None:
                basis = "table"
                cost += models.gemini_estimate_cost(spec, req.image_size or "1K")
                cost += models.gemini_ref_cost(spec, len(req.refs))
            else:
                cost += tokens * spec.image_output_per_m / 1_000_000
                cost += models.gemini_input_image_cost(spec, usage, len(req.refs))
        return GenerationResult(
            images=[image for image, _ in results],
            cost_usd=cost,
            cost_basis=basis,
            usage=[usage for _, usage in results if usage],
            request_body=_request_record(body, req),
        )


def _request_record(body: dict, req: ImageRequest) -> dict:
    """What was sent, for the sidecar: no prompt, reference images only by name and size."""
    record = {k: v for k, v in body.items() if k != "input"}
    if req.refs:
        record["input_images"] = [
            {"name": r.name, "mime_type": r.mime_type, "bytes": len(r.data)} for r in req.refs
        ]
    return record
