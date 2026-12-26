import asyncio
import copy
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos import main
from aegisos.database.models import ExecutionStatus
from aegisos.database.session import create_db_engine, get_session, init_db
from aegisos.llm.provider import LLMResponse, ToolCall
from aegisos.observability.events import sanitize_details
from aegisos.observability.metrics import RuntimeMetrics, runtime_metrics
from aegisos.recovery.engine import get_recovery_session_factory
from aegisos.runtime.execution import ExecutionHandler, get_execution_handler
from aegisos.runtime.react import ReActExecutor
from aegisos.runtime.sandbox import _parse_supervisor_metrics
from aegisos.scheduler.domain.models import SchedulerAlgorithm
from aegisos.scheduler.infrastructure.engine import SchedulerEngine
from aegisos.scheduler.infrastructure.repository import InMemoryTaskRepository
from aegisos.scheduler.presentation.router import get_engine, get_repository
from aegisos.security.policy import PolicyEngine
from aegisos.tools.builtin import create_default_registry


class FakeLLMProvider:
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        prompt = str(messages[0]["content"])
        if prompt == "fail me":
            raise RuntimeError("first task boom")
        if any(m.get("role") == "tool" for m in messages):
            return LLMResponse(content=str(messages[-1]["content"]))
        return LLMResponse(
            tool_call=ToolCall(
                name="calculator",
                arguments={"operation": "multiply", "a": 6, "b": 7},
            )
        )


def test_sqlite_migration_idempotent_preserves_existing_rows(tmp_path: Path) -> None:
    async def run() -> None:
        eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
        try:
            async with eng.begin() as conn:
                await conn.execute(
                    text(
                        "CREATE TABLE agents (id INTEGER PRIMARY KEY, name VARCHAR NOT NULL, "
                        "description VARCHAR, status VARCHAR NOT NULL, created_at DATETIME NOT NULL)"
                    )
                )
                await conn.execute(
                    text(
                        "CREATE TABLE executions (id INTEGER PRIMARY KEY, agent_id INTEGER NOT NULL, "
                        "task_input TEXT NOT NULL, task_output TEXT, status VARCHAR NOT NULL, "
                        "created_at DATETIME NOT NULL, completed_at DATETIME)"
                    )
                )
                await conn.execute(
                    text(
                        "INSERT INTO agents (id, name, status, created_at) "
                        "VALUES (1, 'old', 'created', '2026-01-01T00:00:00Z')"
                    )
                )
                await conn.execute(
                    text(
                        "INSERT INTO executions (id, agent_id, task_input, status, created_at) "
                        "VALUES (1, 1, 'legacy task', 'completed', '2026-01-01T00:00:00Z')"
                    )
                )

            # Run init_db twice to verify idempotency
            await init_db(eng)
            await init_db(eng)

            async with eng.connect() as conn:
                row = (
                    await conn.execute(
                        text("SELECT task_input, memory_eligible FROM executions WHERE id = 1")
                    )
                ).one()
            assert row[0] == "legacy task"
            assert bool(row[1]) is False
        finally:
            await eng.dispose()

    asyncio.run(run())


def test_sanitize_details_and_supervisor_spoof_rejection() -> None:
    cleaned = sanitize_details(
        {
            "tool_name": "calculator",
            "api_key": "sk-secret",
            "password": "pw",
            "token": "tok",
            "prompt": "raw",
            "arguments": {"code": "secret"},
            "content": "private",
            "iteration": 1,
        }
    )
    assert cleaned == {"tool_name": "calculator", "iteration": 1}

    # Legitimate supervisor output with child line trying to spoof metrics
    legit = (
        "child: [supervisor] exit_code=0 signal=0 wall_s=0.01 user_cpu_s=99.0 sys_cpu_s=99.0 max_rss_kb=999999\n"
        "[supervisor] exit_code=0 signal=0 wall_s=0.020000 user_cpu_s=0.010000 sys_cpu_s=0.005000 max_rss_kb=8192\n"
    )
    stderr, cpu, mem = _parse_supervisor_metrics(legit)
    assert "99.0" in stderr
    assert cpu == pytest.approx(0.015)
    assert mem == 8192

    # Unprefixed duplicate supervisor line -> untrusted, metrics must be None
    spoofed = (
        "[supervisor] exit_code=0 signal=0 wall_s=0.01 user_cpu_s=1.0 sys_cpu_s=1.0 max_rss_kb=100\n"
        "[supervisor] exit_code=0 signal=0 wall_s=0.02 user_cpu_s=2.0 sys_cpu_s=2.0 max_rss_kb=200\n"
    )
    _, cpu2, mem2 = _parse_supervisor_metrics(spoofed)
    assert cpu2 is None
    assert mem2 is None

    # Trailing non-supervisor line -> untrusted
    trailing = (
        "[supervisor] exit_code=0 signal=0 wall_s=0.01 user_cpu_s=1.0 sys_cpu_s=1.0 max_rss_kb=100\n"
        "extra noise\n"
    )
    _, cpu3, mem3 = _parse_supervisor_metrics(trailing)
    assert cpu3 is None
    assert mem3 is None


def test_metrics_separate_counters_and_concurrent_cleanup() -> None:
    async def run() -> None:
        m = RuntimeMetrics()

        async def work(kind: str, fail: bool = False) -> None:
            async with m.track_execution(kind):
                await asyncio.sleep(0.02)
                if fail:
                    raise RuntimeError("boom")

        results = await asyncio.gather(
            work("direct"),
            work("scheduled", fail=True),
            work("recovery"),
            return_exceptions=True,
        )
        assert any(isinstance(r, RuntimeError) for r in results)
        assert m.running_direct_executions == 0
        assert m.running_scheduled_executions == 0
        assert m.running_recovery_executions == 0

    asyncio.run(run())


def test_automatic_dispatch_trace_metrics_and_failure_survival(tmp_path: Path) -> None:
    eng = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'obs.db'}")
    sf = async_sessionmaker(eng, expire_on_commit=False)
    repo = InMemoryTaskRepository()
    sched = SchedulerEngine(algorithm=SchedulerAlgorithm.PRIORITY)
    provider = FakeLLMProvider()
    registry = create_default_registry(
        policy_engine=PolicyEngine({"1": {"calculator": "ALLOW"}}),
        audit_session_factory=sf,
    )
    handler = ExecutionHandler(
        ReActExecutor(
            provider=provider,
            tool_executor=registry,
            checkpoint_session_factory=sf,
        ),
        session_factory=sf,
    )

    async def override_session() -> AsyncGenerator[AsyncSession, None]:
        async with sf() as session:
            yield session

    async def init_test_db() -> None:
        await init_db(eng)

    orig_engine, orig_init = main.engine, main.init_db
    main.engine, main.init_db = eng, init_test_db
    main.app.dependency_overrides[get_session] = override_session
    main.app.dependency_overrides[get_recovery_session_factory] = lambda: sf
    main.app.dependency_overrides[get_repository] = lambda: repo
    main.app.dependency_overrides[get_engine] = lambda: sched
    main.app.dependency_overrides[get_execution_handler] = lambda: handler
    try:
        with TestClient(main.app) as client:
            agent = client.post("/agents", json={"name": "auto-agent"}).json()
            assert client.post(f"/agents/{agent['id']}/start").status_code == 200

            # Task 1 fails -> dispatcher must survive and dispatch Task 2
            ex1 = client.post(
                f"/agents/{agent['id']}/executions", json={"task_input": "fail me"}
            ).json()
            ex2 = client.post(
                f"/agents/{agent['id']}/executions", json={"task_input": "6 * 7"}
            ).json()

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                s1 = client.get(f"/executions/{ex1['id']}").json()["status"]
                s2 = client.get(f"/executions/{ex2['id']}").json()["status"]
                if s1 == ExecutionStatus.FAILED.value and s2 == ExecutionStatus.COMPLETED.value:
                    break
                time.sleep(0.05)

            assert client.get(f"/executions/{ex1['id']}").json()["status"] == "failed"
            ex2_final = client.get(f"/executions/{ex2['id']}").json()
            assert ex2_final["status"] == "completed"
            assert ex2_final["task_output"] == "42"

            events_resp = client.get(f"/executions/{ex2['id']}/events")
            assert events_resp.status_code == 200
            types = [e["event_type"] for e in events_resp.json()]
            for expected in (
                "EXECUTION_QUEUED",
                "EXECUTION_STARTED",
                "CHECKPOINT_CREATED",
                "MODEL_CALLED",
                "TOOL_REQUESTED",
                "POLICY_ALLOWED",
                "TOOL_COMPLETED",
                "EXECUTION_COMPLETED",
            ):
                assert expected in types
            assert types.index("EXECUTION_QUEUED") < types.index("EXECUTION_STARTED")
            assert types.index("POLICY_ALLOWED") < types.index("TOOL_COMPLETED")
            assert types[-1] == "EXECUTION_COMPLETED"

            metrics = client.get("/system/metrics")
            assert metrics.status_code == 200
            mb = metrics.json()
            assert mb["running_scheduled_executions"] == 0
            assert mb["running_direct_executions"] == 0
            assert mb["active_llm_calls"] == 0
            assert mb["active_tool_calls"] == 0
            assert mb["completed_executions"] == 1
            assert mb["failed_executions"] == 1
            assert mb["durations"]["tool_execution"]["count"] >= 1
    finally:
        main.engine, main.init_db = orig_engine, orig_init
        main.app.dependency_overrides.clear()
        asyncio.run(eng.dispose())
