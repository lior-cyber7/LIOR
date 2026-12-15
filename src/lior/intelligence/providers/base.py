"""Shared HTTP utilities, local-host detection, and error classification."""

from __future__ import annotations

import ipaddress
import json
from typing import Any
from urllib.parse import urlparse

import httpx

from lior.core.exceptions import (
    AuthenticationError,
    NetworkUnavailableError,
    ProviderError,
    ProviderResponseError,
    RateLimitError,
)
from lior.core.logging import redact_secrets


def parse_stream_json(raw: str, provider_name: str) -> dict[str, Any]:
    """Parse a streaming JSON chunk and surface mid-stream error payloads cleanly."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        snippet = redact_secrets(raw[:200])
        raise ProviderResponseError(
            f"{provider_name} sent malformed streaming data: {snippet}"
        ) from exc
    if not isinstance(data, dict):
        raise ProviderResponseError(f"{provider_name} sent unexpected streaming payload type.")
    if "error" in data and data["error"]:
        err = data["error"]
        msg = err.get("message", err) if isinstance(err, dict) else err
        raise ProviderResponseError(f"{provider_name} stream error: {redact_secrets(str(msg))}")
    return data


def is_local_url(url: str) -> bool:
    """Return True if URL targets loopback/local machine only."""
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower()
        if host in {"localhost", "127.0.0.1", "::1"}:
            return True
        ip = ipaddress.ip_address(host)
        return ip.is_loopback
    except ValueError:
        return False


def classify_http_status(status_code: int, body_text: str, provider_name: str) -> ProviderError:
    """Convert HTTP error status into an actionable, secret-redacted ProviderError."""
    snippet = redact_secrets(body_text.strip())
    if len(snippet) > 400:
        snippet = snippet[:400] + "..."
    try:
        parsed = json.loads(body_text)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and "message" in err:
                snippet = redact_secrets(str(err["message"]))
            elif isinstance(err, str):
                snippet = redact_secrets(err)
    except json.JSONDecodeError:
        pass

    if status_code in (401, 403):
        return AuthenticationError(
            f"{provider_name} rejected the API key or permissions (HTTP {status_code}): {snippet}"
        )
    if status_code == 429:
        return RateLimitError(
            f"{provider_name} rate limit or quota exceeded (HTTP 429): {snippet}"
        )
    return ProviderResponseError(
        f"{provider_name} returned HTTP {status_code}: {snippet or 'Unexpected error response.'}"
    )


def map_httpx_exception(exc: Exception, provider_name: str, base_url: str) -> ProviderError:
    """Translate httpx transport exceptions into clear user-facing errors."""
    if isinstance(exc, httpx.TimeoutException):
        return NetworkUnavailableError(
            f"Timed out waiting for {provider_name} ({base_url}). Check connectivity or increase timeout."
        )
    if isinstance(exc, httpx.ConnectError):
        return NetworkUnavailableError(
            f"Could not connect to {provider_name} at {base_url}. "
            "Verify your internet connection or that the local model server is running."
        )
    if isinstance(exc, httpx.HTTPError):
        return NetworkUnavailableError(f"Transport error communicating with {provider_name}: {exc}")
    return ProviderResponseError(f"Unexpected error in {provider_name}: {exc}")
