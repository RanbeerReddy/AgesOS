import asyncio
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos import main
from aegisos.database.session import create_db_engine, get_session, init_db
from aegisos.recovery.engine import get_recovery_session_factory
from aegisos.scheduler.domain.exceptions import QueueFullError
from aegisos.scheduler.domain.models import Task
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


def test_submit_task_minimal_defaults(client: TestClient) -> None:
    resp = client.post("/scheduler/tasks", json={"agent_id": 1, "name": "daily-sync"})
    assert resp.status_code == 201
    body = resp.json()
    uuid.UUID(body["id"])
    assert body["agent_id"] == 1
    assert body["execution_id"] is None
    assert body["name"] == "daily-sync"
    assert body["priority"] == 2
    assert body["algorithm"] == "FIFO"
    assert body["status"] == "PENDING"
    assert body["payload"] == {}
    assert body["created_at"] is not None


def test_submit_task_all_fields(client: TestClient) -> None:
    payload = {
        "agent_id": 2,
        "execution_id": 10,
        "name": "urgent-job",
        "priority": 0,
        "algorithm": "PRIORITY",
        "payload": {"k": "v"},
    }
    resp = client.post("/scheduler/tasks", json=payload)
    assert resp.status_code == 201
    body = resp.json()
    assert body["agent_id"] == 2
    assert body["execution_id"] == 10
    assert body["name"] == "urgent-job"
    assert body["priority"] == 0
    assert body["algorithm"] == "PRIORITY"
    assert body["status"] == "PENDING"
    assert body["payload"] == {"k": "v"}


def test_submit_task_validation_errors(client: TestClient) -> None:
    assert client.post("/scheduler/tasks", json={}).status_code == 422
    assert (
        client.post(
            "/scheduler/tasks", json={"agent_id": 0, "name": "bad-agent"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/scheduler/tasks", json={"agent_id": 1, "name": ""}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/scheduler/tasks",
            json={"agent_id": 1, "name": "bad-prio", "priority": 9},
        ).status_code
        == 422
    )


def test_submit_task_conflict_when_already_exists(client: TestClient) -> None:
    class DuplicateRepo(InMemoryTaskRepository):
        async def get(self, task_id: uuid.UUID) -> Task | None:
            return Task(id=task_id, agent_id=1, name="existing")

    main.app.dependency_overrides[get_repository] = lambda: DuplicateRepo()
    resp = client.post("/scheduler/tasks", json={"agent_id": 1, "name": "dup"})
    assert resp.status_code == 409
    assert "already exists" in resp.json()["detail"]


def test_submit_task_scheduler_error_returns_500(client: TestClient) -> None:
    # Records current behaviour waiting for a team decision (not confirmed correct behaviour).
    class FailingEngine(SchedulerEngine):
        async def enqueue(self, task: Task) -> None:
            raise QueueFullError(capacity=10)

    main.app.dependency_overrides[get_engine] = lambda: FailingEngine()
    resp = client.post("/scheduler/tasks", json={"agent_id": 1, "name": "overflow"})
    assert resp.status_code == 500
    assert "queue is full" in resp.json()["detail"].lower()


def test_get_existing_task(client: TestClient) -> None:
    agent = client.post("/agents", json={"name": "reader-agent"}).json()
    created = client.post(
        "/scheduler/tasks",
        json={"agent_id": agent["id"], "name": "read-me"},
    ).json()

    resp = client.get(f"/scheduler/tasks/{created['id']}")
    assert resp.status_code == 200
    assert resp.json() == created


def test_get_nonexistent_task_returns_404(client: TestClient) -> None:
    resp = client.get("/scheduler/tasks/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"].lower()


def test_get_task_malformed_uuid_returns_422(client: TestClient) -> None:
    resp = client.get("/scheduler/tasks/not-a-uuid")
    assert resp.status_code == 422


def test_cancel_nonexistent_task_returns_404(client: TestClient) -> None:
    resp = client.delete("/scheduler/tasks/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"].lower()


def test_submit_task_with_nonexistent_agent_id(client: TestClient) -> None:
    # Records current behaviour waiting for a team decision (not confirmed correct behaviour):
    # POST /scheduler/tasks does not validate agent_id against the DB.
    resp = client.post(
        "/scheduler/tasks",
        json={"agent_id": 999999, "name": "ghost-agent-task"},
    )
    assert resp.status_code == 201
    assert resp.json()["agent_id"] == 999999
    assert resp.json()["status"] == "PENDING"


def test_submit_task_invalid_algorithm_returns_422(client: TestClient) -> None:
    resp = client.post(
        "/scheduler/tasks",
        json={"agent_id": 1, "name": "bad-algo", "algorithm": "INVALID"},
    )
    assert resp.status_code == 422


def test_cancel_task_twice_is_idempotent(client: TestClient) -> None:
    agent = client.post("/agents", json={"name": "cancel-agent"}).json()
    created = client.post(
        "/scheduler/tasks",
        json={"agent_id": agent["id"], "name": "cancel-twice"},
    ).json()

    first = client.delete(f"/scheduler/tasks/{created['id']}")
    assert first.status_code == 200
    assert first.json()["status"] == "CANCELLED"

    second = client.delete(f"/scheduler/tasks/{created['id']}")
    assert second.status_code == 200
    assert second.json()["status"] == "CANCELLED"
