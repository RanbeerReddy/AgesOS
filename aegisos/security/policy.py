from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from aegisos.config import settings


class PolicyDecision(str, Enum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    ASK = "ASK"


@dataclass(frozen=True)
class ExecutionContext:
    agent_id: int
    execution_id: int


@dataclass(frozen=True)
class PolicyResult:
    decision: PolicyDecision
    reason: str


@dataclass(frozen=True)
class ApprovalRequest:
    agent_id: int
    execution_id: int
    tool_name: str
    risk_level: str
    arguments: dict[str, Any]


ApprovalCallback = Callable[[ApprovalRequest], Awaitable[bool]]


class PermissionDeniedError(Exception):
    pass


class AuditPersistenceError(Exception):
    pass


class PolicyEngine:
    def __init__(
        self,
        permissions: Mapping[str, Mapping[str, str]] | None = None,
    ) -> None:
        raw = settings.agent_tool_permissions if permissions is None else permissions
        self._permissions: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}

    def evaluate(
        self,
        agent_id: int,
        tool_name: str,
        risk_level: str,
        arguments: dict[str, Any],
    ) -> PolicyResult:
        agent_perms = self._permissions.get(str(agent_id))
        if not isinstance(agent_perms, Mapping):
            return PolicyResult(PolicyDecision.DENY, "No permissions configured for agent")

        raw_decision = agent_perms.get(tool_name)
        if raw_decision is None:
            return PolicyResult(PolicyDecision.DENY, "Tool permission not configured")

        if not isinstance(raw_decision, str):
            return PolicyResult(PolicyDecision.DENY, "Invalid policy decision")

        try:
            decision = PolicyDecision(raw_decision.upper())
        except ValueError:
            return PolicyResult(PolicyDecision.DENY, "Invalid policy decision")

        if risk_level == "EXEC" and decision == PolicyDecision.ALLOW:
            return PolicyResult(
                PolicyDecision.ASK,
                "EXEC tool requires explicit operator approval",
            )

        return PolicyResult(decision, f"Configured as {decision.value}")
