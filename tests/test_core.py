"""Tests for EventBus, TaskManager, and secret-redacting logging."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from lior.contracts.events import (
    DomainEvent,
    TaskCancelledEvent,
    TaskCompletedEvent,
    TaskFailedEvent,
    TaskStartedEvent,
)
from lior.core.event_bus import EventBus
from lior.core.logging import configure_logging, redact_secrets
from lior.core.task_manager import TaskContext, TaskManager


def test_secret_redaction_in_strings_and_logs(tmp_path: Path) -> None:
    sample = "Key AIzaSyDummySecretToken1234567890 and sk-proj-abcdefghijklmnop1234"
    masked = redact_secrets(sample)
    assert "AIzaSy" not in masked
    assert "sk-proj-" not in masked
    assert "[REDACTED_GOOGLE_KEY]" in masked
    assert "[REDACTED_OPENAI_KEY]" in masked

    logger = configure_logging(tmp_path / "logs")
    logger.info("Auth header Bearer mysecrettokenvalue12345 failed")
    for h in logger.handlers:
        h.flush()
    log_text = (tmp_path / "logs" / "lior.log").read_text(encoding="utf-8")
    assert "mysecrettokenvalue12345" not in log_text
    assert "[REDACTED_TOKEN]" in log_text


def test_event_bus_isolates_failing_subscribers() -> None:
    bus = EventBus()
    received: list[str] = []

    def bad_handler(_event: DomainEvent) -> None:
        raise RuntimeError("boom")

    def good_handler(event: DomainEvent) -> None:
        received.append(event.event_id)

    unsub_bad = bus.subscribe(DomainEvent, bad_handler)
    bus.subscribe(DomainEvent, good_handler)

    ev = DomainEvent()
    bus.publish(ev)
    assert received == [ev.event_id]

    unsub_bad()
    ev2 = DomainEvent()
    bus.publish(ev2)
    assert received == [ev.event_id, ev2.event_id]


@pytest.mark.asyncio
async def test_task_manager_lifecycle_and_cancellation() -> None:
    bus = EventBus()
    events: list[type[DomainEvent]] = []
    bus.subscribe_all(lambda e: events.append(type(e)))
    mgr = TaskManager(bus)

    async def quick(ctx: TaskContext) -> int:
        res = await mgr.run_blocking(lambda x: x * 2, 21)
        ctx.report_progress("done", 1.0)
        return res

    _, t1 = mgr.submit("quick", quick)
    assert await t1 == 42
    assert TaskStartedEvent in events
    assert TaskCompletedEvent in events

    async def slow(ctx: TaskContext) -> None:
        while not ctx.is_cancelled:
            await asyncio.sleep(0.05)

    tid, t2 = mgr.submit("slow", slow)
    await asyncio.sleep(0.02)
    assert mgr.cancel(tid)
    with pytest.raises(asyncio.CancelledError):
        await t2
    assert TaskCancelledEvent in events

    async def failing(_ctx: TaskContext) -> None:
        raise ValueError("expected failure")

    _, t3 = mgr.submit("failing", failing)
    with pytest.raises(ValueError):
        await t3
    assert TaskFailedEvent in events
