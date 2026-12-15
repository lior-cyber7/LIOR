"""Shared data transfer objects for AI chat and provider configuration."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field


class ChatRole(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class ProviderKind(StrEnum):
    GEMINI = "gemini"
    OPENAI = "openai"
    OLLAMA = "ollama"


class ChatMessage(BaseModel):
    """Represents one message in an AI conversation."""

    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    role: ChatRole
    content: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    provider_id: str | None = None
    model: str | None = None
    is_local: bool | None = None
    error: str | None = None


class ProviderConfig(BaseModel):
    """Non-secret configuration for a single AI model provider."""

    id: str
    kind: ProviderKind
    display_name: str
    base_url: str
    model: str
    temperature: float = Field(default=0.4, ge=0.0, le=2.0)
    max_tokens: int = Field(default=2048, ge=64, le=65536)
    timeout_seconds: float = Field(default=60.0, ge=5.0, le=600.0)
    requires_api_key: bool = True


class StreamChunk(BaseModel):
    """Normalized incremental chunk returned by any LLMProvider."""

    text_delta: str = ""
    done: bool = False
    finish_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class ProviderHealth(BaseModel):
    """Result of probing a provider connection or listing models."""

    ok: bool
    message: str
    latency_ms: float | None = None
    available_models: list[str] = Field(default_factory=list)
    status_code: int | None = None
    is_local: bool = False
    checked_via: Literal["live_probe", "validation_only"] = "live_probe"
