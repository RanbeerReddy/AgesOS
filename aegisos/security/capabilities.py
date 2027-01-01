"""Capability-based permissions, risk levels, and short-lived argument-bound grants."""

from __future__ import annotations

import time
import uuid
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class Capability(str, Enum):
    FILESYSTEM_READ = "filesystem.read"
    FILESYSTEM_WRITE = "filesystem.write"
    FILESYSTEM_DELETE = "filesystem.delete"
    PROCESS_LIST = "process.list"
    PROCESS_LAUNCH = "process.launch"
    PROCESS_TERMINATE = "process.terminate"
    DESKTOP_WINDOW_READ = "desktop.window.read"
    DESKTOP_WINDOW_CONTROL = "desktop.window.control"
    DESKTOP_SCREENSHOT = "desktop.screenshot"
    DESKTOP_INPUT = "desktop.input"
    SYSTEM_MONITOR = "system.monitor"
    COMMAND_EXECUTE = "command.execute"


class CapabilityRisk(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


CAPABILITY_RISK_MAP: dict[Capability, CapabilityRisk] = {
    Capability.FILESYSTEM_READ: CapabilityRisk.LOW,
    Capability.FILESYSTEM_WRITE: CapabilityRisk.MEDIUM,
    Capability.FILESYSTEM_DELETE: CapabilityRisk.HIGH,
    Capability.PROCESS_LIST: CapabilityRisk.LOW,
    Capability.PROCESS_LAUNCH: CapabilityRisk.MEDIUM,
    Capability.PROCESS_TERMINATE: CapabilityRisk.HIGH,
    Capability.DESKTOP_WINDOW_READ: CapabilityRisk.LOW,
    Capability.DESKTOP_WINDOW_CONTROL: CapabilityRisk.MEDIUM,
    Capability.DESKTOP_SCREENSHOT: CapabilityRisk.HIGH,
    Capability.DESKTOP_INPUT: CapabilityRisk.HIGH,
    Capability.SYSTEM_MONITOR: CapabilityRisk.LOW,
    Capability.COMMAND_EXECUTE: CapabilityRisk.HIGH,
}


class CapabilityGrant(BaseModel):
    grant_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    agent_id: int
    capabilities: list[Capability]
    allowed_paths: list[str] = Field(default_factory=list)
    single_use: bool = False
    approved: bool = False
    risk_level: CapabilityRisk = CapabilityRisk.LOW
    reason: str = ""
    created_at: int = Field(default_factory=lambda: int(time.time()))
    expires_at: int
    revoked: bool = False
    consumed: bool = False

    def is_expired(self, now: int | None = None) -> bool:
        check_time = int(time.time()) if now is None else now
        return check_time >= self.expires_at

    def status(self, now: int | None = None) -> str:
        if self.revoked:
            return "revoked"
        if self.single_use and self.consumed:
            return "consumed"
        if self.is_expired(now):
            return "expired"
        return "active"

    def to_ipc_payload(self) -> dict[str, Any]:
        return {
            "grant_id": self.grant_id,
            "agent_id": self.agent_id,
            "capabilities": [c.value for c in self.capabilities],
            "allowed_paths": self.allowed_paths,
            "single_use": self.single_use,
            "approved": self.approved,
            "expires_at": self.expires_at,
            "revoked": self.revoked,
        }


class CapabilityManager:
    """Issues, validates, consumes, and revokes capability grants."""

    def __init__(self) -> None:
        self._grants: dict[str, CapabilityGrant] = {}

    def issue_grant(
        self,
        agent_id: int,
        capabilities: list[Capability],
        *,
        allowed_paths: list[str] | None = None,
        ttl_seconds: int = 300,
        single_use: bool = False,
        approved: bool = False,
        reason: str = "",
    ) -> CapabilityGrant:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        risk = CapabilityRisk.LOW
        order = [
            CapabilityRisk.LOW,
            CapabilityRisk.MEDIUM,
            CapabilityRisk.HIGH,
            CapabilityRisk.CRITICAL,
        ]
        for cap in capabilities:
            cap_risk = CAPABILITY_RISK_MAP.get(cap, CapabilityRisk.HIGH)
            if order.index(cap_risk) > order.index(risk):
                risk = cap_risk

        now = int(time.time())
        grant = CapabilityGrant(
            agent_id=agent_id,
            capabilities=list(capabilities),
            allowed_paths=[str(Path(p).resolve()) for p in (allowed_paths or [])],
            single_use=single_use,
            approved=approved,
            risk_level=risk,
            reason=reason,
            created_at=now,
            expires_at=now + ttl_seconds,
        )
        self._grants[grant.grant_id] = grant
        return grant

    def get_grant(self, grant_id: str) -> CapabilityGrant | None:
        return self._grants.get(grant_id)

    def revoke_grant(self, grant_id: str) -> bool:
        grant = self._grants.get(grant_id)
        if grant is None:
            return False
        grant.revoked = True
        return True

    def authorize(
        self,
        grant_id: str,
        agent_id: int,
        required_capability: Capability,
        *,
        target_path: str | None = None,
        consume: bool = True,
    ) -> CapabilityGrant:
        grant = self._grants.get(grant_id)
        if grant is None:
            raise PermissionError(f"Unknown capability grant: {grant_id}")
        if grant.agent_id != agent_id:
            raise PermissionError("Capability grant does not belong to agent")
        if grant.revoked:
            raise PermissionError("Capability grant has been revoked")
        if grant.is_expired():
            raise PermissionError("Capability grant has expired")
        if grant.single_use and grant.consumed:
            raise PermissionError("Single-use capability grant already consumed")
        if required_capability not in grant.capabilities:
            raise PermissionError(
                f"Grant missing required capability: {required_capability.value}"
            )
        if target_path is not None and grant.allowed_paths:
            resolved_target = Path(target_path).resolve()
            if not any(
                resolved_target == Path(root) or Path(root) in resolved_target.parents
                for root in grant.allowed_paths
            ):
                raise PermissionError(
                    f"Target path '{target_path}' outside grant allowed_paths"
                )
        if grant.single_use and consume:
            grant.consumed = True
        return grant

    def list_grants(
        self,
        *,
        agent_id: int | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        now = int(time.time())
        items: list[dict[str, Any]] = []
        for grant in self._grants.values():
            if agent_id is not None and grant.agent_id != agent_id:
                continue
            grant_status = grant.status(now)
            if status is not None and grant_status != status:
                continue
            items.append(
                {
                    "grant_id": grant.grant_id,
                    "agent_id": grant.agent_id,
                    "capabilities": [c.value for c in grant.capabilities],
                    "allowed_paths": grant.allowed_paths,
                    "single_use": grant.single_use,
                    "approved": grant.approved,
                    "risk_level": grant.risk_level.value,
                    "reason": grant.reason,
                    "created_at": grant.created_at,
                    "expires_at": grant.expires_at,
                    "status": grant_status,
                }
            )
        return items


capability_manager = CapabilityManager()
