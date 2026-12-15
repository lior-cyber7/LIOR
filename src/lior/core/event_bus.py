"""Typed publish/subscribe event bus decoupled from Qt widgets."""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
from collections import defaultdict
from collections.abc import Callable
from typing import Any, TypeVar

from lior.contracts.events import DomainEvent

logger = logging.getLogger("lior.event_bus")

EventT = TypeVar("EventT", bound=DomainEvent)
Subscriber = Callable[[Any], Any]


class EventBus:
    """In-process event bus supporting sync and async handlers with error isolation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._subscribers: dict[type[DomainEvent], list[Subscriber]] = defaultdict(list)
        self._global_subscribers: list[Subscriber] = []
        self._main_dispatcher: Callable[[Callable[[], None]], None] | None = None

    def set_main_dispatcher(self, dispatcher: Callable[[Callable[[], None]], None]) -> None:
        """Register a callback (e.g. Qt signal/timer) to marshal sync delivery onto GUI thread."""
        self._main_dispatcher = dispatcher

    def subscribe(self, event_type: type[EventT], handler: Callable[[EventT], Any]) -> Callable[[], None]:
        """Subscribe to a specific DomainEvent subclass and return an unsubscribe callback."""
        with self._lock:
            self._subscribers[event_type].append(handler)

        def unsubscribe() -> None:
            with self._lock:
                handlers = self._subscribers.get(event_type, [])
                if handler in handlers:
                    handlers.remove(handler)

        return unsubscribe

    def subscribe_all(self, handler: Callable[[DomainEvent], Any]) -> Callable[[], None]:
        """Subscribe to every DomainEvent emitted through the bus."""
        with self._lock:
            self._global_subscribers.append(handler)

        def unsubscribe() -> None:
            with self._lock:
                if handler in self._global_subscribers:
                    self._global_subscribers.remove(handler)

        return unsubscribe

    def publish(self, event: DomainEvent) -> None:
        """Publish an event to matching subscribers safely."""
        with self._lock:
            specific = list(self._subscribers.get(type(event), ()))
            wildcard = list(self._global_subscribers)

        for handler in [*specific, *wildcard]:
            self._dispatch(handler, event)

    def _dispatch(self, handler: Subscriber, event: DomainEvent) -> None:
        try:
            if inspect.iscoroutinefunction(handler):
                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(self._invoke_async(handler, event))
                except RuntimeError:
                    logger.debug("No running asyncio loop for async handler %s", handler)
                return

            if self._main_dispatcher is not None:
                self._main_dispatcher(lambda h=handler, e=event: self._invoke_sync(h, e))
            else:
                self._invoke_sync(handler, event)
        except Exception:
            logger.exception("Failed dispatching event %s to %s", type(event).__name__, handler)

    @staticmethod
    def _invoke_sync(handler: Subscriber, event: DomainEvent) -> None:
        try:
            handler(event)
        except Exception:
            logger.exception("Event handler error for %s", type(event).__name__)

    @staticmethod
    async def _invoke_async(handler: Subscriber, event: DomainEvent) -> None:
        try:
            await handler(event)
        except Exception:
            logger.exception("Async event handler error for %s", type(event).__name__)
