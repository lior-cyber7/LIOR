"""Secure API key storage backed by Windows Credential Manager (keyring)."""

from __future__ import annotations

import logging

import keyring
from keyring.errors import KeyringError, NoKeyringError

from lior.core.exceptions import SecurityError

logger = logging.getLogger("lior.security.secrets")

KEYRING_SERVICE = "LIOR.Desktop"


class SecretVault:
    """Stores and retrieves provider API keys without writing secrets to disk config."""

    def __init__(self, *, service_name: str = KEYRING_SERVICE, use_keyring: bool = True) -> None:
        self._service_name = service_name
        self._memory_fallback: dict[str, str] = {}
        self._persistent = False
        self._backend_name = "session-memory"

        if use_keyring:
            try:
                backend = keyring.get_keyring()
                backend_cls = type(backend).__name__
                if "Fail" not in backend_cls and "Null" not in backend_cls:
                    # Probe read access so restricted sandboxes fall back cleanly
                    keyring.get_password(self._service_name, "__lior_probe__")
                    self._persistent = True
                    self._backend_name = backend_cls
            except Exception as exc:
                logger.warning("OS keyring unavailable; using session-only vault: %s", exc)

    @property
    def is_persistent(self) -> bool:
        return self._persistent

    @property
    def backend_name(self) -> str:
        return self._backend_name

    def set_api_key(self, provider_id: str, api_key: str) -> None:
        cleaned = api_key.strip()
        if not cleaned:
            self.delete_api_key(provider_id)
            return

        if self._persistent:
            try:
                keyring.set_password(self._service_name, self._key_name(provider_id), cleaned)
                self._memory_fallback.pop(provider_id, None)
                return
            except (KeyringError, NoKeyringError, Exception) as exc:
                raise SecurityError(
                    f"Failed to store API key in OS credential vault ({self._backend_name}): {exc}"
                ) from exc

        self._memory_fallback[provider_id] = cleaned

    def get_api_key(self, provider_id: str) -> str | None:
        if self._persistent:
            try:
                val = keyring.get_password(self._service_name, self._key_name(provider_id))
                if val:
                    return val
            except (KeyringError, NoKeyringError, Exception) as exc:
                logger.warning("Failed to read API key for '%s': %s", provider_id, exc)
        return self._memory_fallback.get(provider_id)

    def has_api_key(self, provider_id: str) -> bool:
        return bool(self.get_api_key(provider_id))

    def delete_api_key(self, provider_id: str) -> None:
        self._memory_fallback.pop(provider_id, None)
        if self._persistent:
            try:
                existing = keyring.get_password(self._service_name, self._key_name(provider_id))
                if existing is not None:
                    keyring.delete_password(self._service_name, self._key_name(provider_id))
            except Exception as exc:
                logger.warning("Failed deleting API key for '%s': %s", provider_id, exc)

    @staticmethod
    def _key_name(provider_id: str) -> str:
        return f"provider:{provider_id}:api_key"
