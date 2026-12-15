"""Minimal typed service container for dependency injection across subsystems."""

from __future__ import annotations

from typing import Any, TypeVar

T = TypeVar("T")


class ServiceRegistry:
    """Stores protocol implementations without introducing circular imports."""

    def __init__(self) -> None:
        self._services: dict[Any, Any] = {}

    def register(self, key: type[T], instance: T) -> None:
        self._services[key] = instance

    def get(self, key: type[T]) -> T:
        if key not in self._services:
            raise KeyError(f"Service not registered: {key!r}")
        return self._services[key]

    def has(self, key: type[Any]) -> bool:
        return key in self._services
