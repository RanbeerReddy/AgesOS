import asyncio
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos import main
from aegisos.database.database import create_db_engine, get_session, init_db


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    session_factory = async_sessionmaker(test_engine, expire_on_commit=False)

    async def override_get_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    async def init_test_db() -> None:
        await init_db(test_engine)

    monkeypatch.setattr(main, "engine", test_engine)
    monkeypatch.setattr(main, "init_db", init_test_db)
    main.app.dependency_overrides[get_session] = override_get_session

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
