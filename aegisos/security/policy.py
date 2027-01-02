"""Minimal centralized policy engine, operator approvals, and auth token guard."""

import asyncio
import hmac
import hashlib
import os
import secrets
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from pathlib import Path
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


class ApprovalNotFoundError(Exception):
    pass


class ApprovalConflictError(Exception):
    pass


def _has_critical_path(arguments: dict[str, Any]) -> bool:
    """Return True if any path argument targets C:\\ root or a Windows system directory."""
    critical_prefixes = (
        "c:\\windows",
        "c:\\program files",
        "c:\\program files (x86)",
        "c:\\programdata",
        "c:\\system volume information",
        "c:\\recovery",
        "c:\\$recycle.bin",
    )
    for key in ("path", "source", "destination", "root"):
        raw = arguments.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        norm = str(Path(raw.strip())).lower().rstrip("\\/")
        # Direct C:\ root or immediate child of C:\ (e.g. C: or C:\file.txt)
        if norm in ("c:", "c:\\") or (
            norm.startswith("c:\\") and "\\" not in norm[3:] and not norm.startswith("c:\\users")
        ):
            return True
        if any(norm == pref or norm.startswith(pref + "\\") for pref in critical_prefixes):
            return True
        if "\\appdata\\roaming" in norm:
            return True
    return False


class PolicyEngine:
    def __init__(
        self,
        permissions: Mapping[str, Mapping[str, str]] | None = None,
    ) -> None:
        raw = settings.agent_tool_permissions if permissions is None else permissions
        self._permissions: dict[str, dict[str, str]] = (
            {str(k): dict(v) for k, v in raw.items() if isinstance(v, Mapping)}
            if isinstance(raw, Mapping)
            else {}
        )

    def set_permission(self, agent_id: int, tool_name: str, decision: PolicyDecision) -> None:
        key = str(agent_id)
        if key not in self._permissions:
            self._permissions[key] = {}
        self._permissions[key][tool_name] = decision.value

    def get_agent_permissions(self, agent_id: int) -> dict[str, str]:
        return dict(self._permissions.get(str(agent_id), {}))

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

        if decision == PolicyDecision.ALLOW and _has_critical_path(arguments):
            return PolicyResult(
                PolicyDecision.ASK,
                "Critical system or C:\\ root path requires explicit operator approval",
            )

        return PolicyResult(decision, f"Configured as {decision.value}")


@dataclass
class PendingApproval:
    request_id: str
    agent_id: int
    execution_id: int
    tool_name: str
    risk_level: str
    arguments: dict[str, Any]
    created_at: datetime
    expires_at: datetime
    status: str = "pending"
    _future: asyncio.Future[bool] | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "agent_id": self.agent_id,
            "execution_id": self.execution_id,
            "tool_name": self.tool_name,
            "risk_level": self.risk_level,
            "arguments": self.arguments,
            "created_at": self.created_at.isoformat(),
            "expires_at": self.expires_at.isoformat(),
            "status": self.status,
        }


class ApprovalManager:
    def __init__(self, ttl_seconds: float | None = None) -> None:
        self.ttl_seconds = (
            settings.approval_timeout_seconds if ttl_seconds is None else ttl_seconds
        )
        self._items: dict[str, PendingApproval] = {}

    def _expire_stale(self) -> None:
        now = datetime.now(UTC)
        for item in self._items.values():
            if item.status == "pending" and now >= item.expires_at:
                item.status = "expired"
                if item._future is not None and not item._future.done():
                    item._future.set_result(False)

    async def request_approval(self, req: ApprovalRequest) -> bool:
        self._expire_stale()
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        now = datetime.now(UTC)
        request_id = uuid.uuid4().hex
        item = PendingApproval(
            request_id=request_id,
            agent_id=req.agent_id,
            execution_id=req.execution_id,
            tool_name=req.tool_name,
            risk_level=req.risk_level,
            arguments=dict(req.arguments),
            created_at=now,
            expires_at=now + timedelta(seconds=self.ttl_seconds),
            _future=future,
        )
        self._items[request_id] = item
        try:
            approved = await asyncio.wait_for(future, timeout=self.ttl_seconds)
            return approved is True
        except TimeoutError:
            if item.status == "pending":
                item.status = "expired"
            return False
        except asyncio.CancelledError:
            if item.status == "pending":
                item.status = "expired"
            raise

    def list_pending(self) -> list[dict[str, Any]]:
        self._expire_stale()
        return [
            item.to_dict()
            for item in sorted(self._items.values(), key=lambda x: x.created_at)
            if item.status == "pending"
        ]

    def resolve(self, request_id: str, approve: bool) -> dict[str, Any]:
        self._expire_stale()
        item = self._items.get(request_id)
        if item is None:
            raise ApprovalNotFoundError(f"Approval request '{request_id}' not found")
        if item.status == "expired":
            raise ApprovalConflictError(f"Approval request '{request_id}' has expired")
        if item.status != "pending":
            raise ApprovalConflictError(
                f"Approval request '{request_id}' is already {item.status}"
            )
        item.status = "approved" if approve else "rejected"
        if item._future is not None and not item._future.done():
            item._future.set_result(approve)
        return item.to_dict()


approval_manager = ApprovalManager()

_active_operator_token: str | None = None


def init_operator_token(token_path: str | None = None) -> str:
    global _active_operator_token
    env_token = settings.operator_token or os.environ.get("AEGISOS_OPERATOR_TOKEN")
    if env_token:
        _active_operator_token = env_token
        return _active_operator_token
    token = secrets.token_urlsafe(32)
    _active_operator_token = token
    path = Path(token_path or settings.operator_token_path)
    try:
        path.write_text(token, encoding="utf-8")
    except OSError:
        pass
    return token


def verify_operator_token(provided: str | None) -> bool:
    expected = settings.operator_token or _active_operator_token
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided, expected)


def compute_identity_hmac(nonce: str) -> str | None:
    expected = settings.operator_token or _active_operator_token
    if not expected or not nonce:
        return None
    return hmac.new(
        expected.encode("utf-8"), nonce.encode("utf-8"), hashlib.sha256
    ).hexdigest()
