import asyncio
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos import main
from aegisos.database.session import create_db_engine, get_session, init_db
from aegisos.recovery.engine import get_recovery_session_factory
from aegisos.scheduler.infrastructure.engine import SchedulerEngine
from aegisos.scheduler.infrastructure.metrics import create_metrics
from aegisos.scheduler.infrastructure.publisher import NoOpEventPublisher
from aegisos.scheduler.infrastructure.repository import InMemoryTaskRepository
from aegisos.scheduler.presentation.router import (
    get_engine,
    get_metrics,
    get_publisher,
    get_repository,
)


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
    scheduler_repo = InMemoryTaskRepository()
    scheduler_engine = SchedulerEngine()
    scheduler_publisher = NoOpEventPublisher()
    scheduler_metrics = create_metrics()

    async def override_get_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    async def init_test_db() -> None:
        await init_db(test_engine)

    monkeypatch.setattr(main, "engine", test_engine)
    monkeypatch.setattr(main, "init_db", init_test_db)
    main.app.dependency_overrides[get_session] = override_get_session
    main.app.dependency_overrides[get_recovery_session_factory] = lambda: session_factory
    main.app.dependency_overrides[get_repository] = lambda: scheduler_repo
    main.app.dependency_overrides[get_engine] = lambda: scheduler_engine
    main.app.dependency_overrides[get_publisher] = lambda: scheduler_publisher
    main.app.dependency_overrides[get_metrics] = lambda: scheduler_metrics

    try:
        with TestClient(main.app) as test_client:
            yield test_client
    finally:
        main.app.dependency_overrides.clear()
        asyncio.run(test_engine.dispose())


def test_health_still_works(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_create_get_and_list_agents(client: TestClient) -> None:
    created_resp = client.post(
        "/agents", json={"name": "planner", "description": "Plans work"}
    )
    assert created_resp.status_code == 201
    created = created_resp.json()
    assert created["id"] >= 1
    assert created["name"] == "planner"
    assert created["description"] == "Plans work"
    assert created["status"] == "created"
    assert created["created_at"] is not None

    second_resp = client.post("/agents", json={"name": "worker"})
    assert second_resp.status_code == 201
    second = second_resp.json()
    assert second["description"] is None

    get_resp = client.get(f"/agents/{created['id']}")
    assert get_resp.status_code == 200
    assert get_resp.json() == created

    list_resp = client.get("/agents")
    assert list_resp.status_code == 200
    assert list_resp.json() == [created, second]


def test_create_get_and_list_executions_by_agent(client: TestClient) -> None:
    agent_a = client.post("/agents", json={"name": "agent-a"}).json()
    agent_b = client.post("/agents", json={"name": "agent-b"}).json()

    exec_1_resp = client.post(
        f"/agents/{agent_a['id']}/executions", json={"task_input": "task 1"}
    )
    assert exec_1_resp.status_code == 201
    exec_1 = exec_1_resp.json()
    assert exec_1["id"] >= 1
    assert exec_1["agent_id"] == agent_a["id"]
    assert exec_1["task_input"] == "task 1"
    assert exec_1["task_output"] is None
    assert exec_1["status"] == "queued"
    assert exec_1["created_at"] is not None
    assert exec_1["completed_at"] is None

    exec_2 = client.post(
        f"/agents/{agent_a['id']}/executions", json={"task_input": "task 2"}
    ).json()
    client.post(f"/agents/{agent_b['id']}/executions", json={"task_input": "other"})

    get_resp = client.get(f"/executions/{exec_1['id']}")
    assert get_resp.status_code == 200
    assert get_resp.json() == exec_1

    list_resp = client.get(f"/agents/{agent_a['id']}/executions")
    assert list_resp.status_code == 200
    assert list_resp.json() == [exec_1, exec_2]


def test_not_found_errors(client: TestClient) -> None:
    assert client.get("/agents/999").status_code == 404
    assert (
        client.post("/agents/999/executions", json={"task_input": "nope"}).status_code
        == 404
    )
    assert client.get("/agents/999/executions").status_code == 404
    assert client.get("/executions/999").status_code == 404


def test_validation_errors(client: TestClient) -> None:
    assert client.post("/agents", json={}).status_code == 422
    assert client.post("/agents", json={"name": ""}).status_code == 422
    assert client.get("/agents/not-an-int").status_code == 422

    agent = client.post("/agents", json={"name": "validator"}).json()
    assert (
        client.post(f"/agents/{agent['id']}/executions", json={}).status_code == 422
    )
    assert (
        client.post(
            f"/agents/{agent['id']}/executions", json={"task_input": ""}
        ).status_code
        == 422
    )
    assert client.get("/executions/not-an-int").status_code == 422


def test_execution_enqueues_linked_scheduler_task(client: TestClient) -> None:
    agent = client.post("/agents", json={"name": "scheduled-worker"}).json()
    execution = client.post(
        f"/agents/{agent['id']}/executions", json={"task_input": "run audit"}
    ).json()

    tasks_resp = client.get("/scheduler/tasks")
    assert tasks_resp.status_code == 200
    body = tasks_resp.json()
    assert body["total"] == 1
    task = body["tasks"][0]
    assert task["agent_id"] == agent["id"]
    assert task["execution_id"] == execution["id"]
    assert task["status"] == "PENDING"
    assert task["payload"] == {"task_input": "run audit", "memory_eligible": False}

    stats_resp = client.get("/scheduler/stats")
    assert stats_resp.status_code == 200
    assert stats_resp.json()["queue_depth"] == 1

    health_resp = client.get("/scheduler/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "healthy"
    assert health_resp.json()["pending_tasks"] == 1

    cancel_resp = client.delete(f"/scheduler/tasks/{task['id']}")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "CANCELLED"
    assert client.get("/scheduler/stats").json()["queue_depth"] == 0


def test_delete_agent_lifecycle_and_cascade(client: TestClient) -> None:
    assert client.delete("/agents/9999").status_code == 404

    agent = client.post("/agents", json={"name": "deletable"}).json()
    agent_id = agent["id"]

    # Running agent cannot be deleted until stopped.
    assert client.post(f"/agents/{agent_id}/start").status_code == 200
    conflict_resp = client.delete(f"/agents/{agent_id}")
    assert conflict_resp.status_code == 409

    # Create a linked execution, stop the agent, then delete it.
    ex_resp = client.post(
        f"/agents/{agent_id}/executions", json={"task_input": "before delete"}
    )
    assert ex_resp.status_code == 201
    ex_id = ex_resp.json()["id"]

    assert client.post(f"/agents/{agent_id}/stop").status_code == 200
    del_resp = client.delete(f"/agents/{agent_id}")
    assert del_resp.status_code == 204

    assert client.get(f"/agents/{agent_id}").status_code == 404
    assert client.get(f"/executions/{ex_id}").status_code == 404
