import asyncio
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos import main
from aegisos.api import routes
from aegisos.database.models import Execution, ExecutionStatus
from aegisos.database.operations import create_agent, create_execution, get_agent
from aegisos.database.session import create_db_engine, get_session, init_db
from aegisos.llm.provider import LLMResponse, ToolCall
from aegisos.memory.archival import ChromaArchivalStore
from aegisos.memory.manager import MemoryManager
from aegisos.runtime.execution import ExecutionHandler, default_memory_manager, execution_handler
from aegisos.runtime.lifecycle import pause_agent, start_agent, stop_agent
from aegisos.runtime.limits import ResourceLimiter
from aegisos.runtime.manager import AgentRuntimeManager
from aegisos.runtime.react import ReActExecutor
from aegisos.scheduler.domain.models import SchedulerAlgorithm, Task, TaskPriority, TaskStatus
from aegisos.scheduler.infrastructure.algorithms.priority import PriorityScheduler
from aegisos.scheduler.infrastructure.engine import SchedulerEngine
from aegisos.scheduler.presentation.router import get_engine
from aegisos.security.policy import PolicyEngine
from aegisos.tools.registry import EffectClass, RiskLevel, ToolDefinition, ToolRegistry


def jains_fairness_index(counts: list[int]) -> float:
    if not counts:
        return 0.0
    total = sum(counts)
    sq_total = sum(x * x for x in counts)
    if sq_total == 0:
        return 0.0
    return (total * total) / (len(counts) * sq_total)


class FakeClock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class _Arg(BaseModel):
    x: int = 1


class _FakeEmbedder:
    model = "fake-embed"

    async def embed(self, text: str) -> list[float]:
        return [1.0, 0.2, 0.3]


def test_priority_ordering_validation_and_aging() -> None:
    async def run() -> None:
        clock = FakeClock(0.0)
        sched = PriorityScheduler(aging_interval=30.0, clock=clock)

        assert Task(agent_id=1, name="def").priority == TaskPriority.NORMAL == 2
        with pytest.raises(ValidationError):
            Task(agent_id=1, name="bad-low", priority=-1)
        with pytest.raises(ValidationError):
            Task(agent_id=1, name="bad-high", priority=4)

        low = Task(agent_id=1, name="low", priority=TaskPriority.LOW)
        normal_1 = Task(agent_id=1, name="n1", priority=TaskPriority.NORMAL)
        normal_2 = Task(agent_id=1, name="n2", priority=TaskPriority.NORMAL)
        high = Task(agent_id=1, name="high", priority=TaskPriority.HIGH)
        crit = Task(agent_id=1, name="crit", priority=TaskPriority.CRITICAL)

        for t in (low, normal_1, normal_2, high, crit):
            await sched.enqueue(t)

        assert (await sched.dequeue()) == crit
        assert (await sched.dequeue()) == high
        assert (await sched.dequeue()) == normal_1
        assert (await sched.dequeue()) == normal_2
        assert (await sched.dequeue()) == low

        # Aging prevents starvation: low enqueued at t=0, high enqueued at t=60
        clock.now = 0.0
        old_low = Task(agent_id=1, name="old-low", priority=TaskPriority.LOW)
        await sched.enqueue(old_low)
        clock.now = 60.0  # old_low effective = max(0, 3 - 2) = 1 (ties HIGH with earlier seq)
        new_high = Task(agent_id=1, name="new-high", priority=TaskPriority.HIGH)
        await sched.enqueue(new_high)
        assert (await sched.dequeue()) == old_low
        assert (await sched.dequeue()) == new_high

    asyncio.run(run())


def test_runtime_capacity_and_limiter_release() -> None:
    async def run() -> None:
        mgr = AgentRuntimeManager(max_runtimes=2)
        await mgr.create_runtime(1)
        await mgr.create_runtime(2)
        with pytest.raises(RuntimeError, match="capacity"):
            await mgr.create_runtime(3)
        await mgr.remove_runtime(1)
        await mgr.create_runtime(3)
        assert mgr.active_count() == 2

        limiter = ResourceLimiter(max_llm_calls=1, max_tool_calls=1)
        with pytest.raises(ValueError):
            async with limiter.acquire_llm():
                assert limiter.active_llm_calls == 1
                raise ValueError("boom")
        assert limiter.active_llm_calls == 0

        async def _hold_tool() -> None:
            async with limiter.acquire_tool():
                assert limiter.active_tool_calls == 1
                await asyncio.sleep(5)

        task = asyncio.create_task(_hold_tool())
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert limiter.active_tool_calls == 0

        with pytest.raises(TimeoutError):
            await asyncio.wait_for(_hold_tool(), timeout=0.02)
        assert limiter.active_tool_calls == 0

    asyncio.run(run())


def test_lifecycle_dispatch_paused_stopped_and_shutdown(tmp_path: Path) -> None:
    async def run() -> None:
        eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'disp.db'}")
        sf = async_sessionmaker(eng, expire_on_commit=False)
        mgr = AgentRuntimeManager(max_runtimes=5)
        sched = SchedulerEngine(algorithm=SchedulerAlgorithm.PRIORITY)
        ran: list[int] = []
        cancelled: list[int] = []

        try:
            await init_db(eng)
            async with sf() as session:
                a_paused = await create_agent(session, name="paused")
                a_stopped = await create_agent(session, name="stopped")
                a_ok = await create_agent(session, name="ok")
                await start_agent(session, a_paused.id, mgr)
                await pause_agent(session, a_paused.id, mgr)
                await start_agent(session, a_stopped.id, mgr)
                await stop_agent(session, a_stopped.id, mgr)
                await start_agent(session, a_ok.id, mgr)

            await sched.enqueue(Task(agent_id=a_paused.id, name="t-paused", priority=0))
            await sched.enqueue(Task(agent_id=a_stopped.id, name="t-stopped", priority=0))
            await sched.enqueue(Task(agent_id=a_ok.id, name="t-ok", priority=2))

            async def get_status(agent_id: int) -> str | None:
                async with sf() as s:
                    ag = await get_agent(s, agent_id)
                    return ag.status if ag is not None else None

            async def runner(task: Task) -> None:
                ran.append(task.agent_id)
                await asyncio.sleep(0.02)

            async def on_cancelled(task: Task) -> None:
                cancelled.append(task.agent_id)

            bg = await sched.dispatch_next(get_status, runner, on_cancelled=on_cancelled)
            assert bg is not None
            await bg
            assert ran == [a_ok.id]
            assert cancelled == [a_stopped.id]
            assert await sched.pending_count() == 1  # paused task stays queued, didn't block ok

            # Shutdown cancels running task
            t_hang = Task(agent_id=a_ok.id, name="hang", priority=1)
            await sched.enqueue(t_hang)

            async def hang_runner(task: Task) -> None:
                await asyncio.sleep(10)

            bg2 = await sched.dispatch_next(get_status, hang_runner)
            assert bg2 is not None and sched.running_count == 1
            await sched.shutdown()
            assert sched.running_count == 0
            assert bg2.cancelled()
        finally:
            await eng.dispose()

    asyncio.run(run())


def test_concurrency_limits_shared_and_fairness(tmp_path: Path) -> None:
    async def run() -> None:
        eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'conc.db'}")
        sf = async_sessionmaker(eng, expire_on_commit=False)
        mgr = AgentRuntimeManager(max_runtimes=5)
        limiter = ResourceLimiter(max_llm_calls=2, max_tool_calls=2)
        obs = {"llm_cur": 0, "llm_max": 0, "tool_cur": 0, "tool_max": 0}
        completed_per_agent: dict[int, int] = {}

        class _LimitedProvider:
            def __init__(self) -> None:
                self._toggle: dict[str, int] = {}

            async def chat(
                self,
                messages: list[dict[str, Any]],
                tools: list[dict[str, Any]] | None = None,
            ) -> LLMResponse:
                key = str(messages[0]["content"])
                step = self._toggle.get(key, 0)
                self._toggle[key] = step + 1
                async with limiter.acquire_llm():
                    obs["llm_cur"] += 1
                    obs["llm_max"] = max(obs["llm_max"], obs["llm_cur"])
                    try:
                        await asyncio.sleep(0.02)
                        if step == 0:
                            return LLMResponse(
                                tool_call=ToolCall(name="calculator", arguments={"x": 1})
                            )
                        return LLMResponse(content="done")
                    finally:
                        obs["llm_cur"] -= 1

        async def _limited_tool(args: _Arg) -> str:
            obs["tool_cur"] += 1
            obs["tool_max"] = max(obs["tool_max"], obs["tool_cur"])
            try:
                await asyncio.sleep(0.02)
                return "ok"
            finally:
                obs["tool_cur"] -= 1

        try:
            await init_db(eng)
            agent_ids: list[int] = []
            async with sf() as session:
                for i in range(4):
                    ag = await create_agent(session, name=f"a-{i}")
                    await start_agent(session, ag.id, mgr)
                    agent_ids.append(ag.id)
                    completed_per_agent[ag.id] = 0

            policy = PolicyEngine({str(aid): {"calculator": "ALLOW"} for aid in agent_ids})
            registry = ToolRegistry(
                policy_engine=policy,
                audit_session_factory=sf,
                limiter=limiter,
            )
            registry.register(
                ToolDefinition(
                    name="calculator",
                    description="c",
                    args_schema=_Arg,
                    handler=_limited_tool,
                    risk_level=RiskLevel.READ,
                    effect_class=EffectClass.PURE,
                )
            )
            provider = _LimitedProvider()
            handler = ExecutionHandler(
                ReActExecutor(
                    provider=provider,
                    tool_executor=registry,
                    checkpoint_session_factory=sf,
                ),
                session_factory=sf,
            )

            # Mix direct and scheduled (existing execution_id) executions concurrently
            async def _run_one(idx: int, aid: int) -> None:
                async with sf() as s:
                    if idx % 2 == 0:
                        ex = await create_execution(s, aid, f"sched-{idx}")
                        res = await handler.execute(
                            s, aid, f"sched-{idx}", existing_execution_id=ex.id
                        )
                    else:
                        res = await handler.execute(s, aid, f"direct-{idx}")
                assert res.status == ExecutionStatus.COMPLETED.value
                completed_per_agent[aid] += 1

            await asyncio.gather(
                *(_run_one(i, agent_ids[i % len(agent_ids)]) for i in range(8))
            )

            assert obs["llm_max"] <= 2
            assert obs["tool_max"] <= 2
            assert limiter.active_llm_calls == 0
            assert limiter.active_tool_calls == 0
            async with sf() as session:
                all_execs = list((await session.execute(select(Execution))).scalars().all())
                assert len(all_execs) == 8
            fairness = jains_fairness_index(list(completed_per_agent.values()))
            assert fairness == pytest.approx(1.0)
            assert jains_fairness_index([0, 0, 0]) == 0.0
        finally:
            await eng.dispose()

    asyncio.run(run())


def test_default_memory_wiring_chroma_no_dup_docs_and_scheduler_endpoint(
    tmp_path: Path,
) -> None:
    assert execution_handler._memory_manager is default_memory_manager

    # Verify ChromaDB upsert stores no duplicate document text
    store = ChromaArchivalStore(str(tmp_path / "chroma"))
    asyncio.run(
        store.upsert_memory(
            agent_id=1,
            execution_id=7,
            embedding=[1.0, 0.2, 0.3],
            timestamp="2026-12-25T00:00:00+00:00",
            embed_model="fake-embed",
        )
    )
    col = store._get_collection("fake-embed")
    got = col.get(ids=["exec:7"], include=["documents", "metadatas"])
    assert got["documents"] == [None]
    assert got["metadatas"][0]["agent_id"] == 1

    # Verify GET /system/scheduler and memory_eligible propagation
    eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'api.db'}")
    sf = async_sessionmaker(eng, expire_on_commit=False)
    sched = SchedulerEngine(algorithm=SchedulerAlgorithm.PRIORITY)
    mem = MemoryManager(embedding_client=_FakeEmbedder(), archival_store=store)

    class _DummyExec:
        async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
            return "answer"

    async def override_session() -> AsyncGenerator[AsyncSession, None]:
        async with sf() as session:
            yield session

    async def init_test_db() -> None:
        await init_db(eng)

    main.app.dependency_overrides[get_session] = override_session
    main.app.dependency_overrides[get_engine] = lambda: sched
    from aegisos.runtime.execution import get_execution_handler

    main.app.dependency_overrides[get_execution_handler] = lambda: ExecutionHandler(
        _DummyExec(), session_factory=sf, memory_manager=mem
    )
    orig_engine, orig_init = main.engine, main.init_db
    main.engine, main.init_db = eng, init_test_db
    try:
        with TestClient(main.app) as client:
            stats = client.get("/system/scheduler")
            assert stats.status_code == 200
            body = stats.json()
            assert body["queued_tasks"] == 0
            assert body["running_tasks"] == 0
            assert body["max_concurrent_llm_calls"] == 2
            assert body["max_concurrent_tool_calls"] == 2

            ag = client.post("/agents", json={"name": "mem-api"}).json()
            client.post(f"/agents/{ag['id']}/start")
            r_false = client.post(
                f"/agents/{ag['id']}/execute", json={"task_input": "private"}
            )
            assert r_false.status_code == 200
            assert r_false.json()["memory_eligible"] is False

            r_true = client.post(
                f"/agents/{ag['id']}/execute",
                json={"task_input": "public", "memory_eligible": True},
            )
            assert r_true.status_code == 200
            assert r_true.json()["memory_eligible"] is True

        recalled = asyncio.run(mem.retrieve_memories(sf, ag["id"], "query"))
        assert len(recalled) == 1 and "public" in recalled[0]
    finally:
        main.engine, main.init_db = orig_engine, orig_init
        main.app.dependency_overrides.clear()
        asyncio.run(eng.dispose())
