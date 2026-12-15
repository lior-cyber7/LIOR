"""Provider protocol definitions keeping AI backends replaceable."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Protocol, runtime_checkable

from lior.contracts.models import ChatMessage, ProviderConfig, ProviderHealth, StreamChunk


@runtime_checkable
class LLMProvider(Protocol):
    """Protocol implemented by every text/chat AI provider adapter."""

    @property
    def config(self) -> ProviderConfig: ...

    @property
    def is_local(self) -> bool: ...

    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_prompt: str = "",
    ) -> AsyncIterator[StreamChunk]: ...

    async def test_connection(self) -> ProviderHealth: ...

    async def aclose(self) -> None: ...
