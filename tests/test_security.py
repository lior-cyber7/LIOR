"""Tests for SecretVault, AuditLog, and PermissionGate authorization enforcement."""

from __future__ import annotations

from pathlib import Path

import pytest

from lior.contracts.permissions import (
    ApprovalDecision,
    ApprovalRequest,
    PermissionPolicy,
    PermissionScope,
)
from lior.core.event_bus import EventBus
from lior.core.exceptions import PermissionDeniedError
from lior.security.audit import AuditLog
from lior.security.permissions import PermissionGate, default_permission_policies
from lior.security.secrets import SecretVault


def test_secret_vault_session_memory_storage() -> None:
    vault = SecretVault(use_keyring=False)
    assert not vault.is_persistent
    assert not vault.has_api_key("gemini")

    vault.set_api_key("gemini", "AIzaTestKey123456789012345")
    assert vault.has_api_key("gemini")
    assert vault.get_api_key("gemini") == "AIzaTestKey123456789012345"

    vault.delete_api_key("gemini")
    assert not vault.has_api_key("gemini")


def test_audit_log_persists_and_redacts(tmp_path: Path) -> None:
    bus = EventBus()
    audit_path = tmp_path / "audit.jsonl"
    log = AuditLog(audit_path, bus)
    log.record("ai_chat", "test", "failed", "Rejected key sk-1234567890abcdefghij")

    reloaded = AuditLog(audit_path, bus)
    entries = reloaded.recent(10)
    assert len(entries) == 1
    assert "sk-1234567890abcdefghij" not in entries[0].details
    assert "[REDACTED_OPENAI_KEY]" in entries[0].details


@pytest.mark.asyncio
async def test_permission_gate_policies_and_destructive_guard(tmp_path: Path) -> None:
    bus = EventBus()
    audit = AuditLog(tmp_path / "audit.jsonl", bus)
    gate = PermissionGate(default_permission_policies(), audit, bus)

    # DENY blocks without prompting
    deny_decision = await gate.authorize(
        ApprovalRequest(
            scope=PermissionScope.MICROPHONE,
            action_title="Open mic",
            details="Test mic",
        )
    )
    assert not deny_decision.approved

    # ASK without prompter fails closed
    with pytest.raises(PermissionDeniedError):
        await gate.require(
            ApprovalRequest(
                scope=PermissionScope.CLOUD_AI_CHAT,
                action_title="Send cloud prompt",
                details="Test",
            )
        )

    # ASK with prompter remembering ALLOW updates policy
    prompts = 0

    def allow_and_remember(_req: ApprovalRequest) -> ApprovalDecision:
        nonlocal prompts
        prompts += 1
        return ApprovalDecision(
            approved=True,
            remember_policy=PermissionPolicy.ALLOW,
            reason="User allowed",
        )

    gate.set_prompter(allow_and_remember)
    req = ApprovalRequest(
        scope=PermissionScope.CLOUD_AI_CHAT,
        action_title="Cloud prompt",
        details="Hello",
    )
    assert (await gate.require(req)).approved
    assert gate.get_policy(PermissionScope.CLOUD_AI_CHAT) == PermissionPolicy.ALLOW

    # Second non-destructive call uses ALLOW without re-prompting
    assert (await gate.require(req)).approved
    assert prompts == 1

    # Destructive action ALWAYS prompts even when policy is ALLOW
    gate.set_policy(PermissionScope.FILE_WRITE, PermissionPolicy.ALLOW)
    dest_req = ApprovalRequest(
        scope=PermissionScope.FILE_WRITE,
        action_title="Delete file",
        details="rm target",
        is_destructive=True,
    )
    assert (await gate.require(dest_req)).approved
    assert prompts == 2
