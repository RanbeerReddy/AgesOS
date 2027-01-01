"""Unit tests for capability-based grants, expiration, revocation, and path binding."""

from pathlib import Path

import pytest

from aegisos.security.capabilities import (
    Capability,
    CapabilityManager,
    CapabilityRisk,
)


def test_capability_grant_lifecycle_and_single_use(tmp_path: Path) -> None:
    mgr = CapabilityManager()
    allowed = tmp_path / "projects"
    allowed.mkdir()
    target = allowed / "main.py"
    outside = tmp_path / "secret.txt"

    grant = mgr.issue_grant(
        agent_id=1,
        capabilities=[Capability.FILESYSTEM_READ, Capability.FILESYSTEM_DELETE],
        allowed_paths=[str(allowed)],
        ttl_seconds=60,
        single_use=True,
        approved=True,
    )
    assert grant.risk_level == CapabilityRisk.HIGH
    assert grant.status() == "active"

    # Outside path rejected before consumption
    with pytest.raises(PermissionError):
        mgr.authorize(
            grant.grant_id,
            1,
            Capability.FILESYSTEM_READ,
            target_path=str(outside),
            consume=False,
        )

    # Inside path succeeds and consumes single-use grant
    mgr.authorize(
        grant.grant_id,
        1,
        Capability.FILESYSTEM_READ,
        target_path=str(target),
        consume=True,
    )
    assert grant.status() == "consumed"

    # Reuse rejected
    with pytest.raises(PermissionError):
        mgr.authorize(
            grant.grant_id,
            1,
            Capability.FILESYSTEM_READ,
            target_path=str(target),
        )


def test_capability_grant_revocation_and_expiration() -> None:
    mgr = CapabilityManager()
    g1 = mgr.issue_grant(agent_id=2, capabilities=[Capability.PROCESS_LIST], ttl_seconds=60)
    assert mgr.revoke_grant(g1.grant_id) is True
    assert g1.status() == "revoked"
    with pytest.raises(PermissionError):
        mgr.authorize(g1.grant_id, 2, Capability.PROCESS_LIST)

    g2 = mgr.issue_grant(agent_id=2, capabilities=[Capability.SYSTEM_MONITOR], ttl_seconds=1)
    g2.expires_at = g2.created_at - 1
    assert g2.status() == "expired"
    with pytest.raises(PermissionError):
        mgr.authorize(g2.grant_id, 2, Capability.SYSTEM_MONITOR)
