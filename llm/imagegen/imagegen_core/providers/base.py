"""Provider-neutral request/result types and the HTTP client with retries.

API keys are sent only as headers and never appear in error messages.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER = 30.0
DEFAULT_TIMEOUT = 180.0


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass
class InputImage:
    """A reference image (or mask) already read and, if needed, shrunk by ``refs``."""

    data: bytes
    mime_type: str
    name: str  # file name sent to the API (multipart) / shown in notes


@dataclass
class ImageRequest:
    """What the user asked for, already validated against the model."""

    prompt: str
    model: str
    n: int
    format: str  # png | jpeg | webp — the file the CLI will write
    quality: str | None = None  # OpenAI only
    compression: int | None = None
    background: str | None = None  # transparent | opaque | auto
    # OpenAI: exact size. Gemini: aspect + image_size.
    size: tuple[int, int] | None = None
    aspect: str | None = None
    image_size: str | None = None
    params: dict[str, Any] = field(default_factory=dict)  # --param passthrough
    refs: list[InputImage] = field(default_factory=list)  # --ref (edit / style reference)
    mask: InputImage | None = None  # --mask (OpenAI only; applies to refs[0])


@dataclass
class GeneratedImage:
    data: bytes
    mime_type: str  # what the provider returned
    revised_prompt: str | None = None
    text: str | None = None  # accompanying model text (Gemini)


@dataclass
class GenerationResult:
    images: list[GeneratedImage]
    cost_usd: float | None
    cost_basis: str  # "usage" | "table"
    usage: list[dict[str, Any]]
    request_body: dict[str, Any]


def set_param(body: dict[str, Any], dotted: str, value: Any) -> None:
    """``a.b=1`` sets ``body["a"]["b"] = 1`` (creating dicts on the way)."""
    *parents, last = dotted.split(".")
    target = body
    for key in parents:
        nxt = target.get(key)
        if not isinstance(nxt, dict):
            nxt = {}
            target[key] = nxt
        target = nxt
    target[last] = value


class HttpClient:
    def __init__(
        self,
        *,
        base_url: str,
        headers: dict[str, str],
        service: str,
        hint: Callable[[int], str] = lambda status: "",
        transport: httpx.BaseTransport | None = None,
        max_retries: int = 3,
        timeout: float = DEFAULT_TIMEOUT,
        sleep: Callable[[float], None] = time.sleep,
        on_retry: Callable[[str], None] | None = None,
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout, connect=15.0),
            transport=transport,
        )
        self._service = service
        self._hint = hint
        self._max_retries = max_retries
        self._sleep = sleep
        self._on_retry = on_retry

    def close(self) -> None:
        self._http.close()

    def _delay(self, attempt: int, response: httpx.Response | None) -> float:
        if response is not None:
            header = response.headers.get("Retry-After", "").strip()
            try:
                return min(max(float(header), 0.0), MAX_RETRY_AFTER)
            except ValueError:
                pass
        return min(2.0**attempt, MAX_RETRY_AFTER) + random.uniform(0, 0.5)

    def post_json(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._post(path, json=body)

    def post_multipart(
        self,
        path: str,
        data: dict[str, str],
        files: list[tuple[str, tuple[str, bytes, str]]],
    ) -> dict[str, Any]:
        return self._post(path, data=data, files=files)

    def _post(self, path: str, **kwargs: Any) -> dict[str, Any]:
        attempt = 0
        while True:
            response: httpx.Response | None = None
            try:
                response = self._http.post(path, **kwargs)
            except httpx.TimeoutException as exc:
                # Generation may have been billed; do not retry a timeout silently.
                raise ProviderError(
                    f"{self._service} の応答がタイムアウトしました（{type(exc).__name__}）。"
                    "--timeout を延ばすか、品質・寸法を下げてください。"
                ) from exc
            except httpx.TransportError as exc:
                if attempt >= self._max_retries:
                    raise ProviderError(f"{self._service} に接続できません: {exc}") from exc
                reason = f"接続エラー（{type(exc).__name__}）"
            else:
                if response.is_success:
                    try:
                        data = response.json()
                    except ValueError as exc:
                        raise ProviderError(
                            f"{self._service} の応答が JSON ではありません"
                        ) from exc
                    if not isinstance(data, dict):
                        raise ProviderError(f"{self._service} の応答がオブジェクトではありません")
                    return data
                if response.status_code not in RETRY_STATUSES or attempt >= self._max_retries:
                    text = response.text.strip()
                    message = f"{self._service} が HTTP {response.status_code} を返しました。"
                    if text:
                        message += f"\n応答本文: {text[:2000]}"
                    hint = self._hint(response.status_code)
                    if hint:
                        message += f"\n{hint}"
                    raise ProviderError(message, status=response.status_code, body=text)
                reason = f"HTTP {response.status_code}"
            delay = self._delay(attempt, response)
            attempt += 1
            if self._on_retry:
                self._on_retry(
                    f"{reason}。{delay:.1f} 秒後に再試行します（{attempt}/{self._max_retries}）"
                )
            self._sleep(delay)
