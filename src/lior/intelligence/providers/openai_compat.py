"""OpenAI and OpenAI-compatible REST/SSE provider adapter."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx

from lior.contracts.models import (
    ChatMessage,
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


class OpenAICompatibleProvider:
    """Streams chat completions from OpenAI or any OpenAI-compatible endpoint."""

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

    def _headers(self) -> dict[str, str]:
        if self._config.requires_api_key and not self.is_local and not self._api_key:
            raise MissingApiKeyError(
                f"No API key configured for {self._config.display_name}. "
                "Add your API key in Settings -> AI."
            )
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_prompt: str = "",
    ) -> AsyncIterator[StreamChunk]:
        headers = self._headers()
        base = self._config.base_url.rstrip("/")
        url = f"{base}/chat/completions"

        msg_payload: list[dict[str, str]] = []
        if system_prompt.strip():
            msg_payload.append({"role": "system", "content": system_prompt.strip()})
        for msg in messages:
            msg_payload.append({"role": msg.role.value, "content": msg.content})

        payload: dict[str, Any] = {
            "model": self._config.model,
            "messages": msg_payload,
            "temperature": self._config.temperature,
            "max_tokens": self._config.max_tokens,
            "stream": True,
        }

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
                    if data_str == "[DONE]":
                        yield StreamChunk(text_delta="", done=True, finish_reason="stop")
                        break
                    data = parse_stream_json(data_str, self._config.display_name)
                    choices = data.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    delta_obj = choice.get("delta") or {}
                    text = delta_obj.get("content") or ""
                    finish_reason = choice.get("finish_reason")
                    if text or finish_reason:
                        yield StreamChunk(
                            text_delta=text,
                            done=finish_reason is not None,
                            finish_reason=finish_reason,
                        )
        except httpx.HTTPError as exc:
            raise map_httpx_exception(exc, self._config.display_name, self._config.base_url) from exc

    async def test_connection(self) -> ProviderHealth:
        try:
            headers = self._headers()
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
            resp = await self._client.get(url, headers=headers)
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
            models = [str(m.get("id", "")) for m in (data.get("data") or []) if m.get("id")]
            return ProviderHealth(
                ok=True,
                message=f"Connected to {self._config.display_name} ({len(models)} models listed).",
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
