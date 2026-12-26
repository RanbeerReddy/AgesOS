import asyncio
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from aegisos.checkpoint.manager import save_checkpoint
from aegisos.config import settings
from aegisos.database.models import Base, ExecutionStatus
from aegisos.database.operations import create_agent, create_execution, get_execution
from aegisos.database.session import get_session
from aegisos.llm.provider import LLMResponse, ToolCall
from aegisos.main import app
from aegisos.recovery.engine import (
    RecoveryEngine,
    get_recovery_engine,
    get_recovery_executor,
    get_recovery_session_factory,
)
from aegisos.runtime.execution import ExecutionHandler, get_execution_handler
from aegisos.runtime.lifecycle import start_agent
from aegisos.runtime.limits import resource_limiter
from aegisos.runtime.manager import runtime_manager
from aegisos.runtime.react import ReActExecutor
from aegisos.security.policy import (
    ApprovalConflictError,
    ApprovalManager,
    ApprovalRequest,
    PolicyEngine,
    approval_manager,
    init_operator_token,
)
from aegisos.tools.builtin import create_default_registry


class _FakeLLM:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)

    async def chat(
        self, messages: list[dict[str, object]], tools: list[dict[str, object]] | None = None
    ) -> LLMResponse:
        return self._responses.pop(0)


class _SlowExecutor:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = False

    async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
        self.started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return "done"


@pytest.mark.asyncio
async def test_executions_pagination_filters_and_audit_config(tmp_path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'b16_list.db'}"
    engine = create_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)

    async def _override_session():
        async with sf() as s:
            yield s

    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[get_recovery_session_factory] = lambda: sf

    try:
        async with sf() as s:
            a1 = await create_agent(s, "a1")
            a2 = await create_agent(s, "a2")
            e1 = await create_execution(s, a1.id, "t1")
            e2 = await create_execution(s, a1.id, "t2")
            e2.status = ExecutionStatus.COMPLETED.value
            e3 = await create_execution(s, a2.id, "t3")
            await s.commit()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get("/executions?limit=2&offset=0")
            assert r.status_code == 200
            data = r.json()
            assert data["total"] == 3
            assert [item["id"] for item in data["items"]] == [e3.id, e2.id]

            r_agent = await client.get(f"/executions?agent_id={a1.id}")
            assert r_agent.status_code == 200
            assert r_agent.json()["total"] == 2

            r_status = await client.get("/executions?status=completed")
            assert r_status.status_code == 200
            assert [item["id"] for item in r_status.json()["items"]] == [e2.id]

            r_audit = await client.get("/system/audit?limit=10&offset=0")
            assert r_audit.status_code == 200
            assert r_audit.json()["total"] == 0

            r_cfg = await client.get("/system/config")
            assert r_cfg.status_code == 200
            cfg = r_cfg.json()
            assert "max_runtimes" in cfg
            assert "operator_token" not in cfg
            assert "agent_tool_permissions" not in cfg
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_operator_auth_and_approval_workflow(tmp_path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'b16_auth.db'}"
    engine = create_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)

    token = init_operator_token(token_path=str(tmp_path / "tok"))
    orig_token = settings.operator_token
    settings.operator_token = token
    approval_manager._items.clear()

    async def _override_session():
        async with sf() as s:
            yield s

    app.dependency_overrides[get_session] = _override_session

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Unauthorized calls rejected
            assert (await client.get("/approvals")).status_code == 403
            assert (await client.get("/approvals", headers={"X-Operator-Token": "wrong"})).status_code == 403
            assert (await client.post("/approvals/deadbeef/approve")).status_code == 403

            # Pending request approved via API
            wait_task = asyncio.create_task(
                approval_manager.request_approval(
                    ApprovalRequest(
                        agent_id=1,
                        execution_id=1,
                        tool_name="execute_python",
                        risk_level="EXEC",
                        arguments={"code": "print(42)"},
                    )
                )
            )
            await asyncio.sleep(0.05)

            hdrs = {"X-Operator-Token": token}
            listed = await client.get("/approvals", headers=hdrs)
            assert listed.status_code == 200
            pending = listed.json()
            assert len(pending) == 1
            req_id = pending[0]["request_id"]
            assert pending[0]["arguments"] == {"code": "print(42)"}

            approved = await client.post(f"/approvals/{req_id}/approve", headers=hdrs)
            assert approved.status_code == 200
            assert approved.json()["status"] == "approved"
            assert await wait_task is True

            # Duplicate resolution rejected
            dup = await client.post(f"/approvals/{req_id}/reject", headers=hdrs)
            assert dup.status_code == 409

            # Expiry test
            short_mgr = ApprovalManager(ttl_seconds=0.05)
            res = await short_mgr.request_approval(
                ApprovalRequest(
                    agent_id=1,
                    execution_id=2,
                    tool_name="execute_python",
                    risk_level="EXEC",
                    arguments={"code": "print(1)"},
                )
            )
            assert res is False
            expired_id = next(iter(short_mgr._items))
            with pytest.raises(ApprovalConflictError):
                short_mgr.resolve(expired_id, True)
    finally:
        settings.operator_token = orig_token
        approval_manager._items.clear()
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_cancel_active_and_terminal_execution(tmp_path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'b16_cancel.db'}"
    engine = create_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)

    slow = _SlowExecutor()
    handler = ExecutionHandler(executor=slow, session_factory=sf)

    async def _override_session():
        async with sf() as s:
            yield s

    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[get_execution_handler] = lambda: handler
    app.dependency_overrides[get_recovery_session_factory] = lambda: sf

    try:
        async with sf() as s:
            agent = await create_agent(s, "runner")
            await start_agent(s, agent.id, runtime_manager)
            ex = await create_execution(s, agent.id, "long task")
            term = await create_execution(s, agent.id, "done task")
            term.status = ExecutionStatus.COMPLETED.value
            await s.commit()

        async def _run():
            async with sf() as s:
                try:
                    await handler.execute(s, agent.id, "long task", existing_execution_id=ex.id)
                except asyncio.CancelledError:
                    pass

        bg = asyncio.create_task(_run())
        await asyncio.wait_for(slow.started.wait(), timeout=2.0)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(f"/executions/{ex.id}/cancel")
            assert resp.status_code == 200
            assert resp.json()["status"] == "cancelled"

            term_resp = await client.post(f"/executions/{term.id}/cancel")
            assert term_resp.status_code == 409

        await bg
        assert slow.cancelled is True
        snap = resource_limiter.snapshot()
        assert snap["active_llm_calls"] == 0
        assert snap["active_tool_calls"] == 0
    finally:
        await runtime_manager.remove_runtime(agent.id)
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_manual_recovery_resolution_workflows(tmp_path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'b16_resolve.db'}"
    engine = create_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)

    token = init_operator_token(token_path=str(tmp_path / "tok2"))
    orig_token = settings.operator_token
    settings.operator_token = token
    rec = RecoveryEngine()

    async def _override_session():
        async with sf() as s:
            yield s

    registry = create_default_registry(
        policy_engine=PolicyEngine({"1": {"calculator": "ALLOW"}}),
        audit_session_factory=sf,
    )
    fake_llm = _FakeLLM([LLMResponse(content="Recovered answer")])
    fake_exec = ReActExecutor(
        provider=fake_llm,
        tool_executor=registry,
        checkpoint_session_factory=sf,
    )

    app.dependency_overrides[get_session] = _override_session
    app.dependency_overrides[get_recovery_engine] = lambda: rec
    app.dependency_overrides[get_recovery_session_factory] = lambda: sf
    app.dependency_overrides[get_recovery_executor] = lambda: fake_exec

    def _pending_state(op_id: str) -> dict[str, object]:
        return {
            "schema_version": 1,
            "messages": [{"role": "user", "content": "run side effect"}],
            "iterations_completed": 1,
            "last_step": "intent_persisted",
            "deadline_epoch": 9999999999.0,
            "pending_operation": {
                "operation_id": op_id,
                "tool_name": "execute_python",
                "effect_class": "NON_IDEMPOTENT",
            },
        }

    try:
        async with sf() as s:
            agent = await create_agent(s, "rec-agent")
            await start_agent(s, agent.id, runtime_manager)
            ex1 = await create_execution(s, agent.id, "task-confirm")
            ex1.status = ExecutionStatus.RUNNING.value
            ex2 = await create_execution(s, agent.id, "task-retry")
            ex2.status = ExecutionStatus.RUNNING.value
            ex3 = await create_execution(s, agent.id, "task-abort")
            ex3.status = ExecutionStatus.RUNNING.value
            await s.commit()

        await save_checkpoint(sf, ex1.id, 1, _pending_state("op-1"))
        await save_checkpoint(sf, ex2.id, 1, _pending_state("op-2"))
        await save_checkpoint(sf, ex3.id, 1, _pending_state("op-3"))

        hdrs = {"X-Operator-Token": token}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Unauthorized
            assert (
                await client.post(
                    f"/executions/{ex1.id}/resolve", json={"action": "abort"}
                )
            ).status_code == 403

            # Confirm completed
            r1 = await client.post(
                f"/executions/{ex1.id}/resolve",
                headers=hdrs,
                json={"action": "confirm_completed", "output": "Manual OK"},
            )
            assert r1.status_code == 200
            assert r1.json()["status"] == "completed"

            # Duplicate rejected
            r1_dup = await client.post(
                f"/executions/{ex1.id}/resolve",
                headers=hdrs,
                json={"action": "abort"},
            )
            assert r1_dup.status_code == 409

            # Retry requires acknowledge_uncertainty=True
            r2_bad = await client.post(
                f"/executions/{ex2.id}/resolve",
                headers=hdrs,
                json={"action": "authorize_retry", "acknowledge_uncertainty": False},
            )
            assert r2_bad.status_code == 409

            r2_ok = await client.post(
                f"/executions/{ex2.id}/resolve",
                headers=hdrs,
                json={"action": "authorize_retry", "acknowledge_uncertainty": True},
            )
            assert r2_ok.status_code == 200
            assert r2_ok.json()["status"] == "completed"

            # Abort
            r3 = await client.post(
                f"/executions/{ex3.id}/resolve",
                headers=hdrs,
                json={"action": "abort"},
            )
            assert r3.status_code == 200
            assert r3.json()["status"] == "cancelled"

        async with sf() as s:
            assert (await get_execution(s, ex1.id)).task_output == "Manual OK"
            assert (await get_execution(s, ex2.id)).task_output == "Recovered answer"
            assert (await get_execution(s, ex3.id)).status == ExecutionStatus.CANCELLED.value
    finally:
        await runtime_manager.remove_runtime(agent.id)
        settings.operator_token = orig_token
        app.dependency_overrides.clear()
        await engine.dispose()
