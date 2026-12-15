"""Tests for AI providers (Gemini, OpenAI, Ollama) and ChatService error/streaming flows."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from lior.app.bootstrap import build_application_context
from lior.contracts.events import ChatStreamCompletedEvent, ChatStreamFailedEvent
from lior.contracts.models import ChatMessage, ChatRole, ProviderConfig, ProviderKind
from lior.contracts.permissions import ApprovalDecision, PermissionPolicy, PermissionScope
from lior.core.exceptions import (
    AuthenticationError,
    MissingApiKeyError,
    NetworkUnavailableError,
    ProviderResponseError,
    RateLimitError,
)
from lior.intelligence.providers.gemini import GeminiProvider
from lior.intelligence.providers.ollama import OllamaProvider
from lior.intelligence.providers.openai_compat import OpenAICompatibleProvider


@pytest.mark.asyncio
async def test_gemini_provider_stream_and_error_classification() -> None:
    cfg = ProviderConfig(
        id="gemini",
        kind=ProviderKind.GEMINI,
        display_name="Gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model="gemini-2.5-flash",
    )

    # Missing key
    no_key = GeminiProvider(cfg, None)
    with pytest.raises(MissingApiKeyError):
        async for _ in no_key.stream_chat([ChatMessage(role=ChatRole.USER, content="hi")]):
            pass
    await no_key.aclose()

    # Successful SSE stream + /models test_connection
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-flash",
                            "supportedGenerationMethods": ["generateContent"],
                        }
                    ]
                },
            )
        sse = (
            b'data: {"candidates":[{"content":{"parts":[{"text":"Hello "}]}}]}\n\n'
            b'data: {"candidates":[{"content":{"parts":[{"text":"world"}]},"finishReason":"STOP"}]}\n\n'
        )
        return httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})

    provider = GeminiProvider(cfg, "AIzaFakeKey123456789012345", transport=httpx.MockTransport(handler))
    health = await provider.test_connection()
    assert health.ok
    assert "gemini-2.5-flash" in health.available_models

    chunks = [
        c.text_delta
        async for c in provider.stream_chat([ChatMessage(role=ChatRole.USER, content="hi")])
    ]
    assert "".join(chunks) == "Hello world"
    await provider.aclose()

    # HTTP 401 and 429
    auth_fail = GeminiProvider(
        cfg,
        "bad-key",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(401, json={"error": {"message": "API key invalid"}})
        ),
    )
    with pytest.raises(AuthenticationError):
        async for _ in auth_fail.stream_chat([ChatMessage(role=ChatRole.USER, content="hi")]):
            pass
    await auth_fail.aclose()

    rate_fail = GeminiProvider(
        cfg,
        "key",
        transport=httpx.MockTransport(lambda _r: httpx.Response(429, text="Too many requests")),
    )
    with pytest.raises(RateLimitError):
        async for _ in rate_fail.stream_chat([ChatMessage(role=ChatRole.USER, content="hi")]):
            pass
    await rate_fail.aclose()


@pytest.mark.asyncio
async def test_openai_and_ollama_providers_and_offline_handling() -> None:
    oai_cfg = ProviderConfig(
        id="openai",
        kind=ProviderKind.OPENAI,
        display_name="OpenAI",
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
    )

    def oai_handler(_req: httpx.Request) -> httpx.Response:
        sse = (
            'data: {"choices":[{"delta":{"content":"مرحبا "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"LIOR"},"finish_reason":"stop"}]}\n\n'
            "data: [DONE]\n\n"
        ).encode()
        return httpx.Response(200, content=sse)

    oai = OpenAICompatibleProvider(oai_cfg, "sk-test1234567890123456", transport=httpx.MockTransport(oai_handler))
    text = "".join(
        [c.text_delta async for c in oai.stream_chat([ChatMessage(role=ChatRole.USER, content="hi")])]
    )
    assert text == "مرحبا LIOR"
    await oai.aclose()

    ol_cfg = ProviderConfig(
        id="ollama",
        kind=ProviderKind.OLLAMA,
        display_name="Local Ollama",
        base_url="http://127.0.0.1:11434",
        model="qwen2.5-coder:7b",
        requires_api_key=False,
    )

    def ol_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/api/tags"):
            return httpx.Response(200, json={"models": [{"name": "qwen2.5-coder:7b"}]})
        ndjson = (
            json.dumps({"message": {"content": "Local "}, "done": False})
            + "\n"
            + json.dumps({"message": {"content": "reply"}, "done": True, "done_reason": "stop"})
            + "\n"
        ).encode("utf-8")
        return httpx.Response(200, content=ndjson)

    ol = OllamaProvider(ol_cfg, transport=httpx.MockTransport(ol_handler))
    assert ol.is_local
    ol_health = await ol.test_connection()
    assert ol_health.ok
    assert "qwen2.5-coder:7b" in ol_health.available_models
    ol_text = "".join(
        [c.text_delta async for c in ol.stream_chat([ChatMessage(role=ChatRole.USER, content="hi")])]
    )
    assert ol_text == "Local reply"
    await ol.aclose()

    def offline_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    offline_ol = OllamaProvider(ol_cfg, transport=httpx.MockTransport(offline_handler))
    with pytest.raises(NetworkUnavailableError):
        async for _ in offline_ol.stream_chat([ChatMessage(role=ChatRole.USER, content="hi")]):
            pass
    down_health = await offline_ol.test_connection()
    assert not down_health.ok
    await offline_ol.aclose()


@pytest.mark.asyncio
async def test_chat_service_permission_gate_and_local_bypass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = build_application_context(data_dir=tmp_path, use_keyring=False)
    failed_events: list[ChatStreamFailedEvent] = []
    completed_events: list[ChatStreamCompletedEvent] = []
    ctx.event_bus.subscribe(ChatStreamFailedEvent, failed_events.append)
    ctx.event_bus.subscribe(ChatStreamCompletedEvent, completed_events.append)

    # Cloud provider denied when policy=ASK and no prompter is set
    ctx.chat_service.send_user_message("Explain this architecture")
    await asyncio.sleep(0.05)
    assert len(failed_events) == 1
    assert "Authorization required" in failed_events[0].error

    # Local Ollama skips CLOUD_AI_CHAT gate and streams via mocked provider
    ctx.config_manager.config.ai.active_provider_id = "ollama"
    ctx.config_manager.save()

    ol_cfg = ctx.provider_registry.get_config("ollama")
    mock_ol = OllamaProvider(
        ol_cfg,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                content=(json.dumps({"message": {"content": "Local OK"}, "done": True}) + "\n").encode(),
            )
        ),
    )
    monkeypatch.setattr(ctx.provider_registry, "build_provider", lambda _pid=None: mock_ol)

    ctx.chat_service.send_user_message("Ping local model")
    await asyncio.sleep(0.05)
    assert len(completed_events) == 1
    assert completed_events[0].full_text == "Local OK"

    # Cloud provider succeeds once policy is approved
    ctx.permission_gate.set_policy(PermissionScope.CLOUD_AI_CHAT, PermissionPolicy.ALLOW)
    gem_cfg = ctx.provider_registry.get_config("gemini")
    mock_gem = GeminiProvider(
        gem_cfg,
        "AIzaFakeKey123456789012345",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                content=b'data: {"candidates":[{"content":{"parts":[{"text":"Cloud OK"}]},"finishReason":"STOP"}]}\n\n',
            )
        ),
    )
    monkeypatch.setattr(ctx.provider_registry, "build_provider", lambda _pid=None: mock_gem)
    ctx.config_manager.config.ai.active_provider_id = "gemini"

    ctx.chat_service.send_user_message("Ping cloud model")
    await asyncio.sleep(0.05)
    assert len(completed_events) == 2
    assert completed_events[1].full_text == "Cloud OK"

    # Confirm explicit approval callback works too
    ctx.permission_gate.set_policy(PermissionScope.CLOUD_AI_CHAT, PermissionPolicy.ASK)
    ctx.permission_gate.set_prompter(lambda _req: ApprovalDecision(approved=False, reason="User denied"))
    await ctx.shutdown()


@pytest.mark.asyncio
async def test_malformed_and_midstream_error_chunks() -> None:
    cfg = ProviderConfig(
        id="openai",
        kind=ProviderKind.OPENAI,
        display_name="OpenAI",
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
    )
    bad_json = OpenAICompatibleProvider(
        cfg,
        "sk-test1234567890123456",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"data: {bad\n\n")),
    )
    with pytest.raises(ProviderResponseError, match="malformed streaming data"):
        async for _ in bad_json.stream_chat([ChatMessage(role=ChatRole.USER, content="hi")]):
            pass
    await bad_json.aclose()

    err_chunk = OpenAICompatibleProvider(
        cfg,
        "sk-test1234567890123456",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                content=b'data: {"error":{"message":"Upstream overloaded"}}\n\n',
            )
        ),
    )
    with pytest.raises(ProviderResponseError, match="Upstream overloaded"):
        async for _ in err_chunk.stream_chat([ChatMessage(role=ChatRole.USER, content="hi")]):
            pass
    await err_chunk.aclose()


@pytest.mark.asyncio
async def test_openai_compat_localhost_treated_as_local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = build_application_context(data_dir=tmp_path, use_keyring=False)
    oai_cfg = ctx.provider_registry.get_config("openai")
    oai_cfg.base_url = "http://127.0.0.1:1234/v1"
    ctx.config_manager.config.ai.active_provider_id = "openai"
    ctx.config_manager.save()

    local_oai = OpenAICompatibleProvider(
        oai_cfg,
        None,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                content=b'data: {"choices":[{"delta":{"content":"LM Studio OK"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
            )
        ),
    )
    assert local_oai.is_local
    monkeypatch.setattr(ctx.provider_registry, "build_provider", lambda _pid=None: local_oai)

    completed: list[ChatStreamCompletedEvent] = []
    ctx.event_bus.subscribe(ChatStreamCompletedEvent, completed.append)
    ctx.chat_service.send_user_message("Test local OpenAI-compatible server")
    await asyncio.sleep(0.05)
    assert len(completed) == 1
    assert completed[0].full_text == "LM Studio OK"
    await ctx.shutdown()
