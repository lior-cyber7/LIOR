"""Security and permission contracts shared across all subsystems."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4


class PermissionScope(StrEnum):
    """Sensitive capabilities governed by PermissionGate."""

    CLOUD_AI_CHAT = "cloud_ai_chat"
    CLOUD_PROJECT_CONTEXT = "cloud_project_context"
    FILE_WRITE = "file_write"
    TERMINAL_EXEC = "terminal_exec"
    GIT_MUTATE = "git_mutate"
    MICROPHONE = "microphone"
    SCREEN_CAPTURE = "screen_capture"


SCOPE_DESCRIPTIONS: dict[PermissionScope, tuple[str, str]] = {
    PermissionScope.CLOUD_AI_CHAT: (
        "Cloud AI Conversation",
        "Send conversation prompts and chat history to external cloud AI providers.",
    ),
    PermissionScope.CLOUD_PROJECT_CONTEXT: (
        "Cloud Project Context",
        "Send selected repository snippets or diagnostics to external cloud AI providers (Phase 2+).",
    ),
    PermissionScope.FILE_WRITE: (
        "File Modifications",
        "Create, modify, or delete files inside a user workspace (always requires diff approval).",
    ),
    PermissionScope.TERMINAL_EXEC: (
        "Terminal Command Execution",
        "Run development commands, linters, or test suites in a shell (Phase 3+).",
    ),
    PermissionScope.GIT_MUTATE: (
        "Git Repository Mutations",
        "Stage, commit, switch branches, or modify Git state (Phase 3+).",
    ),
    PermissionScope.MICROPHONE: (
        "Microphone Audio Input",
        "Capture audio from a microphone for voice recognition (Phase 4+).",
    ),
    PermissionScope.SCREEN_CAPTURE: (
        "Window / Screen Capture",
        "Capture selected window or display content for contextual assistance (Phase 5+).",
    ),
}


class PermissionPolicy(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    """Explicit authorization prompt presented before a sensitive action."""

    scope: PermissionScope
    action_title: str
    details: str
    target: str = ""
    is_destructive: bool = False
    request_id: str = field(default_factory=lambda: uuid4().hex[:12])


@dataclass(frozen=True, slots=True)
class ApprovalDecision:
    """User or policy decision returned by ApprovalGate."""

    approved: bool
    remember_policy: PermissionPolicy | None = None
    reason: str = ""
    decided_at: datetime = field(default_factory=lambda: datetime.now(UTC))
