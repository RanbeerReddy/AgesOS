import asyncio
import copy
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from aegisos.api import routes
from aegisos.checkpoint.manager import (
    CHECKPOINT_SCHEMA_VERSION,
    load_latest_checkpoint,
    save_checkpoint,
    validate_checkpoint_state,
)
from aegisos.database.models import AuditLog, Checkpoint, Execution, ExecutionStatus
from aegisos.database.operations import create_agent, create_execution, get_execution
from aegisos.database.session import create_db_engine, init_db
from aegisos.llm.provider import LLMResponse, ToolCall
from aegisos.main import app
from aegisos.recovery.engine import (
    RecoveryConflictError,
    RecoveryEngine,
    get_recovery_engine,
    get_recovery_executor,
    get_recovery_session_factory,
)
from aegisos.runtime.execution import ExecutionHandler
from aegisos.runtime.lifecycle import pause_agent, start_agent
from aegisos.runtime.manager import AgentRuntimeManager
from aegisos.runtime.react import ReActExecutor
from aegisos.security.policy import PolicyEngine
from aegisos.tools.registry import EffectClass, RiskLevel, ToolDefinition, ToolRegistry


class FakeLLMProvider:
    def __init__(self, responses: list[Any], delay: float = 0.0) -> None:
        self._responses = list(responses)
        self._delay = delay
        self.calls: list[tuple[list[dict[str, Any]], list[dict[str, Any]] | None]] = []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self.calls.append((copy.deepcopy(messages), copy.deepcopy(tools)))
        if self._delay:
            await asyncio.sleep(self._delay)
        item = self._responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class NumArgs(BaseModel):
    x: int


def _state(
    messages: list[dict[str, Any]] | None = None,
    iterations: int = 0,
    last_step: str = "initialized",
    deadline: float | None = None,
    pending: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": CHECKPOINT_SCHEMA_VERSION,
        "messages": messages or [{"role": "user", "content": "hi"}],
        "iterations_completed": iterations,
        "last_step": last_step,
        "deadline_epoch": time.time() + 60 if deadline is None else deadline,
        "last_tool_call": None,
        "pending_operation": pending,
    }


def test_checkpoint_save_load_latest_reopen_and_validation(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'cp.db'}"

    async def run() -> None:
        eng1 = create_db_engine(db_url)
        sf1 = async_sessionmaker(eng1, expire_on_commit=False)
        try:
            await init_db(eng1)
            async with sf1() as session:
                agent = await create_agent(session, name="a")
                ex = await create_execution(session, agent.id, "task")
            await save_checkpoint(sf1, ex.id, 1, _state(iterations=1, last_step="s1"))
            await save_checkpoint(sf1, ex.id, 2, _state(iterations=2, last_step="s2a"))
            await save_checkpoint(sf1, ex.id, 2, _state(iterations=2, last_step="s2b"))
            with pytest.raises(ValueError):
                await save_checkpoint(sf1, ex.id, 3, {"schema_version": 99})
            with pytest.raises(TypeError):
                bad = _state()
                bad["messages"] = [{"bad": object()}]
                await save_checkpoint(sf1, ex.id, 3, bad)
            exec_id = ex.id
        finally:
            await eng1.dispose()

        # Reopen database and verify deterministic latest selection
        eng2 = create_db_engine(db_url)
        sf2 = async_sessionmaker(eng2, expire_on_commit=False)
        try:
            async with sf2() as session:
                latest = await load_latest_checkpoint(session, exec_id)
                assert latest is not None
                assert latest.step_number == 2
                assert latest.state["last_step"] == "s2b"
        finally:
            await eng2.dispose()

    asyncio.run(run())
    with pytest.raises(ValueError):
        validate_checkpoint_state({"schema_version": 1, "messages": "not-a-list"})


def test_crash_recovery_resumes_without_repeating_calculator(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'crash.db'}"
    calc_calls: list[int] = []

    def calc_handler(args: NumArgs) -> str:
        calc_calls.append(args.x)
        return str(args.x * 5)

    calc_tool = ToolDefinition(
        name="calculator",
        description="Multiply by 5",
        args_schema=NumArgs,
        handler=calc_handler,
        risk_level=RiskLevel.READ,
        effect_class=EffectClass.PURE,
    )

    async def run() -> None:
        # Process 1: executes calculator, saves checkpoint, then crashes before final answer
        eng1 = create_db_engine(db_url)
        sf1 = async_sessionmaker(eng1, expire_on_commit=False)
        manager1 = AgentRuntimeManager()
        try:
            await init_db(eng1)
            async with sf1() as session:
                agent = await create_agent(session, name="crash-agent")
                await start_agent(session, agent.id, manager1)
                policy = PolicyEngine({str(agent.id): {"calculator": "ALLOW"}})
                registry1 = ToolRegistry(policy_engine=policy, audit_session_factory=sf1)
                registry1.register(calc_tool)
                provider1 = FakeLLMProvider(
                    [
                        LLMResponse(
                            tool_call=ToolCall(name="calculator", arguments={"x": 12})
                        ),
                        asyncio.CancelledError(),
                    ]
                )
                handler = ExecutionHandler(
                    ReActExecutor(
                        provider=provider1,
                        tool_executor=registry1,
                        checkpoint_session_factory=sf1,
                    )
                )
                with pytest.raises(asyncio.CancelledError):
                    await handler.execute(session, agent.id, "Calculate 12 * 5")

                ex_rows = list((await session.execute(select(Execution))).scalars().all())
                assert len(ex_rows) == 1
                exec_id = ex_rows[0].id
                agent_id = agent.id
                # Simulate interrupted process leaving execution in RUNNING status
                ex_rows[0].status = ExecutionStatus.RUNNING.value
                await session.commit()
        finally:
            await eng1.dispose()

        assert calc_calls == [12]

        # Process 2: recreate runtime against same DB and recover
        eng2 = create_db_engine(db_url)
        sf2 = async_sessionmaker(eng2, expire_on_commit=False)
        try:
            policy = PolicyEngine({str(agent_id): {"calculator": "ALLOW"}})
            registry2 = ToolRegistry(policy_engine=policy, audit_session_factory=sf2)
            registry2.register(calc_tool)
            provider2 = FakeLLMProvider([LLMResponse(content="The result is 60.")])
            executor2 = ReActExecutor(
                provider=provider2,
                tool_executor=registry2,
                checkpoint_session_factory=sf2,
            )
            recovered, restored_step = await RecoveryEngine().recover(
                sf2, exec_id, executor2
            )
            assert recovered.id == exec_id
            assert recovered.status == ExecutionStatus.COMPLETED.value
            assert recovered.task_output == "The result is 60."
            assert restored_step == 1
            assert calc_calls == [12]  # calculator was NOT repeated
            assert provider2.calls[0][0][-1] == {"role": "tool", "content": "60"}
            # Capability filtering exposes only allowed tools
            assert [t["function"]["name"] for t in (provider2.calls[0][1] or [])] == [
                "calculator"
            ]
        finally:
            await eng2.dispose()

    asyncio.run(run())


def test_uncertain_non_idempotent_operation_blocks_recovery(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'side_effect.db'}"
    side_effect_calls: list[int] = []

    def side_effect(args: NumArgs) -> str:
        side_effect_calls.append(args.x)
        raise asyncio.CancelledError()  # crash after intent before outcome

    tool = ToolDefinition(
        name="execute_python",
        description="Non-idempotent",
        args_schema=NumArgs,
        handler=side_effect,
        risk_level=RiskLevel.EXEC,
        effect_class=EffectClass.NON_IDEMPOTENT,
    )

    async def run() -> None:
        eng = create_db_engine(db_url)
        sf = async_sessionmaker(eng, expire_on_commit=False)
        manager = AgentRuntimeManager()
        try:
            await init_db(eng)
            async with sf() as session:
                agent = await create_agent(session, name="side-agent")
                await start_agent(session, agent.id, manager)

                async def approve(req: Any) -> bool:
                    return True

                policy = PolicyEngine({str(agent.id): {"execute_python": "ALLOW"}})
                registry = ToolRegistry(
                    policy_engine=policy,
                    approval_callback=approve,
                    audit_session_factory=sf,
                )
                registry.register(tool)
                provider = FakeLLMProvider(
                    [
                        LLMResponse(
                            tool_call=ToolCall(name="execute_python", arguments={"x": 1})
                        )
                    ]
                )
                handler = ExecutionHandler(
                    ReActExecutor(
                        provider=provider,
                        tool_executor=registry,
                        checkpoint_session_factory=sf,
                    )
                )
                with pytest.raises(asyncio.CancelledError):
                    await handler.execute(session, agent.id, "run once")

                ex_row = (await session.execute(select(Execution))).scalar_one()
                ex_row.status = ExecutionStatus.RUNNING.value
                await session.commit()
                exec_id = ex_row.id

            assert side_effect_calls == [1]

            with pytest.raises(RecoveryConflictError, match="Manual resolution required"):
                await RecoveryEngine().recover(
                    sf,
                    exec_id,
                    ReActExecutor(provider=FakeLLMProvider([]), tool_executor=registry),
                )
            assert side_effect_calls == [1]  # NOT re-executed
        finally:
            await eng.dispose()

    asyncio.run(run())


def test_recovery_guards_limits_auth_and_concurrency(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'guards.db'}"

    async def run() -> None:
        eng = create_db_engine(db_url)
        sf = async_sessionmaker(eng, expire_on_commit=False)
        manager = AgentRuntimeManager()
        try:
            await init_db(eng)
            async with sf() as session:
                agent = await create_agent(session, name="g")
                await start_agent(session, agent.id, manager)
                done_ex = await create_execution(session, agent.id, "done")
                done_ex.status = ExecutionStatus.COMPLETED.value
                cancel_ex = await create_execution(session, agent.id, "cancel")
                cancel_ex.status = ExecutionStatus.CANCELLED.value
                lim_ex = await create_execution(session, agent.id, "lim")
                lim_ex.status = ExecutionStatus.RUNNING.value
                exp_ex = await create_execution(session, agent.id, "exp")
                exp_ex.status = ExecutionStatus.RUNNING.value
                auth_ex = await create_execution(session, agent.id, "auth")
                auth_ex.status = ExecutionStatus.RUNNING.value
                conc_ex = await create_execution(session, agent.id, "conc")
                conc_ex.status = ExecutionStatus.RUNNING.value
                await session.commit()
                agent_id = agent.id

            rec = RecoveryEngine()
            dummy_exec = ReActExecutor(provider=FakeLLMProvider([]))

            # Completed / cancelled cannot recover
            with pytest.raises(RecoveryConflictError):
                await rec.recover(sf, done_ex.id, dummy_exec)
            with pytest.raises(RecoveryConflictError):
                await rec.recover(sf, cancel_ex.id, dummy_exec)

            # Iteration limit preserved
            await save_checkpoint(sf, lim_ex.id, 2, _state(iterations=2))
            lim_res, _ = await rec.recover(
                sf,
                lim_ex.id,
                ReActExecutor(provider=FakeLLMProvider([]), max_iterations=2),
            )
            assert lim_res.status == ExecutionStatus.FAILED.value
            assert "maximum reasoning iterations" in (lim_res.task_output or "")

            # Expired deadline preserved
            await save_checkpoint(
                sf, exp_ex.id, 1, _state(deadline=time.time() - 10)
            )
            exp_res, _ = await rec.recover(sf, exp_ex.id, dummy_exec)
            assert exp_res.status == ExecutionStatus.FAILED.value
            assert "timed out" in (exp_res.task_output or "")

            # Recovery still enforces authorization (revoked permission -> DENY)
            spy_called: list[int] = []
            revoked_reg = ToolRegistry(policy_engine=PolicyEngine({}), audit_session_factory=sf)
            revoked_reg.register(
                ToolDefinition(
                    name="calculator",
                    description="c",
                    args_schema=NumArgs,
                    handler=lambda a: (spy_called.append(a.x), "99")[1],
                    risk_level=RiskLevel.READ,
                    effect_class=EffectClass.PURE,
                )
            )
            await save_checkpoint(sf, auth_ex.id, 0, _state())
            auth_provider = FakeLLMProvider(
                [
                    LLMResponse(tool_call=ToolCall(name="calculator", arguments={"x": 1})),
                    LLMResponse(content="denied"),
                ]
            )
            auth_res, _ = await rec.recover(
                sf,
                auth_ex.id,
                ReActExecutor(
                    provider=auth_provider,
                    tool_executor=revoked_reg,
                    checkpoint_session_factory=sf,
                ),
            )
            assert auth_res.status == ExecutionStatus.COMPLETED.value
            assert spy_called == []
            assert "Permission denied" in auth_provider.calls[1][0][-1]["content"]
            async with sf() as session:
                logs = list((await session.execute(select(AuditLog))).scalars().all())
                assert any(l.execution_id == auth_ex.id and l.decision == "DENY" for l in logs)

            # Concurrent recovery prevention
            await save_checkpoint(sf, conc_ex.id, 0, _state())
            slow_exec = ReActExecutor(
                provider=FakeLLMProvider([LLMResponse(content="ok")], delay=0.1)
            )
            results = await asyncio.gather(
                rec.recover(sf, conc_ex.id, slow_exec),
                rec.recover(sf, conc_ex.id, slow_exec),
                return_exceptions=True,
            )
            assert sum(isinstance(r, RecoveryConflictError) for r in results) == 1
            assert sum(isinstance(r, tuple) for r in results) == 1

            # Paused agent cannot recover
            async with sf() as session:
                p_ex = await create_execution(session, agent_id, "p")
                p_ex.status = ExecutionStatus.RUNNING.value
                await session.commit()
                await save_checkpoint(sf, p_ex.id, 0, _state())
                await pause_agent(session, agent_id, manager)
            with pytest.raises(RecoveryConflictError, match="not running"):
                await rec.recover(sf, p_ex.id, dummy_exec)
        finally:
            await eng.dispose()

    asyncio.run(run())


def test_recovery_api_endpoint_statuses(tmp_path: Path) -> None:
    eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'api.db'}")
    sf = async_sessionmaker(eng, expire_on_commit=False)
    manager = AgentRuntimeManager()

    async def setup() -> tuple[int, int, int, int]:
        await init_db(eng)
        async with sf() as session:
            agent = await create_agent(session, name="api-agent")
            await start_agent(session, agent.id, manager)
            no_cp = await create_execution(session, agent.id, "no-cp")
            no_cp.status = ExecutionStatus.RUNNING.value
            bad_cp = await create_execution(session, agent.id, "bad-cp")
            bad_cp.status = ExecutionStatus.RUNNING.value
            pending_cp = await create_execution(session, agent.id, "pending")
            pending_cp.status = ExecutionStatus.RUNNING.value
            ok_cp = await create_execution(session, agent.id, "ok")
            ok_cp.status = ExecutionStatus.RUNNING.value
            await session.commit()
            session.add(
                Checkpoint(execution_id=bad_cp.id, step_number=0, state={"bad": True})
            )
            await session.commit()
        await save_checkpoint(
            sf,
            pending_cp.id,
            1,
            _state(
                pending={
                    "operation_id": "op-1",
                    "tool_name": "execute_python",
                    "effect_class": "NON_IDEMPOTENT",
                }
            ),
        )
        await save_checkpoint(sf, ok_cp.id, 1, _state(iterations=1))
        return no_cp.id, bad_cp.id, pending_cp.id, ok_cp.id

    no_cp_id, bad_cp_id, pending_id, ok_id = asyncio.run(setup())
    rec = RecoveryEngine()
    app.dependency_overrides[get_recovery_engine] = lambda: rec
    app.dependency_overrides[get_recovery_session_factory] = lambda: sf
    app.dependency_overrides[get_recovery_executor] = lambda: ReActExecutor(
        provider=FakeLLMProvider([LLMResponse(content="recovered")]),
        checkpoint_session_factory=sf,
    )
    try:
        client = TestClient(app)
        assert client.post("/executions/999/recover").status_code == 404
        assert client.post(f"/executions/{no_cp_id}/recover").status_code == 404
        assert client.post(f"/executions/{bad_cp_id}/recover").status_code == 422
        conflict = client.post(f"/executions/{pending_id}/recover")
        assert conflict.status_code == 409
        assert "Manual resolution required" in conflict.json()["detail"]

        ok = client.post(f"/executions/{ok_id}/recover")
        assert ok.status_code == 200
        assert ok.json() == {
            "execution_id": ok_id,
            "status": "completed",
            "restored_step": 1,
        }
    finally:
        app.dependency_overrides.clear()
        asyncio.run(eng.dispose())
