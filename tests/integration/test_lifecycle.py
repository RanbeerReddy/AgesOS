import asyncio
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos import main
from aegisos.api import routes
from aegisos.database.operations import create_agent, get_agent
from aegisos.database.session import create_db_engine, get_session, init_db
from aegisos.runtime.lifecycle import (
    AgentNotFoundError,
    AgentStatus,
    InvalidTransitionError,
    transition_agent,
)
from aegisos.runtime.manager import AgentRuntimeManager


def _temp_db_url(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"


@pytest.fixture
def api_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, AgentRuntimeManager]]:
    test_engine = create_db_engine(_temp_db_url(tmp_path))
    session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
    manager = AgentRuntimeManager()

    async def override_get_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    async def init_test_db() -> None:
        await init_db(test_engine)

    monkeypatch.setattr(main, "engine", test_engine)
    monkeypatch.setattr(main, "init_db", init_test_db)
    monkeypatch.setattr(routes, "runtime_manager", manager)
    main.app.dependency_overrides[get_session] = override_get_session

    try:
        with TestClient(main.app) as test_client:
            yield test_client, manager
    finally:
        main.app.dependency_overrides.clear()
        asyncio.run(test_engine.dispose())


def test_valid_transitions_and_runtime_consistency(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        manager = AgentRuntimeManager()
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                agent = await create_agent(session, name="lifecycle-agent")
                assert agent.status == AgentStatus.CREATED.value
                assert manager.get_runtime(agent.id) is None

                agent = await transition_agent(
                    session, agent.id, AgentStatus.INITIALIZING, manager
                )
                assert agent.status == "initializing"
                rt = manager.get_runtime(agent.id)
                assert rt is not None and rt.status == "initializing"

                agent = await transition_agent(
                    session, agent.id, AgentStatus.RUNNING, manager
                )
                assert agent.status == "running"
                assert manager.get_runtime(agent.id) is rt and rt.status == "running"

                agent = await transition_agent(
                    session, agent.id, AgentStatus.PAUSED, manager
                )
                assert agent.status == "paused"
                assert rt.status == "paused"

                agent = await transition_agent(
                    session, agent.id, AgentStatus.RUNNING, manager
                )
                assert agent.status == "running"
                assert rt.status == "running"

                agent = await transition_agent(
                    session, agent.id, AgentStatus.STOPPED, manager
                )
                assert agent.status == "stopped"
                assert rt.status == "stopped"
                assert manager.get_runtime(agent.id) is None
                assert manager.active_count() == 0

                persisted = await get_agent(session, agent.id)
                assert persisted is not None and persisted.status == "stopped"
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_paused_to_stopped_and_initializing_to_stopped(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        manager = AgentRuntimeManager()
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                a1 = await create_agent(session, name="a1")
                await transition_agent(session, a1.id, AgentStatus.INITIALIZING, manager)
                a1 = await transition_agent(session, a1.id, AgentStatus.STOPPED, manager)
                assert a1.status == "stopped"
                assert manager.get_runtime(a1.id) is None

                a2 = await create_agent(session, name="a2")
                await transition_agent(session, a2.id, AgentStatus.INITIALIZING, manager)
                await transition_agent(session, a2.id, AgentStatus.RUNNING, manager)
                await transition_agent(session, a2.id, AgentStatus.PAUSED, manager)
                a2 = await transition_agent(session, a2.id, AgentStatus.STOPPED, manager)
                assert a2.status == "stopped"
                assert manager.get_runtime(a2.id) is None
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_invalid_transitions_and_missing_agent(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        manager = AgentRuntimeManager()
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                with pytest.raises(AgentNotFoundError):
                    await transition_agent(session, 999, AgentStatus.INITIALIZING, manager)

                agent = await create_agent(session, name="strict")
                for invalid in (
                    AgentStatus.RUNNING,
                    AgentStatus.PAUSED,
                    AgentStatus.STOPPED,
                ):
                    with pytest.raises(InvalidTransitionError):
                        await transition_agent(session, agent.id, invalid, manager)
                assert manager.active_count() == 0

                await transition_agent(session, agent.id, AgentStatus.INITIALIZING, manager)
                await transition_agent(session, agent.id, AgentStatus.RUNNING, manager)
                await transition_agent(session, agent.id, AgentStatus.STOPPED, manager)

                with pytest.raises(InvalidTransitionError):
                    await transition_agent(session, agent.id, AgentStatus.RUNNING, manager)
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_lifecycle_endpoints(api_env: tuple[TestClient, AgentRuntimeManager]) -> None:
    client, manager = api_env

    for action in ("start", "pause", "resume", "stop"):
        assert client.post(f"/agents/999/{action}").status_code == 404

    agent = client.post("/agents", json={"name": "runner"}).json()
    agent_id = agent["id"]
    assert agent["status"] == "created"

    # Invalid actions before start
    assert client.post(f"/agents/{agent_id}/pause").status_code == 409
    assert client.post(f"/agents/{agent_id}/resume").status_code == 409
    assert client.post(f"/agents/{agent_id}/stop").status_code == 409

    # Start -> running
    started = client.post(f"/agents/{agent_id}/start")
    assert started.status_code == 200
    assert started.json()["status"] == "running"
    assert manager.get_runtime(agent_id) is not None
    assert manager.get_runtime(agent_id).status == "running"  # type: ignore[union-attr]
    assert client.get("/system/runtimes").json() == {
        "active_count": 1,
        "active_agent_ids": [agent_id],
    }

    # Cannot start again when running
    assert client.post(f"/agents/{agent_id}/start").status_code == 409

    # Pause -> paused
    paused = client.post(f"/agents/{agent_id}/pause")
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    assert manager.get_runtime(agent_id).status == "paused"  # type: ignore[union-attr]

    # Cannot start from paused; must resume
    assert client.post(f"/agents/{agent_id}/start").status_code == 409

    # Resume -> running
    resumed = client.post(f"/agents/{agent_id}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "running"
    assert manager.get_runtime(agent_id).status == "running"  # type: ignore[union-attr]

    # Stop -> stopped (removed from active runtimes, persisted in DB)
    stopped = client.post(f"/agents/{agent_id}/stop")
    assert stopped.status_code == 200
    assert stopped.json()["status"] == "stopped"
    assert manager.get_runtime(agent_id) is None
    assert client.get("/system/runtimes").json() == {
        "active_count": 0,
        "active_agent_ids": [],
    }
    assert client.get(f"/agents/{agent_id}").json()["status"] == "stopped"

    # Cannot restart stopped agent
    assert client.post(f"/agents/{agent_id}/start").status_code == 409
    assert client.post(f"/agents/{agent_id}/resume").status_code == 409
    assert client.post(f"/agents/{agent_id}/pause").status_code == 409
    assert client.post(f"/agents/{agent_id}/stop").status_code == 409
