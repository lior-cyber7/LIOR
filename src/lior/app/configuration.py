"""Typed persistent application configuration (excludes secrets/API keys)."""

from __future__ import annotations

import contextlib
import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from lior.contracts.models import ProviderConfig, ProviderKind
from lior.contracts.permissions import PermissionPolicy, PermissionScope
from lior.core.exceptions import ConfigurationError

logger = logging.getLogger("lior.app.config")


def default_providers() -> dict[str, ProviderConfig]:
    return {
        "gemini": ProviderConfig(
            id="gemini",
            kind=ProviderKind.GEMINI,
            display_name="Google Gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            model="gemini-2.5-flash",
            temperature=0.4,
            max_tokens=2048,
            timeout_seconds=60.0,
            requires_api_key=True,
        ),
        "openai": ProviderConfig(
            id="openai",
            kind=ProviderKind.OPENAI,
            display_name="OpenAI / Compatible",
            base_url="https://api.openai.com/v1",
            model="gpt-4o-mini",
            temperature=0.4,
            max_tokens=2048,
            timeout_seconds=60.0,
            requires_api_key=True,
        ),
        "ollama": ProviderConfig(
            id="ollama",
            kind=ProviderKind.OLLAMA,
            display_name="Local Ollama",
            base_url="http://127.0.0.1:11434",
            model="qwen2.5-coder:7b",
            temperature=0.3,
            max_tokens=2048,
            timeout_seconds=90.0,
            requires_api_key=False,
        ),
    }


def default_permission_map() -> dict[str, str]:
    return {
        PermissionScope.CLOUD_AI_CHAT.value: PermissionPolicy.ASK.value,
        PermissionScope.CLOUD_PROJECT_CONTEXT.value: PermissionPolicy.ASK.value,
        PermissionScope.FILE_WRITE.value: PermissionPolicy.ASK.value,
        PermissionScope.TERMINAL_EXEC.value: PermissionPolicy.ASK.value,
        PermissionScope.GIT_MUTATE.value: PermissionPolicy.ASK.value,
        PermissionScope.MICROPHONE.value: PermissionPolicy.DENY.value,
        PermissionScope.SCREEN_CAPTURE.value: PermissionPolicy.DENY.value,
    }


class GeneralSettings(BaseModel):
    language: str = "en"
    theme: str = "obsidian-dark"
    confirm_on_exit_with_active_tasks: bool = True
    log_level: str = "INFO"


class AISettings(BaseModel):
    active_provider_id: str = "gemini"
    system_prompt: str = (
        "You are LIOR, a calm, technically rigorous desktop AI engineering companion. "
        "Distinguish verified facts from assumptions or suggestions. "
        "Never claim to have inspected files, run commands, or performed actions that were not actually executed."
    )
    stream_responses: bool = True
    providers: dict[str, ProviderConfig] = Field(default_factory=default_providers)


class WindowSettings(BaseModel):
    width: int = 1360
    height: int = 860
    last_page: str = "chat"


class ProjectSettings(BaseModel):
    last_project_path: str | None = None
    custom_excluded_dirs: list[str] = Field(default_factory=list)
    max_file_size_kb: int = Field(default=1024, ge=64, le=10240)
    include_project_context_in_chat: bool = True


class AppConfig(BaseModel):
    version: int = 1
    general: GeneralSettings = Field(default_factory=GeneralSettings)
    ai: AISettings = Field(default_factory=AISettings)
    permissions: dict[str, str] = Field(default_factory=default_permission_map)
    window: WindowSettings = Field(default_factory=WindowSettings)
    projects: ProjectSettings = Field(default_factory=ProjectSettings)

    def permission_policies(self) -> dict[PermissionScope, PermissionPolicy]:
        parsed: dict[PermissionScope, PermissionPolicy] = {}
        for scope in PermissionScope:
            raw = self.permissions.get(scope.value, PermissionPolicy.ASK.value)
            try:
                parsed[scope] = PermissionPolicy(raw)
            except ValueError:
                parsed[scope] = PermissionPolicy.ASK
        return parsed

    def set_permission_policies(self, policies: dict[PermissionScope, PermissionPolicy]) -> None:
        self.permissions = {scope.value: policy.value for scope, policy in policies.items()}


class ConfigManager:
    """Loads and atomically saves non-secret application configuration."""

    def __init__(self, config_path: Path) -> None:
        self._path = config_path
        self._config = self._load_or_create()

    @property
    def config(self) -> AppConfig:
        return self._config

    def _load_or_create(self) -> AppConfig:
        if not self._path.exists():
            cfg = AppConfig()
            self._write_atomic(cfg)
            return cfg

        try:
            raw = self._path.read_text(encoding="utf-8")
            cfg = AppConfig.model_validate_json(raw)
            # Ensure newly introduced default providers exist without overwriting user edits.
            for pid, pcfg in default_providers().items():
                cfg.ai.providers.setdefault(pid, pcfg)
            return cfg
        except Exception as exc:
            # Never silently destroy user configuration; back it up first.
            stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
            backup = self._path.with_name(f"{self._path.stem}.corrupt-{stamp}{self._path.suffix}")
            with contextlib.suppress(OSError):
                shutil.copy2(self._path, backup)
            logger.error("Corrupt config backed up to %s: %s", backup, exc)
            raise ConfigurationError(
                f"Failed to parse configuration ({self._path}). A backup was preserved at {backup}: {exc}"
            ) from exc

    def save(self) -> None:
        self._write_atomic(self._config)

    def _write_atomic(self, cfg: AppConfig) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._path.with_suffix(".tmp")
        tmp_path.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
        tmp_path.replace(self._path)
