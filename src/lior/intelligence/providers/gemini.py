"""Google Gemini REST/SSE provider adapter."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx

from lior.contracts.models import (
    ChatMessage,
    ChatRole,
    ProviderConfig,
    ProviderHealth,
    StreamChunk,
)
from lior.core.exceptions import MissingApiKeyError
from lior.intelligence.providers.base import (
    classify_http_status,
    is_local_url,
    map_httpx_exception,
    parse_stream_json,
)


class GeminiProvider:
    """Streams responses from Google Gemini API over httpx SSE."""

    def __init__(
        self,
        config: ProviderConfig,
        api_key: str | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._api_key = (api_key or "").strip()
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(config.timeout_seconds, connect=10.0),
            transport=transport,
        )

    @property
    def config(self) -> ProviderConfig:
        return self._config

    @property
    def is_local(self) -> bool:
        return is_local_url(self._config.base_url)

    def _require_key(self) -> str:
        if not self._api_key:
            raise MissingApiKeyError(
                f"No API key configured for {self._config.display_name}. "
                "Add your Gemini API key in Settings -> AI."
            )
        return self._api_key

    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_prompt: str = "",
    ) -> AsyncIterator[StreamChunk]:
        api_key = self._require_key()
        base = self._config.base_url.rstrip("/")
        model = self._config.model.removeprefix("models/")
        url = f"{base}/models/{model}:streamGenerateContent?alt=sse"

        contents: list[dict[str, Any]] = []
        for msg in messages:
            if msg.role == ChatRole.SYSTEM:
                continue
            role = "model" if msg.role == ChatRole.ASSISTANT else "user"
            contents.append({"role": role, "parts": [{"text": msg.content}]})

        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": self._config.temperature,
                "maxOutputTokens": self._config.max_tokens,
            },
        }
        if system_prompt.strip():
            payload["systemInstruction"] = {"parts": [{"text": system_prompt.strip()}]}

        headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}

        try:
            async with self._client.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="replace")
                    raise classify_http_status(resp.status_code, body, self._config.display_name)

                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    data = parse_stream_json(data_str, self._config.display_name)
                    candidates = data.get("candidates") or []
                    text_parts: list[str] = []
                    finish_reason: str | None = None
                    if candidates:
                        first = candidates[0]
                        finish_reason = first.get("finishReason")
                        content = first.get("content") or {}
                        for part in content.get("parts") or []:
                            if "text" in part:
                                text_parts.append(part["text"])

                    usage = data.get("usageMetadata") or {}
                    delta = "".join(text_parts)
                    if delta or finish_reason:
                        yield StreamChunk(
                            text_delta=delta,
                            done=finish_reason is not None,
                            finish_reason=finish_reason,
                            input_tokens=usage.get("promptTokenCount"),
                            output_tokens=usage.get("candidatesTokenCount"),
                        )
        except httpx.HTTPError as exc:
            raise map_httpx_exception(exc, self._config.display_name, self._config.base_url) from exc

    async def test_connection(self) -> ProviderHealth:
        try:
            api_key = self._require_key()
        except MissingApiKeyError as exc:
            return ProviderHealth(
                ok=False,
                message=str(exc),
                is_local=self.is_local,
                checked_via="validation_only",
            )

        base = self._config.base_url.rstrip("/")
        url = f"{base}/models"
        t0 = time.perf_counter()
        try:
            resp = await self._client.get(url, headers={"x-goog-api-key": api_key})
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if resp.status_code >= 400:
                err = classify_http_status(resp.status_code, resp.text, self._config.display_name)
                return ProviderHealth(
                    ok=False,
                    message=str(err),
                    latency_ms=latency_ms,
                    status_code=resp.status_code,
                    is_local=self.is_local,
                )
            data = resp.json()
            models = [
                str(m.get("name", "")).removeprefix("models/")
                for m in (data.get("models") or [])
                if "generateContent" in (m.get("supportedGenerationMethods") or [])
            ]
            return ProviderHealth(
                ok=True,
                message=f"Connected to {self._config.display_name} ({len(models)} generative models found).",
                latency_ms=latency_ms,
                available_models=models[:50],
                status_code=resp.status_code,
                is_local=self.is_local,
            )
        except httpx.HTTPError as exc:
            err = map_httpx_exception(exc, self._config.display_name, self._config.base_url)
            return ProviderHealth(ok=False, message=str(err), is_local=self.is_local)

    async def aclose(self) -> None:
        await self._client.aclose()
