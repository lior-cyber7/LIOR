"""Typed domain events exchanged across LIOR subsystems via EventBus."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import uuid4

from lior.contracts.permissions import PermissionPolicy, PermissionScope
from lior.contracts.project import ProjectOverview


def _now() -> datetime:
    return datetime.now(UTC)


def _uid() -> str:
    return uuid4().hex[:12]


@dataclass(frozen=True, slots=True)
class DomainEvent:
    """Base class for all immutable domain events."""

    event_id: str = field(default_factory=_uid, kw_only=True)
    timestamp: datetime = field(default_factory=_now, kw_only=True)


@dataclass(frozen=True, slots=True)
class TaskStartedEvent(DomainEvent):
    task_id: str
    title: str
    cancellable: bool = True


@dataclass(frozen=True, slots=True)
class TaskProgressEvent(DomainEvent):
    task_id: str
    progress: float | None
    message: str


@dataclass(frozen=True, slots=True)
class TaskCompletedEvent(DomainEvent):
    task_id: str
    title: str
    duration_ms: float


@dataclass(frozen=True, slots=True)
class TaskFailedEvent(DomainEvent):
    task_id: str
    title: str
    error: str


@dataclass(frozen=True, slots=True)
class TaskCancelledEvent(DomainEvent):
    task_id: str
    title: str


@dataclass(frozen=True, slots=True)
class ChatStreamStartedEvent(DomainEvent):
    message_id: str
    provider_id: str
    model: str
    is_local: bool


@dataclass(frozen=True, slots=True)
class ChatStreamDeltaEvent(DomainEvent):
    message_id: str
    delta: str


@dataclass(frozen=True, slots=True)
class ChatStreamCompletedEvent(DomainEvent):
    message_id: str
    full_text: str
    finish_reason: str | None = None


@dataclass(frozen=True, slots=True)
class ChatStreamFailedEvent(DomainEvent):
    message_id: str
    error: str
    recoverable: bool = True


@dataclass(frozen=True, slots=True)
class PermissionDecisionEvent(DomainEvent):
    scope: PermissionScope
    approved: bool
    policy: PermissionPolicy
    action_title: str


@dataclass(frozen=True, slots=True)
class AuditLoggedEvent(DomainEvent):
    category: str
    action: str
    outcome: str
    details: str


@dataclass(frozen=True, slots=True)
class SettingsUpdatedEvent(DomainEvent):
    section: str


@dataclass(frozen=True, slots=True)
class SystemNotificationEvent(DomainEvent):
    level: str  # "info" | "warning" | "error"
    title: str
    message: str


@dataclass(frozen=True, slots=True)
class ProjectScanStartedEvent(DomainEvent):
    root_path: str
    task_id: str


@dataclass(frozen=True, slots=True)
class ProjectScanProgressEvent(DomainEvent):
    root_path: str
    scanned: int
    total: int
    current_file: str


@dataclass(frozen=True, slots=True)
class ProjectIndexedEvent(DomainEvent):
    root_path: str
    overview: ProjectOverview


@dataclass(frozen=True, slots=True)
class ProjectScanFailedEvent(DomainEvent):
    root_path: str
    error: str
