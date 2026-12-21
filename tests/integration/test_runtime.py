import asyncio

import pytest
from fastapi.testclient import TestClient

from aegisos import main
from aegisos.api import routes
from aegisos.runtime.manager import AgentRuntimeManager


def test_system_runtimes_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = AgentRuntimeManager()
    monkeypatch.setattr(routes, "runtime_manager", manager)
    client = TestClient(main.app)

    empty_resp = client.get("/system/runtimes")
    assert empty_resp.status_code == 200
    assert empty_resp.json() == {"active_count": 0, "active_agent_ids": []}

    asyncio.run(manager.create_runtime(1))
    populated_resp = client.get("/system/runtimes")
    assert populated_resp.status_code == 200
    assert populated_resp.json() == {"active_count": 1, "active_agent_ids": [1]}
