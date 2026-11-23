"""Provider adapters: turn an ``ImageRequest`` into one provider's API call."""

from __future__ import annotations

from collections.abc import Callable

import httpx

from .base import GenerationResult, ImageRequest, ProviderError
from .gemini import GeminiProvider
from .openai import OpenAIProvider

__all__ = ["GenerationResult", "ImageRequest", "ProviderError", "make_provider"]


def make_provider(
    provider: str,
    *,
    api_key: str,
    user_agent: str,
    timeout: float,
    on_retry: Callable[[str], None] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> OpenAIProvider | GeminiProvider:
    cls = OpenAIProvider if provider == "openai" else GeminiProvider
    return cls(
        api_key=api_key,
        user_agent=user_agent,
        timeout=timeout,
        on_retry=on_retry,
        transport=transport,
    )
