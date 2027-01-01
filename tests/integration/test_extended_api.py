"""Integration tests for extended AI provider, native runtime, and capability APIs."""

from __future__ import annotations

from fastapi.testclient import TestClient

from aegisos.main import app
from aegisos.security.policy import init_operator_token


def test_extended_ai_native_and_capability_endpoints() -> None:
    with TestClient(app) as client:
        token = init_operator_token()
        headers = {"X-Operator-Token": token}
        # AI providers overview
        r_prov = client.get("/ai/providers")
        assert r_prov.status_code == 200
        body = r_prov.json()
        assert body["active_provider"] == "ollama"
        assert len(body["providers"]) >= 2

        # Privacy mode blocks switching to external NIM
        r_priv = client.post(
            "/ai/providers/select",
            json={"provider": "nvidia_nim", "privacy_local_only": True},
        )
        assert r_priv.status_code == 400

        # Restore privacy_local_only=False
        r_reset = client.post(
            "/ai/providers/select",
            json={"provider": "ollama", "privacy_local_only": False},
        )
        assert r_reset.status_code == 200

        # Native health responds cleanly even if daemon isn't running
        r_nat = client.get("/native/health")
        assert r_nat.status_code == 200
        assert "connected" in r_nat.json()

        # Capability grant issuance requires operator auth
        r_unauth = client.post(
            "/security/capabilities",
            json={"agent_id": 1, "capabilities": ["filesystem.read"]},
        )
        assert r_unauth.status_code == 403

        r_issue = client.post(
            "/security/capabilities",
            headers=headers,
            json={
                "agent_id": 1,
                "capabilities": ["filesystem.read"],
                "ttl_seconds": 120,
                "reason": "test_grant",
            },
        )
        assert r_issue.status_code == 200
        grant_id = r_issue.json()["grant_id"]

        r_list = client.get("/security/capabilities")
        assert r_list.status_code == 200
        assert any(g["grant_id"] == grant_id for g in r_list.json()["grants"])

        r_rev = client.post(f"/security/capabilities/{grant_id}/revoke", headers=headers)
        assert r_rev.status_code == 200
        assert r_rev.json()["revoked"] is True
