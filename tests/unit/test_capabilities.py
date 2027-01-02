"""Unit tests for capability-based grants, expiration, revocation, and path binding."""

from pathlib import Path

import pytest

from aegisos.security.capabilities import (
    Capability,
    CapabilityManager,
    CapabilityRisk,
)
from aegisos.security.policy import PolicyDecision, PolicyEngine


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


def test_policy_escalates_critical_system_paths_and_exec_to_ask() -> None:
    engine = PolicyEngine(
        permissions={
            "1": {
                "native_create_file": "ALLOW",
                "native_delete_file": "ALLOW",
                "native_run_command": "ALLOW",
            }
        }
    )

    # Normal user Desktop path stays ALLOW
    assert (
        engine.evaluate(
            1,
            "native_create_file",
            "WRITE",
            {"path": r"C:\Users\sanku\Desktop\images\note.txt"},
        ).decision
        == PolicyDecision.ALLOW
    )

    # C:\Windows, C:\Program Files, C:\ root, and AppData escalate to ASK
    for crit in (
        r"C:\Windows\System32\drivers\etc\hosts",
        r"C:\Program Files\App\test.txt",
        r"C:\topfile.txt",
        r"C:\Users\sanku\AppData\Roaming\Microsoft\secret.txt",
    ):
        res = engine.evaluate(1, "native_delete_file", "WRITE", {"path": crit})
        assert res.decision == PolicyDecision.ASK

    # EXEC tool (installs/commands) escalates to ASK
    assert (
        engine.evaluate(1, "native_run_command", "EXEC", {"executable": "winget.exe"}).decision
        == PolicyDecision.ASK
    )
