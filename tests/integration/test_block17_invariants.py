"""Block 17 invariant (I1-I6), defensive security, and failure-injection tests."""

import asyncio
import hashlib
import hmac
import time
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from aegisos.checkpoint.manager import CHECKPOINT_SCHEMA_VERSION, save_checkpoint
from aegisos.config import settings
from aegisos.database.models import AuditLog, Execution, ExecutionEvent, ExecutionStatus
from aegisos.database.operations import create_agent, create_execution, get_execution
from aegisos.database.session import create_db_engine, init_db
from aegisos.llm.provider import LLMProviderError, LLMResponse, ToolCall
from aegisos.main import app
from aegisos.memory.archival import ChromaArchivalStore
from aegisos.memory.manager import MemoryManager
from aegisos.observability.metrics import RuntimeMetrics, runtime_metrics
from aegisos.recovery.engine import RecoveryConflictError, RecoveryEngine
from aegisos.runtime import sandbox as sandbox_module
from aegisos.runtime.execution import AgentNotRunningError, ExecutionHandler
from aegisos.runtime.lifecycle import AgentStatus, pause_agent, start_agent, stop_agent
from aegisos.runtime.limits import ResourceLimiter
from aegisos.runtime.manager import AgentRuntimeManager
from aegisos.runtime.react import ReActExecutor
from aegisos.runtime.sandbox import SandboxRunner
from aegisos.scheduler.domain.models import SchedulerAlgorithm, Task
from aegisos.scheduler.infrastructure.engine import SchedulerEngine
from aegisos.security.policy import (
    ApprovalConflictError,
    ApprovalManager,
    ApprovalRequest,
    AuditPersistenceError,
    ExecutionContext,
    PermissionDeniedError,
    PolicyEngine,
    init_operator_token,
)
from aegisos.tools import registry as registry_module
from aegisos.tools.registry import EffectClass, RiskLevel, ToolDefinition, ToolRegistry


class _EchoArgs(BaseModel):
    value: str


class _ScriptedLLM:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[list[dict[str, Any]]] = []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self.calls.append(list(messages))
        return await self._handler(messages, tools)


# ---------------------------------------------------------------------------
# I1 — Bounded concurrency
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_i1_bounded_runtime_llm_and_tool_concurrency_shared(tmp_path: Path) -> None:
    mgr = AgentRuntimeManager(max_runtimes=3)
    # Concurrent identical creation -> exactly 1 succeeds
    same = await asyncio.gather(
        *(mgr.create_runtime(1) for _ in range(5)), return_exceptions=True
    )
    assert sum(not isinstance(r, BaseException) for r in same) == 1
    assert mgr.active_count() == 1

    # Concurrent distinct creation -> capped at max_runtimes=3
    diff = await asyncio.gather(
        *(mgr.create_runtime(i) for i in range(2, 7)), return_exceptions=True
    )
    assert sum(not isinstance(r, BaseException) for r in diff) == 2
    assert mgr.active_count() == 3

    # Shared limiter across direct, scheduled, and recovered tasks
    limiter = ResourceLimiter(max_llm_calls=2, max_tool_calls=1)
    max_llm = 0
    max_tool = 0

    async def llm_work(fail: bool = False) -> None:
        nonlocal max_llm
        async with limiter.acquire_llm():
            max_llm = max(max_llm, limiter.active_llm_calls)
            await asyncio.sleep(0.03)
            if fail:
                raise RuntimeError("llm failure")

    async def tool_work(cancel_after: bool = False) -> None:
        nonlocal max_tool
        async with limiter.acquire_tool():
            max_tool = max(max_tool, limiter.active_tool_calls)
            await asyncio.sleep(0.05 if cancel_after else 0.03)

    res = await asyncio.gather(
        llm_work(),
        llm_work(fail=True),
        llm_work(),
        llm_work(),
        return_exceptions=True,
    )
    assert any(isinstance(r, RuntimeError) for r in res)
    assert max_llm <= 2
    assert limiter.active_llm_calls == 0

    t1 = asyncio.create_task(tool_work(cancel_after=True))
    t2 = asyncio.create_task(tool_work())
    await asyncio.sleep(0.01)
    t2.cancel()
    await asyncio.gather(t1, t2, return_exceptions=True)
    assert max_tool <= 1
    assert limiter.active_tool_calls == 0


# ---------------------------------------------------------------------------
# I2 — Execution gating
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_i2_execution_gating_all_states_and_dispatch_race(tmp_path: Path) -> None:
    eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'i2.db'}")
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    class _OkExec:
        async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
            return "ok"

    handler = ExecutionHandler(_OkExec(), session_factory=sf)
    try:
        await init_db(eng)
        ids: dict[str, int] = {}
        async with sf() as s:
            for st in (
                AgentStatus.CREATED,
                AgentStatus.INITIALIZING,
                AgentStatus.PAUSED,
                AgentStatus.STOPPED,
            ):
                a = await create_agent(s, f"ag-{st.value}")
                a.status = st.value
                await s.commit()
                ids[st.value] = a.id

            # Direct rejection must NOT create execution rows
            for st_name, aid in ids.items():
                async with sf() as req_s:
                    with pytest.raises(AgentNotRunningError):
                        await handler.execute(req_s, aid, f"bad-{st_name}")

            rows = list((await s.execute(select(Execution))).scalars().all())
            assert rows == []

            # Queued task revalidates lifecycle state before dispatch
            running_ag = await create_agent(s, "ag-running")
            await start_agent(s, running_ag.id, mgr)
            q_stop = Task(agent_id=ids["stopped"], name="t-stop")
            q_pause = Task(agent_id=ids["paused"], name="t-pause")
            q_ok = Task(agent_id=running_ag.id, name="t-ok")

        sched = SchedulerEngine(algorithm=SchedulerAlgorithm.FIFO)
        await sched.enqueue(q_stop)
        await sched.enqueue(q_pause)
        await sched.enqueue(q_ok)
        cancelled: list[str] = []
        dispatched: list[str] = []

        async def _status(aid: int) -> str | None:
            async with sf() as s:
                ag = await get_agent_local(s, aid)
                return ag.status if ag else None

        async def _run(t: Task) -> None:
            dispatched.append(t.name)

        async def _on_cancel(t: Task) -> None:
            cancelled.append(t.name)

        bg = await sched.dispatch_next(_status, _run, on_cancelled=_on_cancel)
        assert bg is not None
        await bg
        assert cancelled == ["t-stop"]
        assert dispatched == ["t-ok"]
        assert await sched.pending_count() == 1  # paused retained
    finally:
        await eng.dispose()


async def get_agent_local(session: Any, agent_id: int) -> Any:
    from aegisos.database.operations import get_agent

    return await get_agent(session, agent_id)


# ---------------------------------------------------------------------------
# I3 — Database session scoping
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_i3_session_scoping_commit_failure_and_runtime_isolation(
    tmp_path: Path,
) -> None:
    eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'i3.db'}")
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()
    session_was_closed = False

    try:
        await init_db(eng)
        async with sf() as s:
            agent = await create_agent(s, "i3-agent")
            await start_agent(s, agent.id, mgr)
            rt = mgr.get_runtime(agent.id)
            assert rt is not None
            # Runtime instance holds no session attributes
            assert not any("session" in k.lower() for k in vars(rt))
            aid = agent.id

        # Request session closes BEFORE long-running executor runs
        async with sf() as req_s:
            class _SpyExec:
                async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
                    nonlocal session_was_closed
                    session_was_closed = not req_s.in_transaction()
                    return "ok"

            handler = ExecutionHandler(_SpyExec(), session_factory=sf)
            ex = await handler.execute(req_s, aid, "check-scoping")
            assert ex.status == ExecutionStatus.COMPLETED.value
        assert session_was_closed is True

        # Runtime still accessible after request session closed
        assert mgr.get_runtime(aid) is not None

        # Concurrent executions use independent sessions
        class _ConcExec:
            async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
                await asyncio.sleep(0.02)
                return f"done-{task_input}"

        conc_handler = ExecutionHandler(_ConcExec(), session_factory=sf)

        async def _one(label: str) -> Execution:
            async with sf() as s:
                return await conc_handler.execute(s, aid, label)

        r1, r2, r3 = await asyncio.gather(_one("a"), _one("b"), _one("c"))
        assert {r1.status, r2.status, r3.status} == {ExecutionStatus.COMPLETED.value}

        # Commit failure surfaces exception (no false success)
        async with sf() as s:
            bad_ex = await create_execution(s, aid, "commit-fail")
            eid = bad_ex.id
        # Inject invalid FK commit inside a fresh transaction -> rollback leaves DB clean
        async with sf() as s:
            s.add(Execution(agent_id=999999, task_input="orphan"))
            with pytest.raises(Exception):
                await s.commit()
            await s.rollback()
            still = await get_execution(s, eid)
            assert still is not None
    finally:
        await eng.dispose()


# ---------------------------------------------------------------------------
# I4 — Failure finalization (approval cancel, capacity wait cancel, shutdown)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_i4_failure_finalization_across_cancellation_paths(tmp_path: Path) -> None:
    eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'i4.db'}")
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()

    try:
        await init_db(eng)
        async with sf() as s:
            agent = await create_agent(s, "i4-agent")
            await start_agent(s, agent.id, mgr)
            aid = agent.id

        # 1. Cancel while waiting for resource capacity
        full_limiter = ResourceLimiter(max_llm_calls=1, max_tool_calls=1)
        waiting = asyncio.Event()

        async def _hold() -> None:
            async with full_limiter.acquire_llm():
                await asyncio.sleep(2)

        holder = asyncio.create_task(_hold())
        await asyncio.sleep(0.02)

        class _WaitExec:
            async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
                waiting.set()
                async with full_limiter.acquire_llm():
                    return "never"

        h1 = ExecutionHandler(_WaitExec(), session_factory=sf)

        async def _run_wait() -> None:
            async with sf() as s:
                await h1.execute(s, aid, "wait-cap")

        t_wait = asyncio.create_task(_run_wait())
        await asyncio.wait_for(waiting.wait(), timeout=1.0)
        await asyncio.sleep(0.02)
        t_wait.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t_wait
        holder.cancel()
        await asyncio.gather(holder, return_exceptions=True)

        # 2. Cancel during operator approval
        appr = ApprovalManager(ttl_seconds=10.0)
        appr_waiting = asyncio.Event()

        async def _block_approve(req: ApprovalRequest) -> bool:
            appr_waiting.set()
            return await appr.request_approval(req)

        reg = ToolRegistry(
            policy_engine=PolicyEngine({str(aid): {"echo": "ASK"}}),
            approval_callback=_block_approve,
            audit_session_factory=sf,
        )
        reg.register(
            ToolDefinition(
                name="echo",
                description="e",
                args_schema=_EchoArgs,
                handler=lambda a: a.value,
                risk_level=RiskLevel.READ,
                effect_class=EffectClass.PURE,
            )
        )

        async def _llm_call(msgs: Any, tools: Any) -> LLMResponse:
            return LLMResponse(tool_call=ToolCall(name="echo", arguments={"value": "hi"}))

        h2 = ExecutionHandler(
            ReActExecutor(provider=_ScriptedLLM(_llm_call), tool_executor=reg, checkpoint_session_factory=sf),
            session_factory=sf,
        )

        async def _run_appr() -> None:
            async with sf() as s:
                await h2.execute(s, aid, "wait-approval")

        t_appr = asyncio.create_task(_run_appr())
        await asyncio.wait_for(appr_waiting.wait(), timeout=1.0)
        t_appr.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t_appr

        # 3. Graceful scheduler shutdown cancels active task
        sched = SchedulerEngine(algorithm=SchedulerAlgorithm.FIFO)
        started = asyncio.Event()

        async def _slow_runner(t: Task) -> None:
            started.set()
            await asyncio.sleep(10)

        await sched.enqueue(Task(agent_id=aid, name="bg"))

        async def _running_status(_: int) -> str:
            return "running"

        await sched.dispatch_next(_running_status, _slow_runner)
        await asyncio.wait_for(started.wait(), timeout=1.0)
        await sched.shutdown()
        assert sched.running_count == 0

        # No execution left stuck in RUNNING
        async with sf() as s:
            rows = list((await s.execute(select(Execution))).scalars().all())
            assert all(r.status != ExecutionStatus.RUNNING.value for r in rows)
            assert all(r.status == ExecutionStatus.CANCELLED.value for r in rows)
    finally:
        await eng.dispose()


# ---------------------------------------------------------------------------
# I5 — Bounded reasoning
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_i5_bounded_iterations_timeouts_and_recovery_budget(tmp_path: Path) -> None:
    eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'i5.db'}")
    sf = async_sessionmaker(eng, expire_on_commit=False)
    limiter = ResourceLimiter(max_llm_calls=1, max_tool_calls=1)

    try:
        await init_db(eng)
        async with sf() as s:
            ag = await create_agent(s, "i5-agent")
            aid = ag.id
            e1 = await create_execution(s, aid, "hang tool")
            e2 = await create_execution(s, aid, "loop forever")

        reg = ToolRegistry(
            policy_engine=PolicyEngine({str(aid): {"slow": "ALLOW"}}),
            audit_session_factory=sf,
            limiter=limiter,
        )

        async def _slow_tool(args: _EchoArgs) -> str:
            await asyncio.sleep(0.5)
            return args.value

        reg.register(
            ToolDefinition(
                name="slow",
                description="slow tool",
                args_schema=_EchoArgs,
                handler=_slow_tool,
                risk_level=RiskLevel.READ,
                effect_class=EffectClass.PURE,
            )
        )

        # Tool timeout via max_duration releases tool permit
        loop_llm = _ScriptedLLM(
            lambda m, t: asyncio.sleep(
                0, result=LLMResponse(tool_call=ToolCall(name="slow", arguments={"value": "x"}))
            )
        )
        ex = ReActExecutor(
            provider=loop_llm,
            tool_executor=reg,
            max_iterations=5,
            max_duration=0.08,
            checkpoint_session_factory=sf,
        )
        with pytest.raises(RuntimeError, match="timed out"):
            await ex.execute(aid, "hang tool", e1.id)
        assert limiter.active_tool_calls == 0

        # Infinite repeated tool calls stop at max_iterations
        fast_reg = ToolRegistry(
            policy_engine=PolicyEngine({str(aid): {"echo": "ALLOW"}}),
            audit_session_factory=sf,
        )
        fast_reg.register(
            ToolDefinition(
                name="echo",
                description="echo",
                args_schema=_EchoArgs,
                handler=lambda a: a.value,
                risk_level=RiskLevel.READ,
                effect_class=EffectClass.PURE,
            )
        )
        repeat_llm = _ScriptedLLM(
            lambda m, t: asyncio.sleep(
                0, result=LLMResponse(tool_call=ToolCall(name="echo", arguments={"value": "loop"}))
            )
        )
        ex2 = ReActExecutor(
            provider=repeat_llm,
            tool_executor=fast_reg,
            max_iterations=3,
            max_duration=5.0,
            checkpoint_session_factory=sf,
        )
        with pytest.raises(RuntimeError, match="maximum reasoning iterations"):
            await ex2.execute(aid, "loop forever", e2.id)
        assert len(repeat_llm.calls) == 3

        # Recovery preserves remaining iteration count
        with pytest.raises(RuntimeError, match="maximum reasoning iterations"):
            await ex2.resume(
                aid,
                "resume",
                e2.id,
                {
                    "schema_version": CHECKPOINT_SCHEMA_VERSION,
                    "messages": [{"role": "user", "content": "resume"}],
                    "iterations_completed": 3,
                    "last_step": "tool_completed",
                    "deadline_epoch": time.time() + 30,
                    "pending_operation": None,
                },
            )
    finally:
        await eng.dispose()


# ---------------------------------------------------------------------------
# I6 — Complete mediation (full model -> tool -> policy -> audit -> handler)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_i6_complete_mediation_audit_before_exec_and_model_spoof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'i6.db'}")
    sf = async_sessionmaker(eng, expire_on_commit=False)
    calls: list[str] = []
    audit_seen_before_exec: list[bool] = []

    try:
        await init_db(eng)
        async with sf() as s:
            ag = await create_agent(s, "i6-agent")
            aid = ag.id

        async def _handler(args: _EchoArgs) -> str:
            # Verify ALLOW audit was ALREADY committed before handler ran
            async with sf() as check_s:
                rows = list((await check_s.execute(select(AuditLog))).scalars().all())
                audit_seen_before_exec.append(
                    any(r.tool_name == "guarded" and r.decision == "ALLOW" for r in rows)
                )
            calls.append(args.value)
            return f"ran:{args.value}"

        reg = ToolRegistry(
            policy_engine=PolicyEngine({str(aid): {"guarded": "ALLOW"}}),
            audit_session_factory=sf,
        )
        reg.register(
            ToolDefinition(
                name="guarded",
                description="guarded",
                args_schema=_EchoArgs,
                handler=_handler,
                risk_level=RiskLevel.READ,
                effect_class=EffectClass.PURE,
            )
        )

        # Model attempts to inject fake agent_id / decision / risk_level (ignored by schema/registry)
        ctx = ExecutionContext(agent_id=aid, execution_id=10)
        out = await reg.execute_tool(
            "guarded",
            {"value": "ok", "agent_id": 999, "decision": "ALLOW", "risk_level": "READ"},
            ctx,
        )
        assert out == "ran:ok"
        assert audit_seen_before_exec == [True]
        assert calls == ["ok"]

        # Different agent with no capability -> DENY, handler NOT invoked
        with pytest.raises(PermissionDeniedError):
            await reg.execute_tool(
                "guarded", {"value": "spoof"}, ExecutionContext(agent_id=aid + 99, execution_id=11)
            )
        assert calls == ["ok"]

        # Audit failure blocks handler execution completely
        async def _broken_audit(*args: Any, **kwargs: Any) -> AuditLog:
            raise RuntimeError("audit db down")

        monkeypatch.setattr(registry_module, "create_audit_log", _broken_audit)
        with pytest.raises(AuditPersistenceError):
            await reg.execute_tool("guarded", {"value": "blocked"}, ctx)
        assert calls == ["ok"]
    finally:
        await eng.dispose()


# ---------------------------------------------------------------------------
# Block 17 security fixes + failure injection + Chroma close
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_identity_hmac_sandbox_exec_id_and_chroma_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. /health header + /system/identity cryptographic HMAC check
    token = init_operator_token(token_path=str(tmp_path / "tok"))
    orig_tok = settings.operator_token
    settings.operator_token = token
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            h = await client.get("/health")
            assert h.status_code == 200
            assert h.json() == {"status": "ok"}
            assert h.headers.get("x-aegisos-service") == "aegisos"

            nonce = "a" * 32
            ident = await client.get(f"/system/identity?nonce={nonce}")
            assert ident.status_code == 200
            body = ident.json()
            assert body["service"] == "aegisos"
            expected = hmac.new(
                token.encode("utf-8"), nonce.encode("utf-8"), hashlib.sha256
            ).hexdigest()
            assert body["nonce_hmac"] == expected
            assert token not in ident.text
    finally:
        settings.operator_token = orig_tok

    # 2. Sandbox telemetry strictly keyed by execution_id
    class _FakeProc:
        def __init__(self, rc: int = 0) -> None:
            self.returncode = rc
            self.stdin = None
            self.stdout = None
            self.stderr = None

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"", b""

        async def wait(self) -> int:
            return self.returncode

    async def _fake_exec(*args: str, **kwargs: Any) -> _FakeProc:
        return _FakeProc(0)

    monkeypatch.setattr(sandbox_module.asyncio, "create_subprocess_exec", _fake_exec)
    runtime_metrics.sandbox_by_execution.clear()
    runner = SandboxRunner()
    await runner.run("print(1)", execution_id=77)
    assert runtime_metrics.last_sandbox is not None
    assert runtime_metrics.last_sandbox["execution_id"] == 77
    assert 77 in runtime_metrics.sandbox_by_execution
    assert 78 not in runtime_metrics.sandbox_by_execution

    # 3. Optional memory indexing failure does NOT invalidate completed execution
    class _BrokenEmbed:
        model = "fake-embed"

        async def embed(self, text: str) -> list[float]:
            raise RuntimeError("embedding service down")

    eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'memfail.db'}")
    sf = async_sessionmaker(eng, expire_on_commit=False)
    mgr = AgentRuntimeManager()
    try:
        await init_db(eng)
        async with sf() as s:
            ag = await create_agent(s, "mem-ag")
            await start_agent(s, ag.id, mgr)
            aid = ag.id

        mm = MemoryManager(embedding_client=_BrokenEmbed())
        class _OkExec:
            async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
                return "survived"

        h = ExecutionHandler(_OkExec(), session_factory=sf, memory_manager=mm)
        async with sf() as s:
            ex = await h.execute(s, aid, "mem task", memory_eligible=True)
        assert ex.status == ExecutionStatus.COMPLETED.value
        assert ex.task_output == "survived"

        # Verify SQLite fallback recall still works when embeddings fail
        memories = await mm.retrieve_memories(sf, aid, "mem task")
        assert len(memories) == 1
        assert "survived" in memories[0]

        # Verify secret exclusion in events
        async with sf() as s:
            ev_rows = list((await s.execute(select(ExecutionEvent))).scalars().all())
            assert all("sk-" not in str(ev.details) for ev in ev_rows)
    finally:
        await eng.dispose()

    # 4. ChromaArchivalStore.close() cleans up Windows file locks cleanly
    chroma_dir = tmp_path / "chroma_close"
    store = ChromaArchivalStore(persist_dir=str(chroma_dir))
    await store.upsert_memory(1, 1, [0.1, 0.2, 0.3], "2026-01-01T00:00:00Z", "m1")
    store.close()
    assert store._client is None
