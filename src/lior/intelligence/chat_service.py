"""Conversation service coordinating PermissionGate, TaskManager, and streaming providers."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from lior.app.configuration import ConfigManager
from lior.contracts.events import (
    ChatStreamCompletedEvent,
    ChatStreamDeltaEvent,
    ChatStreamFailedEvent,
    ChatStreamStartedEvent,
)
from lior.contracts.models import ChatMessage, ChatRole, ProviderHealth
from lior.contracts.permissions import ApprovalRequest, PermissionScope
from lior.contracts.project import ProjectContextPacket
from lior.core.event_bus import EventBus
from lior.core.exceptions import PermissionDeniedError, ProviderError
from lior.core.task_manager import TaskContext, TaskManager
from lior.intelligence.registry import ProviderRegistry
from lior.security.audit import AuditLog
from lior.security.permissions import PermissionGate

if TYPE_CHECKING:
    from lior.project_engine.service import ProjectIntelligenceService

logger = logging.getLogger("lior.intelligence.chat")


class ChatService:
    """Manages Phase 1 AI conversation state, permission checks, and streaming responses."""

    def __init__(
        self,
        config_manager: ConfigManager,
        provider_registry: ProviderRegistry,
        permission_gate: PermissionGate,
        audit_log: AuditLog,
        event_bus: EventBus,
        task_manager: TaskManager,
        *,
        project_service: ProjectIntelligenceService | None = None,
    ) -> None:
        self._config_manager = config_manager
        self._registry = provider_registry
        self._permissions = permission_gate
        self._audit = audit_log
        self._bus = event_bus
        self._tasks = task_manager
        self._project_service = project_service
        self._history: list[ChatMessage] = []
        self._active_task_id: str | None = None

    @property
    def history(self) -> list[ChatMessage]:
        return list(self._history)

    @property
    def is_streaming(self) -> bool:
        return self._active_task_id is not None

    def clear_history(self) -> None:
        if self._active_task_id is not None:
            self._tasks.cancel(self._active_task_id)
            self._active_task_id = None
        self._history.clear()
        self._audit.record("chat", "clear_history", "ok", "Cleared in-session conversation history.")

    def cancel_active(self) -> bool:
        if self._active_task_id is None:
            return False
        return self._tasks.cancel(self._active_task_id)

    async def test_provider(self, provider_id: str | None = None) -> ProviderHealth:
        provider = self._registry.build_provider(provider_id)
        try:
            health = await provider.test_connection()
            self._audit.record(
                "ai_provider",
                "test_connection",
                "ok" if health.ok else "failed",
                health.message,
                target=f"{provider.config.id} ({provider.config.base_url})",
            )
            return health
        finally:
            await provider.aclose()

    def send_user_message(
        self,
        text: str,
        *,
        include_project_context: bool | None = None,
    ) -> tuple[ChatMessage, ChatMessage]:
        """Append user prompt, schedule streaming assistant response, and return both placeholders."""
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty.")

        use_project = (
            self._config_manager.config.projects.include_project_context_in_chat
            if include_project_context is None
            else include_project_context
        )

        provider_cfg = self._registry.get_config()
        user_msg = ChatMessage(role=ChatRole.USER, content=cleaned)
        assistant_msg = ChatMessage(
            role=ChatRole.ASSISTANT,
            content="",
            provider_id=provider_cfg.id,
            model=provider_cfg.model,
        )
        self._history.append(user_msg)
        self._history.append(assistant_msg)

        prompt_snapshot = list(self._history[:-1])

        async def _run(ctx: TaskContext) -> None:
            await self._execute_stream(
                ctx,
                prompt_snapshot,
                assistant_msg,
                user_query=cleaned,
                use_project_context=use_project,
            )

        task_id, _ = self._tasks.submit(
            f"AI Chat ({provider_cfg.display_name})",
            _run,
            cancellable=True,
        )
        self._active_task_id = task_id
        return user_msg, assistant_msg

    async def _execute_stream(
        self,
        ctx: TaskContext,
        prompt_messages: list[ChatMessage],
        assistant_msg: ChatMessage,
        *,
        user_query: str = "",
        use_project_context: bool = False,
    ) -> None:
        provider = self._registry.build_provider()
        assistant_msg.is_local = provider.is_local
        try:
            if not provider.is_local:
                await self._permissions.require(
                    ApprovalRequest(
                        scope=PermissionScope.CLOUD_AI_CHAT,
                        action_title=f"Send message to {provider.config.display_name}",
                        details=(
                            f"Provider: {provider.config.display_name} | "
                            f"Model: {provider.config.model} | "
                            f"Messages in context: {len(prompt_messages)}"
                        ),
                        target=provider.config.base_url,
                    )
                )

            system_prompt = self._config_manager.config.ai.system_prompt
            context_packet: ProjectContextPacket | None = None
            if (
                use_project_context
                and self._project_service is not None
                and self._project_service.get_overview() is not None
            ):
                context_packet = self._project_service.build_ai_context(user_query)
                if context_packet is not None:
                    if not provider.is_local:
                        cited_preview = ", ".join(context_packet.cited_files[:5]) or "overview only"
                        await self._permissions.require(
                            ApprovalRequest(
                                scope=PermissionScope.CLOUD_PROJECT_CONTEXT,
                                action_title=f"Send bounded project context for '{context_packet.project_name}'",
                                details=(
                                    f"Context size: {context_packet.char_count} chars (bounded) | "
                                    f"Cited files: {cited_preview}"
                                ),
                                target=provider.config.base_url,
                            )
                        )
                    self._audit.record(
                        "ai_chat",
                        "project_context",
                        "attached",
                        f"Project={context_packet.project_name}, chars={context_packet.char_count}, files={len(context_packet.cited_files)}",
                        target=provider.config.base_url,
                    )
                    system_prompt = (
                        f"{system_prompt}\n\n"
                        f"Active Project Context (bounded static analysis):\n"
                        f"{context_packet.context_text}"
                    )

            self._bus.publish(
                ChatStreamStartedEvent(
                    message_id=assistant_msg.id,
                    provider_id=provider.config.id,
                    model=provider.config.model,
                    is_local=provider.is_local,
                )
            )
            ctx.report_progress(f"Streaming from {provider.config.model}...", None)

            chunks: list[str] = []
            finish_reason: str | None = None
            async for chunk in provider.stream_chat(
                prompt_messages,
                system_prompt=system_prompt,
            ):
                if ctx.is_cancelled:
                    break
                if chunk.text_delta:
                    chunks.append(chunk.text_delta)
                    assistant_msg.content = "".join(chunks)
                    self._bus.publish(
                        ChatStreamDeltaEvent(
                            message_id=assistant_msg.id,
                            delta=chunk.text_delta,
                        )
                    )
                if chunk.finish_reason:
                    finish_reason = chunk.finish_reason

            full_text = "".join(chunks)
            if not full_text:
                raise ProviderError("Provider completed without returning any text.")
            assistant_msg.content = full_text
            self._audit.record(
                "ai_chat",
                "completion",
                "ok",
                f"Model={provider.config.model}, local={provider.is_local}, chars={len(full_text)}",
                target=provider.config.base_url,
            )
            self._bus.publish(
                ChatStreamCompletedEvent(
                    message_id=assistant_msg.id,
                    full_text=full_text,
                    finish_reason=finish_reason,
                )
            )
        except asyncio.CancelledError:
            assistant_msg.error = "Response cancelled by user."
            self._audit.record(
                "ai_chat",
                "completion",
                "cancelled",
                "User cancelled active AI response.",
                target=provider.config.id,
            )
            self._bus.publish(
                ChatStreamFailedEvent(
                    message_id=assistant_msg.id,
                    error="Response cancelled by user.",
                    recoverable=True,
                )
            )
            raise
        except (PermissionDeniedError, ProviderError) as exc:
            assistant_msg.error = str(exc)
            self._audit.record(
                "ai_chat",
                "completion",
                "blocked" if isinstance(exc, PermissionDeniedError) else "error",
                str(exc),
                target=provider.config.id,
            )
            self._bus.publish(
                ChatStreamFailedEvent(
                    message_id=assistant_msg.id,
                    error=str(exc),
                    recoverable=True,
                )
            )
        except Exception as exc:
            logger.exception("Unexpected error during chat stream")
            assistant_msg.error = f"Unexpected error: {exc}"
            self._bus.publish(
                ChatStreamFailedEvent(
                    message_id=assistant_msg.id,
                    error=f"Unexpected error: {exc}",
                    recoverable=True,
                )
            )
        finally:
            if self._active_task_id == ctx.task_id:
                self._active_task_id = None
            await provider.aclose()
