"""Factory and registry for configured LLMProvider instances."""

from __future__ import annotations

from lior.app.configuration import ConfigManager
from lior.contracts.models import ProviderConfig, ProviderKind
from lior.contracts.providers import LLMProvider
from lior.core.exceptions import ConfigurationError
from lior.intelligence.providers.gemini import GeminiProvider
from lior.intelligence.providers.ollama import OllamaProvider
from lior.intelligence.providers.openai_compat import OpenAICompatibleProvider
from lior.security.secrets import SecretVault


class ProviderRegistry:
    """Instantiates LLMProvider adapters on demand using current config and SecretVault."""

    def __init__(self, config_manager: ConfigManager, secret_vault: SecretVault) -> None:
        self._config_manager = config_manager
        self._secret_vault = secret_vault

    def list_configs(self) -> list[ProviderConfig]:
        return list(self._config_manager.config.ai.providers.values())

    def get_config(self, provider_id: str | None = None) -> ProviderConfig:
        ai_cfg = self._config_manager.config.ai
        pid = provider_id or ai_cfg.active_provider_id
        if pid not in ai_cfg.providers:
            raise ConfigurationError(f"Unknown AI provider '{pid}'.")
        return ai_cfg.providers[pid]

    def build_provider(self, provider_id: str | None = None) -> LLMProvider:
        cfg = self.get_config(provider_id)
        api_key = self._secret_vault.get_api_key(cfg.id) if cfg.requires_api_key else None
        if cfg.kind == ProviderKind.GEMINI:
            return GeminiProvider(cfg, api_key)
        if cfg.kind == ProviderKind.OPENAI:
            return OpenAICompatibleProvider(cfg, api_key)
        if cfg.kind == ProviderKind.OLLAMA:
            return OllamaProvider(cfg)
        raise ConfigurationError(f"Unsupported provider kind: {cfg.kind}")
