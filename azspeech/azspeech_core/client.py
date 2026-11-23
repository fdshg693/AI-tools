"""REST calls to Azure AI Speech (TTS synthesis and the voice list), with retries.

Authentication puts the resource key straight into ``Ocp-Apim-Subscription-Key``;
no STS token exchange is needed. The key is never included in error messages.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import Any

import httpx

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER = 30.0


class SpeechApiError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


def tts_base_url(region: str) -> str:
    return f"https://{region}.tts.speech.microsoft.com/cognitiveservices"


def _hint(status: int) -> str:
    if status in (401, 403):
        return (
            "キーかリージョンが Speech リソースと合っているか確認してください（azspeech config）。"
        )
    if status == 404:
        return "リージョン名が正しいか確認してください（例: southeastasia）。"
    if status == 400:
        return (
            "SSML・声の名前・出力形式のどれかに誤りがあります。"
            "声の名前は `azspeech voices` で確認してください（存在しない声は応答本文が空のことがある）。"
        )
    if status == 429:
        return "レート制限か、その声のバックエンドの容量不足です。時間を置いて再実行してください。"
    return ""


class SpeechClient:
    def __init__(
        self,
        *,
        key: str,
        region: str,
        user_agent: str,
        transport: httpx.BaseTransport | None = None,
        max_retries: int = 3,
        timeout: float = 120.0,
        sleep: Callable[[float], None] = time.sleep,
        on_retry: Callable[[str], None] | None = None,
    ) -> None:
        self._http = httpx.Client(
            base_url=tts_base_url(region),
            headers={"Ocp-Apim-Subscription-Key": key, "User-Agent": user_agent},
            timeout=httpx.Timeout(timeout, connect=15.0),
            transport=transport,
        )
        self._max_retries = max_retries
        self._sleep = sleep
        self._on_retry = on_retry

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> SpeechClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _delay(self, attempt: int, response: httpx.Response | None) -> float:
        if response is not None:
            header = response.headers.get("Retry-After", "").strip()
            try:
                return min(max(float(header), 0.0), MAX_RETRY_AFTER)
            except ValueError:
                pass
        return min(2.0**attempt, MAX_RETRY_AFTER) + random.uniform(0, 0.5)

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        attempt = 0
        while True:
            response: httpx.Response | None = None
            try:
                response = self._http.request(method, path, **kwargs)
            except httpx.TransportError as exc:
                if attempt >= self._max_retries:
                    raise SpeechApiError(f"Speech サービスに接続できません: {exc}") from exc
                reason = f"接続エラー（{type(exc).__name__}）"
            else:
                if response.is_success:
                    return response
                if response.status_code not in RETRY_STATUSES or attempt >= self._max_retries:
                    body = response.text.strip()
                    message = f"Speech サービスが HTTP {response.status_code} を返しました。"
                    if body:
                        message += f"\n応答本文: {body}"
                    hint = _hint(response.status_code)
                    if hint:
                        message += f"\n{hint}"
                    raise SpeechApiError(message, status=response.status_code, body=body)
                reason = f"HTTP {response.status_code}"
            delay = self._delay(attempt, response)
            attempt += 1
            if self._on_retry:
                self._on_retry(
                    f"{reason}。{delay:.1f} 秒後に再試行します（{attempt}/{self._max_retries}）"
                )
            self._sleep(delay)

    def list_voices(self) -> list[dict[str, Any]]:
        response = self._request("GET", "/voices/list")
        data = response.json()
        if not isinstance(data, list):
            raise SpeechApiError("声の一覧の応答が配列ではありません")
        return data

    def synthesize(self, ssml: str, output_format: str) -> bytes:
        response = self._request(
            "POST",
            "/v1",
            content=ssml.encode("utf-8"),
            headers={
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": output_format,
            },
        )
        if not response.content:
            raise SpeechApiError(
                "合成結果の音声が空でした（SSML に読み上げる本文があるか確認してください）"
            )
        return response.content
