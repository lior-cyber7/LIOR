"""Explicit error hierarchy for LIOR subsystems."""

from __future__ import annotations


class LiorError(Exception):
    """Base exception for all domain and infrastructure errors in LIOR."""


class ConfigurationError(LiorError):
    """Raised when configuration cannot be loaded or validated."""


class SecurityError(LiorError):
    """Raised on security or secret-storage failures."""


class PermissionDeniedError(SecurityError):
    """Raised when an operation is blocked by PermissionGate or user denial."""


class TaskCancelledError(LiorError):
    """Raised when an active background task is cancelled."""


class ProviderError(LiorError):
    """Base error for AI provider operations."""

    def __init__(self, message: str, *, recoverable: bool = True) -> None:
        super().__init__(message)
        self.recoverable = recoverable


class MissingApiKeyError(ProviderError):
    """Raised when a cloud provider is invoked without a configured API key."""


class AuthenticationError(ProviderError):
    """Raised when a provider rejects credentials (HTTP 401/403)."""


class RateLimitError(ProviderError):
    """Raised when a provider returns HTTP 429 rate-limiting."""


class NetworkUnavailableError(ProviderError):
    """Raised when a provider endpoint cannot be reached or times out."""


class ProviderResponseError(ProviderError):
    """Raised when a provider returns an unexpected HTTP status or payload."""
