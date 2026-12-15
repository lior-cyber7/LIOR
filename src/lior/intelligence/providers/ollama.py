"""Local Ollama REST/NDJSON provider adapter (CPU or optional GPU)."""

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
from lior.intelligence.providers.base import (
    classify_http_status,
    is_local_url,
    map_httpx_exception,
    parse_stream_json,
)


class OllamaProvider:
    """Connects to a local or LAN Ollama runtime via /api/chat and /api/tags."""

    def __init__(
        self,
        config: ProviderConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(config.timeout_seconds, connect=5.0),
            transport=transport,
        )

    @property
    def config(self) -> ProviderConfig:
        return self._config

    @property
    def is_local(self) -> bool:
        return is_local_url(self._config.base_url)

    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_prompt: str = "",
    ) -> AsyncIterator[StreamChunk]:
        base = self._config.base_url.rstrip("/")
        url = f"{base}/api/chat"

        msg_payload: list[dict[str, str]] = []
        if system_prompt.strip():
            msg_payload.append({"role": "system", "content": system_prompt.strip()})
        for msg in messages:
            msg_payload.append({"role": msg.role.value, "content": msg.content})

        payload: dict[str, Any] = {
            "model": self._config.model,
            "messages": msg_payload,
            "stream": True,
            "options": {
                "temperature": self._config.temperature,
                "num_predict": self._config.max_tokens,
            },
        }

        try:
            async with self._client.stream("POST", url, json=payload) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="replace")
                    raise classify_http_status(resp.status_code, body, self._config.display_name)

                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    data = parse_stream_json(line, self._config.display_name)
                    msg_obj = data.get("message") or {}
                    text = msg_obj.get("content") or ""
                    done = bool(data.get("done", False))
                    if text or done:
                        yield StreamChunk(
                            text_delta=text,
                            done=done,
                            finish_reason=data.get("done_reason"),
                            input_tokens=data.get("prompt_eval_count"),
                            output_tokens=data.get("eval_count"),
                        )
        except httpx.HTTPError as exc:
            raise map_httpx_exception(exc, self._config.display_name, self._config.base_url) from exc

    async def test_connection(self) -> ProviderHealth:
        base = self._config.base_url.rstrip("/")
        url = f"{base}/api/tags"
        t0 = time.perf_counter()
        try:
            resp = await self._client.get(url)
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
            models = [str(m.get("name", "")) for m in (data.get("models") or []) if m.get("name")]
            return ProviderHealth(
                ok=True,
                message=(
                    f"Connected to Ollama ({len(models)} local model(s) installed)."
                    if models
                    else "Connected to Ollama, but no models are installed yet (run `ollama pull <model>`)."
                ),
                latency_ms=latency_ms,
                available_models=models,
                status_code=resp.status_code,
                is_local=self.is_local,
            )
        except httpx.HTTPError as exc:
            err = map_httpx_exception(exc, self._config.display_name, self._config.base_url)
            return ProviderHealth(ok=False, message=str(err), is_local=self.is_local)

    async def aclose(self) -> None:
        await self._client.aclose()
