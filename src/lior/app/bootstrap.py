"""Application composition root wiring core, security, intelligence, and config."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from lior.app.configuration import ConfigManager
from lior.app.paths import AppPaths
from lior.contracts.permissions import PermissionPolicy, PermissionScope
from lior.core.event_bus import EventBus
from lior.core.logging import close_logging, configure_logging
from lior.core.service_registry import ServiceRegistry
from lior.core.task_manager import TaskManager
from lior.intelligence.chat_service import ChatService
from lior.intelligence.registry import ProviderRegistry
from lior.project_engine.service import ProjectIntelligenceService
from lior.security.audit import AuditLog
from lior.security.permissions import PermissionGate
from lior.security.secrets import SecretVault


@dataclass(slots=True)
class ApplicationContext:
    """Holds all initialized Phase 1 services for UI and headless tests."""

    paths: AppPaths
    config_manager: ConfigManager
    event_bus: EventBus
    task_manager: TaskManager
    service_registry: ServiceRegistry
    secret_vault: SecretVault
    audit_log: AuditLog
    permission_gate: PermissionGate
    provider_registry: ProviderRegistry
    chat_service: ChatService
    project_service: ProjectIntelligenceService

    async def shutdown(self) -> None:
        await self.task_manager.cancel_all()
        self.project_service.close()
        self.config_manager.save()
        self.audit_log.record("lifecycle", "shutdown", "ok", "LIOR shut down cleanly.")
        close_logging()


def build_application_context(
    *,
    data_dir: Path | None = None,
    use_keyring: bool = True,
) -> ApplicationContext:
    """Create and wire all Phase 1 services."""
    paths = AppPaths.resolve(data_dir)
    paths.data_dir.mkdir(parents=True, exist_ok=True)

    config_manager = ConfigManager(paths.config_path)
    level_name = config_manager.config.general.log_level.upper()
    log_level = getattr(logging, level_name, logging.INFO)
    configure_logging(paths.logs_dir, level=log_level)

    event_bus = EventBus()
    task_manager = TaskManager(event_bus)
    service_registry = ServiceRegistry()
    secret_vault = SecretVault(use_keyring=use_keyring)
    audit_log = AuditLog(paths.audit_path, event_bus)

    def _persist_policies(updated: dict[PermissionScope, PermissionPolicy]) -> None:
        config_manager.config.set_permission_policies(updated)
        config_manager.save()

    permission_gate = PermissionGate(
        config_manager.config.permission_policies(),
        audit_log,
        event_bus,
        on_policy_changed=_persist_policies,
    )
    provider_registry = ProviderRegistry(config_manager, secret_vault)
    project_service = ProjectIntelligenceService(
        paths,
        config_manager,
        event_bus,
        task_manager,
        audit_log,
    )
    # Attach any previously saved index before UI construction. This only opens
    # the existing SQLite index; it never starts a project scan.
    project_service.restore_last_project()
    chat_service = ChatService(
        config_manager,
        provider_registry,
        permission_gate,
        audit_log,
        event_bus,
        task_manager,
        project_service=project_service,
    )

    service_registry.register(ConfigManager, config_manager)
    service_registry.register(EventBus, event_bus)
    service_registry.register(TaskManager, task_manager)
    service_registry.register(SecretVault, secret_vault)
    service_registry.register(AuditLog, audit_log)
    service_registry.register(PermissionGate, permission_gate)
    service_registry.register(ProviderRegistry, provider_registry)
    service_registry.register(ProjectIntelligenceService, project_service)
    service_registry.register(ChatService, chat_service)

    audit_log.record(
        "lifecycle",
        "startup",
        "ok",
        f"LIOR Phase 1 initialized (vault={secret_vault.backend_name}).",
    )

    return ApplicationContext(
        paths=paths,
        config_manager=config_manager,
        event_bus=event_bus,
        task_manager=task_manager,
        service_registry=service_registry,
        secret_vault=secret_vault,
        audit_log=audit_log,
        permission_gate=permission_gate,
        provider_registry=provider_registry,
        chat_service=chat_service,
        project_service=project_service,
    )
