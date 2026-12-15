"""Background task orchestration with cancellation and progress events."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, TypeVar
from uuid import uuid4

from lior.contracts.events import (
    TaskCancelledEvent,
    TaskCompletedEvent,
    TaskFailedEvent,
    TaskProgressEvent,
    TaskStartedEvent,
)
from lior.core.event_bus import EventBus

logger = logging.getLogger("lior.tasks")
T = TypeVar("T")


@dataclass(slots=True)
class TaskContext:
    """Passed to managed background tasks for cooperative cancellation and progress."""

    task_id: str
    title: str
    _event_bus: EventBus
    _cancelled: bool = False

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    def report_progress(self, message: str, progress: float | None = None) -> None:
        self._event_bus.publish(
            TaskProgressEvent(task_id=self.task_id, progress=progress, message=message)
        )


@dataclass(slots=True)
class ManagedTaskRecord:
    task_id: str
    title: str
    status: str = "running"
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    cancellable: bool = True
    error: str | None = None


class TaskManager:
    """Tracks async background tasks and thread-offloaded CPU jobs."""

    def __init__(self, event_bus: EventBus) -> None:
        self._event_bus = event_bus
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._contexts: dict[str, TaskContext] = {}
        self._records: dict[str, ManagedTaskRecord] = {}

    def list_tasks(self) -> list[ManagedTaskRecord]:
        return list(self._records.values())

    def submit(
        self,
        title: str,
        coro_factory: Callable[[TaskContext], Coroutine[Any, Any, T]],
        *,
        cancellable: bool = True,
    ) -> tuple[str, asyncio.Task[T]]:
        """Schedule an async task and emit lifecycle events."""
        task_id = uuid4().hex[:10]
        ctx = TaskContext(task_id=task_id, title=title, _event_bus=self._event_bus)
        record = ManagedTaskRecord(task_id=task_id, title=title, cancellable=cancellable)
        self._contexts[task_id] = ctx
        self._records[task_id] = record

        async def _runner() -> T:
            t0 = time.perf_counter()
            self._event_bus.publish(
                TaskStartedEvent(task_id=task_id, title=title, cancellable=cancellable)
            )
            try:
                result = await coro_factory(ctx)
                record.status = "completed"
                self._event_bus.publish(
                    TaskCompletedEvent(
                        task_id=task_id,
                        title=title,
                        duration_ms=(time.perf_counter() - t0) * 1000.0,
                    )
                )
                return result
            except asyncio.CancelledError:
                ctx._cancelled = True
                record.status = "cancelled"
                self._event_bus.publish(TaskCancelledEvent(task_id=task_id, title=title))
                raise
            except Exception as exc:
                record.status = "failed"
                record.error = str(exc)
                logger.exception("Task '%s' (%s) failed", title, task_id)
                self._event_bus.publish(
                    TaskFailedEvent(task_id=task_id, title=title, error=str(exc))
                )
                raise
            finally:
                self._tasks.pop(task_id, None)
                self._contexts.pop(task_id, None)

        task = asyncio.create_task(_runner(), name=f"lior:{title}:{task_id}")
        self._tasks[task_id] = task
        return task_id, task

    async def run_blocking(self, func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Run CPU-bound or blocking synchronous work off the GUI/asyncio loop."""
        return await asyncio.to_thread(func, *args, **kwargs)

    def cancel(self, task_id: str) -> bool:
        """Request cancellation of a running task."""
        ctx = self._contexts.get(task_id)
        if ctx is not None:
            ctx._cancelled = True
        task = self._tasks.get(task_id)
        if task is not None and not task.done():
            return task.cancel()
        return False

    async def cancel_all(self) -> None:
        """Cancel and await all active tasks during application shutdown."""
        pending = [t for t in self._tasks.values() if not t.done()]
        for tid in list(self._tasks):
            self.cancel(tid)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
