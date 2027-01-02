import asyncio
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos import main
from aegisos.checkpoint.manager import CHECKPOINT_SCHEMA_VERSION, save_checkpoint
from aegisos.config import settings
from aegisos.database.models import Checkpoint, ExecutionStatus
from aegisos.database.operations import create_agent, create_execution, get_agent, get_execution
from aegisos.database.session import create_db_engine, get_session, init_db
from aegisos.llm.provider import LLMResponse
from aegisos.recovery.engine import (
    RecoveryEngine,
    get_recovery_engine,
    get_recovery_executor,
    get_recovery_session_factory,
)
from aegisos.runtime.execution import ExecutionHandler, get_execution_handler
from aegisos.runtime.lifecycle import start_agent
from aegisos.runtime.manager import runtime_manager
from aegisos.runtime.react import ReActExecutor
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
from aegisos.security.policy import ApprovalRequest, approval_manager, init_operator_token


@pytest.fixture
def api_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, async_sessionmaker[AsyncSession], InMemoryTaskRepository]]:
    test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'api_routes.db'}")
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
            yield test_client, session_factory, scheduler_repo
    finally:
        main.app.dependency_overrides.clear()
        asyncio.run(test_engine.dispose())


def test_api01_operator_auth_rejects_missing_and_wrong_tokens_without_changing_db(
    api_env: tuple[TestClient, async_sessionmaker[AsyncSession], InMemoryTaskRepository],
    tmp_path: Path,
) -> None:
    client, sf, _ = api_env
    token = init_operator_token(token_path=str(tmp_path / "op_tok"))
    orig_token = settings.operator_token
    settings.operator_token = token
    approval_manager._items.clear()

    async def setup_data() -> tuple[int, str]:
        async with sf() as s:
            agent = await create_agent(s, name="auth-agent")
            ex = await create_execution(s, agent.id, "resolve-me")
            ex.status = ExecutionStatus.RUNNING.value
            await s.commit()
            exec_id = ex.id

        await save_checkpoint(
            sf,
            exec_id,
            1,
            {
                "schema_version": CHECKPOINT_SCHEMA_VERSION,
                "messages": [{"role": "user", "content": "hi"}],
                "iterations_completed": 1,
                "last_step": "intent_persisted",
                "deadline_epoch": 9999999999.0,
                "pending_operation": {
                    "operation_id": "op-auth",
                    "tool_name": "execute_python",
                    "effect_class": "NON_IDEMPOTENT",
                },
            },
        )
        return exec_id, "req-auth-1"

    exec_id, _ = asyncio.run(setup_data())

    async def _hold_approval() -> None:
        wait_task = asyncio.create_task(
            approval_manager.request_approval(
                ApprovalRequest(
                    agent_id=1,
                    execution_id=exec_id,
                    tool_name="execute_python",
                    risk_level="EXEC",
                    arguments={"code": "print(1)"},
                )
            )
        )
        await asyncio.sleep(0)
        pending = approval_manager.list_pending()
        assert len(pending) == 1
        req_id = str(pending[0]["request_id"])

        try:
            assert client.post(f"/approvals/{req_id}/reject").status_code == 403
            assert (
                client.post(
                    f"/approvals/{req_id}/reject",
                    headers={"X-Operator-Token": "wrong-token"},
                ).status_code
                == 403
            )
            # Still pending after 403s
            listed = client.get("/approvals", headers={"X-Operator-Token": token})
            assert listed.status_code == 200
            assert len(listed.json()) == 1
        finally:
            approval_manager.resolve(req_id, False)
            await asyncio.wait_for(wait_task, timeout=2.0)

    try:
        asyncio.run(_hold_approval())

        assert (
            client.post(
                f"/executions/{exec_id}/resolve", json={"action": "abort"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/executions/{exec_id}/resolve",
                headers={"X-Operator-Token": "wrong-token"},
                json={"action": "abort"},
            ).status_code
            == 403
        )

        async def _verify_unchanged() -> None:
            async with sf() as s:
                row = await get_execution(s, exec_id)
                assert row is not None
                assert row.status == ExecutionStatus.RUNNING.value

        asyncio.run(_verify_unchanged())
    finally:
        settings.operator_token = orig_token
        approval_manager._items.clear()


def test_api02_delete_paused_agent_rejected_then_stopped_deleted(
    api_env: tuple[TestClient, async_sessionmaker[AsyncSession], InMemoryTaskRepository],
) -> None:
    client, sf, _ = api_env
    agent = client.post("/agents", json={"name": "paused-del"}).json()
    agent_id = agent["id"]

    assert client.post(f"/agents/{agent_id}/start").status_code == 200
    assert client.post(f"/agents/{agent_id}/pause").status_code == 200

    conflict = client.delete(f"/agents/{agent_id}")
    assert conflict.status_code == 409

    async def _verify_still_paused() -> None:
        async with sf() as s:
            row = await get_agent(s, agent_id)
            assert row is not None
            assert row.status == "paused"

    asyncio.run(_verify_still_paused())

    assert client.post(f"/agents/{agent_id}/stop").status_code == 200
    assert client.delete(f"/agents/{agent_id}").status_code == 204
    assert client.get(f"/agents/{agent_id}").status_code == 404


def test_api03_cancel_queued_execution_cancels_scheduler_task_and_rejects_second_cancel(
    api_env: tuple[TestClient, async_sessionmaker[AsyncSession], InMemoryTaskRepository],
) -> None:
    client, sf, repo = api_env
    agent = client.post("/agents", json={"name": "cancel-q-agent"}).json()
    ex = client.post(
        f"/agents/{agent['id']}/executions",
        json={"task_input": "queued-work", "priority": 1},
    ).json()
    exec_id = ex["id"]

    cancel_resp = client.post(f"/executions/{exec_id}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"

    async def _verify_task_cancelled() -> None:
        tasks = await repo.list_all()
        assert len(tasks) == 1
        assert tasks[0].execution_id == exec_id
        assert tasks[0].status.value == "CANCELLED"

    asyncio.run(_verify_task_cancelled())

    events = client.get(f"/executions/{exec_id}/events")
    assert events.status_code == 200
    assert any(ev["event_type"] == "EXECUTION_CANCELLED" for ev in events.json())

    # Cannot cancel the same execution twice
    second_cancel = client.post(f"/executions/{exec_id}/cancel")
    assert second_cancel.status_code == 409

    async def _verify_still_cancelled() -> None:
        async with sf() as s:
            row = await get_execution(s, exec_id)
            assert row is not None
            assert row.status == ExecutionStatus.CANCELLED.value

    asyncio.run(_verify_still_cancelled())


def test_api04_invalid_inputs_return_422(
    api_env: tuple[TestClient, async_sessionmaker[AsyncSession], InMemoryTaskRepository],
    tmp_path: Path,
) -> None:
    client, _, _ = api_env
    agent = client.post("/agents", json={"name": "val-agent"}).json()

    assert (
        client.post(
            f"/agents/{agent['id']}/executions",
            json={"task_input": "bad", "priority": -1},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/agents/{agent['id']}/executions",
            json={"task_input": "bad", "priority": 4},
        ).status_code
        == 422
    )

    assert client.get("/executions?limit=0").status_code == 422
    assert client.get("/executions?limit=201").status_code == 422
    assert client.get("/executions?offset=-1").status_code == 422
    assert client.get("/executions?agent_id=0").status_code == 422

    assert client.get("/system/audit?limit=0").status_code == 422
    assert client.get("/system/audit?offset=-1").status_code == 422

    token = init_operator_token(token_path=str(tmp_path / "val_tok"))
    orig_token = settings.operator_token
    settings.operator_token = token
    try:
        assert (
            client.post(
                "/executions/1/resolve",
                headers={"X-Operator-Token": token},
                json={"action": "invalid"},
            ).status_code
            == 422
        )
    finally:
        settings.operator_token = orig_token


def test_api05_missing_items_return_404(
    api_env: tuple[TestClient, async_sessionmaker[AsyncSession], InMemoryTaskRepository],
    tmp_path: Path,
) -> None:
    client, sf, _ = api_env

    class _FakeProvider:
        async def chat(self, messages: Any, tools: Any = None) -> LLMResponse:
            return LLMResponse(content="ok")

    fake_exec = ReActExecutor(provider=_FakeProvider(), checkpoint_session_factory=sf)
    main.app.dependency_overrides[get_execution_handler] = lambda: ExecutionHandler(
        executor=fake_exec, session_factory=sf
    )
    main.app.dependency_overrides[get_recovery_engine] = lambda: RecoveryEngine()
    main.app.dependency_overrides[get_recovery_executor] = lambda: fake_exec

    token = init_operator_token(token_path=str(tmp_path / "m404_tok"))
    orig_token = settings.operator_token
    settings.operator_token = token

    try:
        agent = client.post("/agents", json={"name": "no-cp-agent"}).json()
        no_cp_ex = client.post(
            f"/agents/{agent['id']}/executions", json={"task_input": "no-cp"}
        ).json()

        assert client.get("/executions/99999/events").status_code == 404
        assert (
            client.post(
                "/agents/99999/execute", json={"task_input": "hi"}
            ).status_code
            == 404
        )
        assert client.post("/executions/99999/cancel").status_code == 404

        hdrs = {"X-Operator-Token": token}
        assert (
            client.post("/approvals/missing-id/approve", headers=hdrs).status_code
            == 404
        )
        assert (
            client.post("/approvals/missing-id/reject", headers=hdrs).status_code
            == 404
        )
        assert (
            client.post(
                "/executions/99999/resolve",
                headers=hdrs,
                json={"action": "abort"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/executions/{no_cp_ex['id']}/resolve",
                headers=hdrs,
                json={"action": "abort"},
            ).status_code
            == 404
        )
    finally:
        settings.operator_token = orig_token


def test_api06_wrong_state_and_corrupt_checkpoint_errors(
    api_env: tuple[TestClient, async_sessionmaker[AsyncSession], InMemoryTaskRepository],
    tmp_path: Path,
) -> None:
    client, sf, _ = api_env

    class _FakeProvider:
        async def chat(self, messages: Any, tools: Any = None) -> LLMResponse:
            return LLMResponse(content="direct-ok")

    fake_exec = ReActExecutor(provider=_FakeProvider(), checkpoint_session_factory=sf)
    main.app.dependency_overrides[get_execution_handler] = lambda: ExecutionHandler(
        executor=fake_exec, session_factory=sf
    )
    main.app.dependency_overrides[get_recovery_engine] = lambda: RecoveryEngine()
    main.app.dependency_overrides[get_recovery_executor] = lambda: fake_exec

    token = init_operator_token(token_path=str(tmp_path / "wstate_tok"))
    orig_token = settings.operator_token
    settings.operator_token = token

    try:
        agent = client.post("/agents", json={"name": "state-agent"}).json()
        agent_id = agent["id"]

        # Created agent cannot execute directly
        assert (
            client.post(
                f"/agents/{agent_id}/execute", json={"task_input": "nope"}
            ).status_code
            == 409
        )
        assert client.get(f"/agents/{agent_id}/executions").json() == []

        # Start agent -> execute succeeds
        assert client.post(f"/agents/{agent_id}/start").status_code == 200
        ok_resp = client.post(
            f"/agents/{agent_id}/execute", json={"task_input": "run"}
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["task_output"] == "direct-ok"

        # Paused agent cannot execute directly
        assert client.post(f"/agents/{agent_id}/pause").status_code == 200
        assert (
            client.post(
                f"/agents/{agent_id}/execute", json={"task_input": "nope-paused"}
            ).status_code
            == 409
        )

        # Corrupt checkpoint -> resolve returns 422 and leaves execution RUNNING
        async def _setup_bad_cp() -> int:
            async with sf() as s:
                ex = await create_execution(s, agent_id, "bad-cp-resolve")
                ex.status = ExecutionStatus.RUNNING.value
                await s.commit()
                s.add(
                    Checkpoint(
                        execution_id=ex.id,
                        step_number=0,
                        state={"schema_version": 99},
                    )
                )
                await s.commit()
                return ex.id

        bad_cp_id = asyncio.run(_setup_bad_cp())
        bad_resp = client.post(
            f"/executions/{bad_cp_id}/resolve",
            headers={"X-Operator-Token": token},
            json={"action": "abort"},
        )
        assert bad_resp.status_code == 422

        async def _verify_still_running() -> None:
            async with sf() as s:
                row = await get_execution(s, bad_cp_id)
                assert row is not None
                assert row.status == ExecutionStatus.RUNNING.value

        asyncio.run(_verify_still_running())
    finally:
        settings.operator_token = orig_token
