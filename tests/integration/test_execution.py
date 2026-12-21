import asyncio
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos import main
from aegisos.api import routes
from aegisos.database.models import ExecutionStatus
from aegisos.database.operations import (
    create_agent,
    get_execution,
    list_executions_by_agent,
)
from aegisos.database.session import create_db_engine, get_session, init_db
from aegisos.runtime.execution import (
    AgentNotRunningError,
    ExecutionHandler,
    ExecutorNotConfiguredError,
    get_execution_handler,
)
from aegisos.runtime.lifecycle import (
    AgentNotFoundError,
    pause_agent,
    start_agent,
    stop_agent,
)
from aegisos.runtime.manager import AgentRuntimeManager


class FakeExecutor:
    def __init__(self, response: str = "done") -> None:
        self.response = response

    async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
        return f"{self.response}:{agent_id}:{task_input}"


class FailingExecutor:
    async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
        raise RuntimeError("executor boom")


class CancellingExecutor:
    async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
        raise asyncio.CancelledError()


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
    main.app.dependency_overrides[get_execution_handler] = lambda: ExecutionHandler(
        FakeExecutor("ok")
    )

    try:
        with TestClient(main.app) as test_client:
            yield test_client, manager
    finally:
        main.app.dependency_overrides.clear()
        asyncio.run(test_engine.dispose())


def test_successful_execution_and_retrieval(
    api_env: tuple[TestClient, AgentRuntimeManager],
) -> None:
    client, _ = api_env
    agent = client.post("/agents", json={"name": "worker"}).json()
    agent_id = agent["id"]
    assert client.post(f"/agents/{agent_id}/start").status_code == 200

    resp = client.post(f"/agents/{agent_id}/execute", json={"task_input": "hello"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] >= 1
    assert data["agent_id"] == agent_id
    assert data["task_input"] == "hello"
    assert data["task_output"] == f"ok:{agent_id}:hello"
    assert data["status"] == ExecutionStatus.COMPLETED.value
    assert data["completed_at"] is not None

    fetched = client.get(f"/executions/{data['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == data


def test_execution_rejects_missing_paused_and_stopped_agents(
    api_env: tuple[TestClient, AgentRuntimeManager],
) -> None:
    client, _ = api_env

    assert (
        client.post("/agents/999/execute", json={"task_input": "nope"}).status_code
        == 404
    )

    agent_id = client.post("/agents", json={"name": "gated"}).json()["id"]
    # Created (not running)
    assert (
        client.post(
            f"/agents/{agent_id}/execute", json={"task_input": "too early"}
        ).status_code
        == 409
    )

    client.post(f"/agents/{agent_id}/start")
    client.post(f"/agents/{agent_id}/pause")
    assert (
        client.post(
            f"/agents/{agent_id}/execute", json={"task_input": "paused"}
        ).status_code
        == 409
    )

    client.post(f"/agents/{agent_id}/stop")
    assert (
        client.post(
            f"/agents/{agent_id}/execute", json={"task_input": "stopped"}
        ).status_code
        == 409
    )


def test_no_executor_configured_fails_clearly(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        manager = AgentRuntimeManager()
        handler = ExecutionHandler(executor=None)
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                agent = await create_agent(session, name="no-exec")
                await start_agent(session, agent.id, manager)

                with pytest.raises(ExecutorNotConfiguredError):
                    await handler.execute(session, agent.id, "task")

                executions = await list_executions_by_agent(session, agent.id)
                assert len(executions) == 1
                assert executions[0].status == ExecutionStatus.FAILED.value
                assert executions[0].task_output == "No executor configured"
                assert executions[0].completed_at is not None
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_failed_execution_persists_error(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        manager = AgentRuntimeManager()
        handler = ExecutionHandler(FailingExecutor())
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                agent = await create_agent(session, name="failing")
                await start_agent(session, agent.id, manager)

                result = await handler.execute(session, agent.id, "bad task")
                fetched = await get_execution(session, result.id)

            assert fetched is not None
            assert fetched.status == ExecutionStatus.FAILED.value
            assert fetched.task_output == "executor boom"
            assert fetched.completed_at is not None
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_cancelled_execution_marked_cancelled_and_reraised(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        manager = AgentRuntimeManager()
        handler = ExecutionHandler(CancellingExecutor())
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                agent = await create_agent(session, name="cancelling")
                await start_agent(session, agent.id, manager)

                with pytest.raises(asyncio.CancelledError):
                    await handler.execute(session, agent.id, "cancel me")

                executions = await list_executions_by_agent(session, agent.id)
                assert len(executions) == 1
                assert executions[0].status == ExecutionStatus.CANCELLED.value
                assert executions[0].completed_at is not None
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_handler_direct_agent_state_errors(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        manager = AgentRuntimeManager()
        handler = ExecutionHandler(FakeExecutor())
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                with pytest.raises(AgentNotFoundError):
                    await handler.execute(session, 999, "missing")

                agent = await create_agent(session, name="stateful")
                await start_agent(session, agent.id, manager)
                await pause_agent(session, agent.id, manager)
                with pytest.raises(AgentNotRunningError):
                    await handler.execute(session, agent.id, "paused")

                await stop_agent(session, agent.id, manager)
                with pytest.raises(AgentNotRunningError):
                    await handler.execute(session, agent.id, "stopped")
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_no_executor_endpoint_returns_503(
    api_env: tuple[TestClient, AgentRuntimeManager],
) -> None:
    client, _ = api_env
    main.app.dependency_overrides[get_execution_handler] = lambda: ExecutionHandler(
        executor=None
    )
    agent_id = client.post("/agents", json={"name": "unconfigured"}).json()["id"]
    client.post(f"/agents/{agent_id}/start")

    resp = client.post(f"/agents/{agent_id}/execute", json={"task_input": "task"})
    assert resp.status_code == 503
    executions = client.get(f"/agents/{agent_id}/executions").json()
    assert len(executions) == 1
    assert executions[0]["status"] == ExecutionStatus.FAILED.value
