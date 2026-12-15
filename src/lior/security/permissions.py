"""Centralized PermissionGate and ApprovalGate enforcing explicit authorization."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable

from lior.contracts.events import PermissionDecisionEvent
from lior.contracts.permissions import (
    ApprovalDecision,
    ApprovalRequest,
    PermissionPolicy,
    PermissionScope,
)
from lior.core.event_bus import EventBus
from lior.core.exceptions import PermissionDeniedError
from lior.security.audit import AuditLog

logger = logging.getLogger("lior.security.permissions")

ApprovalPrompter = Callable[[ApprovalRequest], ApprovalDecision | Awaitable[ApprovalDecision]]


def default_permission_policies() -> dict[PermissionScope, PermissionPolicy]:
    """Conservative default authorization policies aligned with SECURITY.md."""
    return {
        PermissionScope.CLOUD_AI_CHAT: PermissionPolicy.ASK,
        PermissionScope.CLOUD_PROJECT_CONTEXT: PermissionPolicy.ASK,
        PermissionScope.FILE_WRITE: PermissionPolicy.ASK,
        PermissionScope.TERMINAL_EXEC: PermissionPolicy.ASK,
        PermissionScope.GIT_MUTATE: PermissionPolicy.ASK,
        PermissionScope.MICROPHONE: PermissionPolicy.DENY,
        PermissionScope.SCREEN_CAPTURE: PermissionPolicy.DENY,
    }


class PermissionGate:
    """Evaluates permission policies, invokes user prompts, and records audit entries."""

    def __init__(
        self,
        policies: dict[PermissionScope, PermissionPolicy],
        audit_log: AuditLog,
        event_bus: EventBus,
        *,
        on_policy_changed: Callable[[dict[PermissionScope, PermissionPolicy]], None] | None = None,
    ) -> None:
        self._policies = default_permission_policies()
        self._policies.update(policies)
        self._audit_log = audit_log
        self._event_bus = event_bus
        self._on_policy_changed = on_policy_changed
        self._prompter: ApprovalPrompter | None = None

    def set_prompter(self, prompter: ApprovalPrompter | None) -> None:
        self._prompter = prompter

    def get_policy(self, scope: PermissionScope) -> PermissionPolicy:
        return self._policies.get(scope, PermissionPolicy.ASK)

    def all_policies(self) -> dict[PermissionScope, PermissionPolicy]:
        return dict(self._policies)

    def set_policy(self, scope: PermissionScope, policy: PermissionPolicy, *, reason: str = "User updated policy") -> None:
        self._policies[scope] = policy
        self._audit_log.record(
            "permission",
            "policy_change",
            policy.value,
            reason,
            scope=scope.value,
        )
        if self._on_policy_changed is not None:
            self._on_policy_changed(dict(self._policies))
        self._event_bus.publish(
            PermissionDecisionEvent(
                scope=scope,
                approved=policy == PermissionPolicy.ALLOW,
                policy=policy,
                action_title=reason,
            )
        )

    async def authorize(self, request: ApprovalRequest) -> ApprovalDecision:
        """Evaluate request against policy and prompt user when ASK or destructive."""
        policy = self.get_policy(request.scope)

        if policy == PermissionPolicy.DENY:
            decision = ApprovalDecision(
                approved=False,
                reason=f"Denied by policy ({request.scope.value} = deny).",
            )
            self._record_decision(request, decision, policy)
            return decision

        if policy == PermissionPolicy.ALLOW and not request.is_destructive:
            decision = ApprovalDecision(
                approved=True,
                reason=f"Authorized by policy ({request.scope.value} = allow).",
            )
            self._record_decision(request, decision, policy)
            return decision

        if self._prompter is None:
            decision = ApprovalDecision(
                approved=False,
                reason="Authorization required, but no interactive approval handler is attached.",
            )
            self._record_decision(request, decision, policy)
            return decision

        result = self._prompter(request)
        if inspect.isawaitable(result):
            decision = await result
        else:
            decision = result

        if decision.remember_policy is not None and not request.is_destructive:
            self.set_policy(
                request.scope,
                decision.remember_policy,
                reason=f"Remembered from prompt: {request.action_title}",
            )
            policy = decision.remember_policy

        self._record_decision(request, decision, policy)
        return decision

    async def require(self, request: ApprovalRequest) -> ApprovalDecision:
        """Authorize request or raise PermissionDeniedError."""
        decision = await self.authorize(request)
        if not decision.approved:
            raise PermissionDeniedError(decision.reason or f"Permission denied for {request.scope.value}")
        return decision

    def _record_decision(
        self,
        request: ApprovalRequest,
        decision: ApprovalDecision,
        policy: PermissionPolicy,
    ) -> None:
        self._audit_log.record(
            "permission",
            request.action_title,
            "approved" if decision.approved else "denied",
            f"{request.details} | {decision.reason}".strip(" |"),
            scope=request.scope.value,
            target=request.target,
        )
        self._event_bus.publish(
            PermissionDecisionEvent(
                scope=request.scope,
                approved=decision.approved,
                policy=policy,
                action_title=request.action_title,
            )
        )
