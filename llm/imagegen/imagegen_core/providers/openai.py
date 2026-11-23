"""OpenAI Image API adapter.

Without reference images: ``POST /v1/images/generations`` (JSON). With ``--ref``:
``POST /v1/images/edits`` (multipart; each reference as ``image[]``, the mask as ``mask``,
applied to the first reference). Both return base64 images and ``usage``.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Any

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

BASE_URL = "https://api.openai.com/v1"


def _hint(status: int) -> str:
    if status == 401:
        return "OPENAI_API_KEY が正しいか確認してください（imagegen config）。"
    if status == 403:
        return (
            "GPT Image モデルには API Organization Verification が要る場合があります"
            "（https://platform.openai.com/settings/organization/general）。"
        )
    if status == 400:
        return (
            "パラメーターの組み合わせか、プロンプトがモデレーションで拒否された可能性があります。"
        )
    if status == 429:
        return "レート制限か残高不足です。時間を置くか、請求設定を確認してください。"
    return ""


class OpenAIProvider:
    name = "openai"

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
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": user_agent},
            service="OpenAI Image API",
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
        assert req.size is not None
        body: dict = {
            "model": req.model,
            "prompt": req.prompt,
            "n": req.n,
            "size": f"{req.size[0]}x{req.size[1]}",
            "output_format": req.format,
        }
        if req.quality:
            body["quality"] = req.quality
        if req.background:
            body["background"] = req.background
        if req.compression is not None:
            body["output_compression"] = req.compression
        for key, value in req.params.items():
            set_param(body, key, value)
        return body

    @staticmethod
    def multipart_fields(body: dict[str, Any]) -> dict[str, str]:
        """Form fields for ``/images/edits``: scalars as text, nested values as JSON."""
        fields: dict[str, str] = {}
        for key, value in body.items():
            if isinstance(value, str):
                fields[key] = value
            elif isinstance(value, bool):
                fields[key] = "true" if value else "false"
            elif isinstance(value, int | float):
                fields[key] = str(value)
            else:
                fields[key] = json.dumps(value, ensure_ascii=False)
        return fields

    def generate(self, req: ImageRequest) -> GenerationResult:
        body = self.build_body(req)
        if req.refs:
            files = [("image[]", (r.name, r.data, r.mime_type)) for r in req.refs]
            if req.mask is not None:
                files.append(("mask", (req.mask.name, req.mask.data, req.mask.mime_type)))
            data = self._client.post_multipart("/images/edits", self.multipart_fields(body), files)
        else:
            data = self._client.post_json("/images/generations", body)
        images = []
        for item in data.get("data") or []:
            b64 = item.get("b64_json") if isinstance(item, dict) else None
            if not b64:
                continue
            images.append(
                GeneratedImage(
                    data=base64.b64decode(b64),
                    mime_type=f"image/{data.get('output_format') or req.format}",
                    revised_prompt=item.get("revised_prompt"),
                )
            )
        if not images:
            raise ProviderError("OpenAI の応答に画像（data[].b64_json）がありませんでした")
        usage = data.get("usage") or {}
        cost = models.openai_cost(usage)
        basis = "usage"
        if cost is None:
            spec = models.get_model(req.model)
            tokens = models.openai_estimate_tokens(spec, req.quality or "auto", *req.size)
            cost = tokens * len(images) * models.OPENAI_IMAGE_OUTPUT_PER_M / 1_000_000
            basis = "table"
        return GenerationResult(
            images=images,
            cost_usd=cost,
            cost_basis=basis,
            usage=[usage] if usage else [],
            request_body=_request_record(body, req),
        )


def _request_record(body: dict[str, Any], req: ImageRequest) -> dict[str, Any]:
    """What was sent, for the sidecar: no prompt, images only by name and size."""
    record = {k: v for k, v in body.items() if k != "prompt"}
    if req.refs:
        record["endpoint"] = "images/edits"
        record["image"] = [{"name": r.name, "bytes": len(r.data)} for r in req.refs]
        if req.mask is not None:
            record["mask"] = {"name": req.mask.name, "bytes": len(req.mask.data)}
    return record
