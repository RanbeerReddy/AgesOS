import asyncio

import pytest
from fastapi.testclient import TestClient

from aegisos import main, routes
from aegisos.runtime.manager import AgentRuntime, AgentRuntimeManager


def test_create_and_get_runtime() -> None:
    async def run() -> None:
        manager = AgentRuntimeManager()
        created = await manager.create_runtime(1)
        assert created == AgentRuntime(agent_id=1, status="idle")
        assert manager.get_runtime(1) is created
        assert manager.get_runtime(999) is None

    asyncio.run(run())


def test_duplicate_runtime_prevented() -> None:
    async def run() -> None:
        manager = AgentRuntimeManager()
        await manager.create_runtime(1)
        with pytest.raises(ValueError, match="already exists"):
            await manager.create_runtime(1)
        assert manager.active_count() == 1

    asyncio.run(run())


def test_remove_runtime_and_active_count() -> None:
    async def run() -> None:
        manager = AgentRuntimeManager()
        assert manager.active_count() == 0
        assert manager.active_agent_ids() == []

        await manager.create_runtime(2)
        await manager.create_runtime(1)
        assert manager.active_count() == 2
        assert manager.active_agent_ids() == [1, 2]

        removed = await manager.remove_runtime(1)
        assert removed == AgentRuntime(agent_id=1, status="idle")
        assert manager.get_runtime(1) is None
        assert manager.active_count() == 1
        assert manager.active_agent_ids() == [2]
        assert await manager.remove_runtime(1) is None

    asyncio.run(run())


def test_concurrent_runtime_creation() -> None:
    async def run() -> None:
        manager = AgentRuntimeManager()
        results = await asyncio.gather(
            *(manager.create_runtime(1) for _ in range(10)),
            return_exceptions=True,
        )
        created = [r for r in results if isinstance(r, AgentRuntime)]
        errors = [r for r in results if isinstance(r, ValueError)]

        assert len(created) == 1
        assert len(errors) == 9
        assert manager.active_count() == 1
        assert manager.active_agent_ids() == [1]

    asyncio.run(run())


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
