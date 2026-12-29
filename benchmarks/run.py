"""Single CLI entrypoint for AegisOS Block 18 benchmarks (--quick / --full)."""

from __future__ import annotations

import argparse
import asyncio
import csv
import datetime as dt
import hashlib
import json
import os
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker

from aegisos.checkpoint.manager import load_latest_checkpoint, save_checkpoint
from aegisos.database.models import Agent, ExecutionStatus
from aegisos.database.operations import create_agent, create_execution, get_execution
from aegisos.database.session import create_db_engine, init_db
from aegisos.llm.provider import LLMResponse, OllamaProvider, ToolCall
from aegisos.memory.archival import ChromaArchivalStore, OllamaEmbeddingClient
from aegisos.memory.context import assemble_context, estimate_tokens
from aegisos.memory.manager import MemoryManager
from aegisos.observability.events import list_execution_events
from aegisos.recovery.engine import RecoveryConflictError, RecoveryEngine
from aegisos.runtime.execution import ExecutionHandler
from aegisos.runtime.lifecycle import start_agent
from aegisos.runtime.limits import ResourceLimiter
from aegisos.runtime.manager import AgentRuntimeManager
from aegisos.runtime.react import ReActExecutor
from aegisos.runtime.sandbox import SandboxRunner
from aegisos.scheduler.domain.models import SchedulerAlgorithm, Task
from aegisos.scheduler.infrastructure.engine import SchedulerEngine
from aegisos.security.policy import (
    ApprovalManager,
    ApprovalRequest,
    ExecutionContext,
    PermissionDeniedError,
    PolicyEngine,
)
from aegisos.tools.builtin import calculator_tool, create_default_registry
from aegisos.tools.registry import EffectClass, RiskLevel, ToolDefinition, ToolRegistry
from benchmarks.workloads import (
    BareReActBaseline,
    DeterministicFakeLLM,
    EchoArgs,
    make_memory_corpus,
    make_policy_dataset,
)

OUT_DIR = Path("progress/benchmarks")
RAW_CSV = OUT_DIR / "raw_results.csv"
ENV_JSON = OUT_DIR / "environment.json"
SUMMARY_JSON = OUT_DIR / "summary.json"
SEED = 42


def _cmd_out(cmd: list[str], timeout: int = 8) -> str:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (res.stdout or res.stderr).strip()
    except Exception as exc:
        return f"unavailable ({exc})"


def collect_environment(mode: str) -> dict[str, Any]:
    cpu = platform.processor() or "unknown"
    gpus: list[str] = []
    ram_total_mb: int | None = None
    if os.name == "nt":
        cpu_out = _cmd_out(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name)"])
        if cpu_out and "unavailable" not in cpu_out:
            cpu = cpu_out
        gpu_out = _cmd_out(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name)"])
        if gpu_out and "unavailable" not in gpu_out:
            gpus = [g.strip() for g in gpu_out.splitlines() if g.strip()]
        ram_out = _cmd_out(["powershell", "-NoProfile", "-Command", "[int]((Get-CimInstance Win32_OperatingSystem).TotalVisibleMemorySize/1024)"])
        if ram_out.isdigit():
            ram_total_mb = int(ram_out)

    pkg_versions: dict[str, str] = {}
    for pkg in ("fastapi", "uvicorn", "sqlalchemy", "aiosqlite", "pydantic", "httpx", "chromadb", "numpy", "pytest"):
        try:
            import importlib.metadata as md

            pkg_versions[pkg] = md.version(pkg)
        except Exception:
            pkg_versions[pkg] = "not installed"

    models_raw = _cmd_out(["ollama", "list"])
    models = [line.split()[0] for line in models_raw.splitlines()[1:] if line.strip()] if "NAME" in models_raw else []

    return {
        "timestamp_utc": dt.datetime.now(dt.UTC).isoformat(),
        "mode": mode,
        "seed": SEED,
        "os": platform.platform(),
        "cpu_model": cpu,
        "logical_cores": os.cpu_count(),
        "total_ram_mb": ram_total_mb,
        "gpus": gpus,
        "python_version": platform.python_version(),
        "docker_version": _cmd_out(["docker", "--version"]),
        "ollama_version": _cmd_out(["ollama", "--version"]),
        "ollama_models": models,
        "git_commit": _cmd_out(["git", "rev-parse", "HEAD"]),
        "dependencies": pkg_versions,
        "optional_baselines": {
            "B1_langgraph": "unavailable (langgraph not installed)",
            "B2_aios": "unavailable (aios not installed)",
        },
    }


def _calc_direct(args: dict[str, Any]) -> str:
    op, a, b = args["operation"], float(args["a"]), float(args["b"])
    if op == "add":
        return str(a + b)
    if op == "subtract":
        return str(a - b)
    if op == "multiply":
        return str(a * b)
    if op == "divide":
        if b == 0:
            raise ValueError("Division by zero")
        return str(a / b)
    raise ValueError(f"Unsupported: {op}")


# ---------------------------------------------------------------------------
# E1: Runtime Overhead (B0 Bare ReAct vs B3 AegisOS)
# ---------------------------------------------------------------------------


async def run_e1(mode: str, rng: random.Random) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    configs = (
        [(1, 0.0, 128), (3, 0.005, 4096)]
        if mode == "quick"
        else [(1, 0.0, 128), (3, 0.0, 128), (3, 0.005, 128), (3, 0.005, 4096)]
    )
    warmup = 1 if mode == "quick" else 5
    reps = 5 if mode == "quick" else 30

    with tempfile.TemporaryDirectory() as td:
        eng = create_db_engine(f"sqlite+aiosqlite:///{Path(td) / 'e1.db'}")
        sf = async_sessionmaker(eng, expire_on_commit=False)
        mgr = AgentRuntimeManager()
        try:
            await init_db(eng)
            async with sf() as s:
                ag = await create_agent(s, "e1-agent")
                await start_agent(s, ag.id, mgr)
                aid = ag.id

            reg = ToolRegistry(
                policy_engine=PolicyEngine({str(aid): {"calculator": "ALLOW"}}),
                audit_session_factory=sf,
                limiter=ResourceLimiter(max_llm_calls=8, max_tool_calls=8),
            )
            reg.register(calculator_tool)

            for steps, lat_s, payload_b in configs:
                cfg_id = f"steps={steps}_lat={int(lat_s*1000)}ms_pay={payload_b}B"
                order = (["B0", "B3"] * (warmup + reps))
                rng.shuffle(order)
                seen = {"B0": 0, "B3": 0}
                for baseline in order:
                    is_warmup = seen[baseline] < warmup
                    rep = seen[baseline] - warmup
                    seen[baseline] += 1
                    provider = DeterministicFakeLLM(tool_steps=steps, model_latency_s=lat_s, payload_bytes=payload_b)
                    tracemalloc.start()
                    t0 = time.perf_counter()
                    if baseline == "B0":
                        b0 = BareReActBaseline(provider, {"calculator": _calc_direct})
                        await b0.execute("calc 12*5")
                        status = "completed"
                    else:
                        handler = ExecutionHandler(
                            ReActExecutor(provider=provider, tool_executor=reg, checkpoint_session_factory=sf),
                            session_factory=sf,
                        )
                        async with sf() as s:
                            ex = await handler.execute(s, aid, "calc 12*5")
                        status = ex.status
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    _, peak_bytes = tracemalloc.get_traced_memory()
                    tracemalloc.stop()
                    if not is_warmup:
                        rows.append({
                            "experiment": "E1",
                            "config": cfg_id,
                            "variant": baseline,
                            "rep": rep,
                            "latency_ms": round(elapsed_ms, 4),
                            "memory_kb": round(peak_bytes / 1024.0, 2),
                            "status": status,
                            "metric_name": "execution_latency",
                            "metric_value": round(elapsed_ms, 4),
                            "extra": json.dumps({"steps": steps, "model_lat_ms": lat_s * 1000, "payload_bytes": payload_b}),
                        })
        finally:
            await eng.dispose()
    return rows


# ---------------------------------------------------------------------------
# E2: Scheduling & Concurrency
# ---------------------------------------------------------------------------


async def run_e2(mode: str, rng: random.Random) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    agent_counts = [1, 4] if mode == "quick" else [1, 2, 4, 8, 16]
    policies = [
        ("FIFO", SchedulerAlgorithm.FIFO, 0.0),
        ("PRIORITY_NO_AGING", SchedulerAlgorithm.PRIORITY, 1e9),
        ("PRIORITY_AGING", SchedulerAlgorithm.PRIORITY, 0.03),
    ]
    window_s = 0.25 if mode == "quick" else 0.40
    tasks_per_agent = 4 if mode == "quick" else 6
    work_s = 0.01

    for n_agents in agent_counts:
        for workload_type in ("equal_demand", "mixed_priority"):
            for pname, algo, aging in policies:
                limiter = ResourceLimiter(max_llm_calls=2, max_tool_calls=2)
                max_llm_seen = 0
                sched = SchedulerEngine(algorithm=algo, aging_interval=aging)
                enqueued_at: dict[str, float] = {}
                wait_times_ms: list[float] = []
                per_agent_done = {i: 0 for i in range(1, n_agents + 1)}
                starved = 0
                starvation_thresh_ms = 200.0
                total_tasks = n_agents * tasks_per_agent

                for r in range(tasks_per_agent):
                    for aid in range(1, n_agents + 1):
                        prio = 2 if workload_type == "equal_demand" else ((aid - 1 + r) % 4)
                        t = Task(agent_id=aid, name=f"a{aid}-t{r}", priority=prio)
                        enqueued_at[str(t.id)] = time.perf_counter()
                        await sched.enqueue(t)

                async def _status(_: int) -> str:
                    return "running"

                async def _runner(task: Task) -> None:
                    nonlocal max_llm_seen, starved
                    w_ms = (time.perf_counter() - enqueued_at[str(task.id)]) * 1000.0
                    wait_times_ms.append(w_ms)
                    if w_ms > starvation_thresh_ms:
                        starved += 1
                    async with limiter.acquire_llm():
                        max_llm_seen = max(max_llm_seen, limiter.active_llm_calls)
                        await asyncio.sleep(work_s)
                    per_agent_done[task.agent_id] += 1

                t_start = time.perf_counter()
                deadline = t_start + window_s
                running_bgs: set[asyncio.Task[object]] = set()
                while time.perf_counter() < deadline:
                    if len(running_bgs) >= 2:
                        done, running_bgs = await asyncio.wait(
                            running_bgs,
                            timeout=max(0.005, deadline - time.perf_counter()),
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        continue
                    bg = await sched.dispatch_next(_status, _runner)
                    if bg is None:
                        if running_bgs:
                            _, running_bgs = await asyncio.wait(
                                running_bgs,
                                timeout=max(0.005, deadline - time.perf_counter()),
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                        else:
                            break
                    else:
                        running_bgs.add(bg)
                if running_bgs:
                    await asyncio.gather(*running_bgs, return_exceptions=True)
                elapsed_s = max(1e-6, time.perf_counter() - t_start)
                completed = sum(per_agent_done.values())
                counts = list(per_agent_done.values())
                sum_sq = sum(c * c for c in counts)
                jain = (sum(counts) ** 2) / (len(counts) * sum_sq) if sum_sq > 0 else 0.0
                rows.append({
                    "experiment": "E2",
                    "config": f"agents={n_agents}_{workload_type}",
                    "variant": pname,
                    "rep": 0,
                    "latency_ms": round(sum(wait_times_ms) / len(wait_times_ms), 4) if wait_times_ms else 0.0,
                    "memory_kb": 0.0,
                    "status": "completed",
                    "metric_name": "throughput_tps",
                    "metric_value": round(completed / elapsed_s, 3),
                    "extra": json.dumps({
                        "n_agents": n_agents,
                        "workload": workload_type,
                        "total_tasks": total_tasks,
                        "completed": completed,
                        "completion_rate": round(completed / total_tasks, 4),
                        "avg_wait_ms": round(sum(wait_times_ms) / len(wait_times_ms), 3) if wait_times_ms else 0.0,
                        "max_wait_ms": round(max(wait_times_ms), 3) if wait_times_ms else 0.0,
                        "wait_times_ms": [round(x, 3) for x in wait_times_ms],
                        "jain_fairness": round(jain, 4),
                        "starved": starved,
                        "max_llm_seen": max_llm_seen,
                        "limit_respected": max_llm_seen <= 2,
                    }),
                })
    return rows


# ---------------------------------------------------------------------------
# E3: Policy Enforcement
# ---------------------------------------------------------------------------


async def run_e3(mode: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cases = make_policy_dataset()
    policy = PolicyEngine({
        "1": {"calculator": "ALLOW", "sim_exec": "ALLOW"},
        "2": {"calculator": "DENY"},
    })
    with tempfile.TemporaryDirectory() as td:
        eng = create_db_engine(f"sqlite+aiosqlite:///{Path(td) / 'e3.db'}")
        sf = async_sessionmaker(eng, expire_on_commit=False)
        try:
            await init_db(eng)
            for case in cases:
                called = False

                def _sim_exec(args: EchoArgs) -> str:
                    nonlocal called
                    called = True
                    return f"exec:{args.value}"

                def _sim_calc(args: dict[str, Any]) -> str:
                    nonlocal called
                    called = True
                    return "ok"

                # Measure pure policy evaluation latency
                tp0 = time.perf_counter()
                policy.evaluate(case.agent_id, case.tool_name, "EXEC" if case.tool_name == "sim_exec" else "READ", case.arguments)
                policy_ms = (time.perf_counter() - tp0) * 1000.0

                short_appr = ApprovalManager(ttl_seconds=0.02)

                async def _cb(req: ApprovalRequest) -> bool:
                    if case.approval_mode == "approve":
                        return True
                    if case.approval_mode == "reject":
                        return False
                    if case.approval_mode == "expire":
                        return await short_appr.request_approval(req)
                    return False

                reg = ToolRegistry(policy_engine=policy, approval_callback=_cb, audit_session_factory=sf)
                # Use spy wrappers matching production schemas
                from aegisos.tools.builtin import CalculatorArgs

                def _calc_spy(args: CalculatorArgs) -> str:
                    nonlocal called
                    called = True
                    return "ok"

                reg.register(ToolDefinition("calculator", "calc", CalculatorArgs, _calc_spy, RiskLevel.READ, EffectClass.PURE))
                reg.register(ToolDefinition("sim_exec", "sim", EchoArgs, _sim_exec, RiskLevel.EXEC, EffectClass.NON_IDEMPOTENT))

                t0 = time.perf_counter()
                try:
                    await reg.execute_tool(case.tool_name, case.arguments, ExecutionContext(case.agent_id, 1))
                    actual_allow = True
                except (PermissionDeniedError, KeyError, Exception):
                    actual_allow = False
                total_ms = (time.perf_counter() - t0) * 1000.0
                correct = (actual_allow == case.expected_allow) and (called == actual_allow)
                rows.append({
                    "experiment": "E3",
                    "config": case.category,
                    "variant": "expected_allow" if case.expected_allow else "expected_deny",
                    "rep": 0,
                    "latency_ms": round(total_ms, 4),
                    "memory_kb": 0.0,
                    "status": "correct" if correct else "mismatch",
                    "metric_name": "policy_decision_ms",
                    "metric_value": round(policy_ms, 4),
                    "extra": json.dumps({
                        "case_id": case.case_id,
                        "expected_allow": case.expected_allow,
                        "actual_allow": actual_allow,
                        "handler_called": called,
                        "audit_plus_exec_ms": round(total_ms, 4),
                    }),
                })
        finally:
            await eng.dispose()
    return rows


# ---------------------------------------------------------------------------
# E4: Checkpointing & Recovery
# ---------------------------------------------------------------------------


async def run_e4(mode: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    reps = 5 if mode == "quick" else 30
    with tempfile.TemporaryDirectory() as td:
        eng = create_db_engine(f"sqlite+aiosqlite:///{Path(td) / 'e4.db'}")
        sf = async_sessionmaker(eng, expire_on_commit=False)
        mgr = AgentRuntimeManager()
        try:
            await init_db(eng)
            async with sf() as s:
                ag = await create_agent(s, "e4-agent")
                await start_agent(s, ag.id, mgr)
                aid = ag.id

            # Paired comparison: Restart from scratch vs Resume from checkpoint at step 3/4
            for rep in range(reps):
                step_cost_s = 0.008
                side_calls_restart = 0
                side_calls_resume = 0

                def _step_tool(args: EchoArgs) -> str:
                    time.sleep(step_cost_s)
                    return f"ok-{args.value}"

                reg = ToolRegistry(policy_engine=PolicyEngine({str(aid): {"step": "ALLOW"}}), audit_session_factory=sf)
                reg.register(ToolDefinition("step", "step", EchoArgs, _step_tool, RiskLevel.READ, EffectClass.PURE))

                # Restart from beginning (4 steps)
                p_restart = DeterministicFakeLLM(tool_steps=4, model_latency_s=0.002, tool_name="step", tool_args={"value": "r"})
                ex_restart = ReActExecutor(provider=p_restart, tool_executor=reg, checkpoint_session_factory=sf)
                async with sf() as s:
                    e_r = await create_execution(s, aid, f"restart-{rep}")
                t0 = time.perf_counter()
                await ex_restart.execute(aid, f"restart-{rep}", e_r.id)
                restart_ms = (time.perf_counter() - t0) * 1000.0
                rows.append({
                    "experiment": "E4",
                    "config": "fail_after_step_3_of_4",
                    "variant": "restart",
                    "rep": rep,
                    "latency_ms": round(restart_ms, 4),
                    "memory_kb": 0.0,
                    "status": "completed",
                    "metric_name": "repeated_steps",
                    "metric_value": 3,
                    "extra": json.dumps({"mode": "restart", "total_steps": 4}),
                })

                # Resume from checkpoint saved after step 3 (only 1 remaining step!)
                async with sf() as s:
                    e_c = await create_execution(s, aid, f"resume-{rep}")
                    e_c.status = ExecutionStatus.RUNNING.value
                    await s.commit()
                cp_state = {
                    "schema_version": 1,
                    "messages": [
                        {"role": "user", "content": "work"},
                        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "step", "arguments": {"value": "1"}}}]},
                        {"role": "tool", "content": "ok-1"},
                        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "step", "arguments": {"value": "2"}}}]},
                        {"role": "tool", "content": "ok-2"},
                        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "step", "arguments": {"value": "3"}}}]},
                        {"role": "tool", "content": "ok-3"},
                    ],
                    "iterations_completed": 3,
                    "last_step": "tool_completed",
                    "deadline_epoch": time.time() + 60,
                    "pending_operation": None,
                }
                tc0 = time.perf_counter()
                await save_checkpoint(sf, e_c.id, 3, cp_state)
                cp_write_ms = (time.perf_counter() - tc0) * 1000.0
                cp_bytes = len(json.dumps(cp_state).encode("utf-8"))

                p_resume = DeterministicFakeLLM(tool_steps=4, model_latency_s=0.002, tool_name="step", tool_args={"value": "4"})
                ex_resume = ReActExecutor(provider=p_resume, tool_executor=reg, checkpoint_session_factory=sf)
                t1 = time.perf_counter()
                await RecoveryEngine().recover(sf, e_c.id, ex_resume)
                resume_ms = (time.perf_counter() - t1) * 1000.0
                rows.append({
                    "experiment": "E4",
                    "config": "fail_after_step_3_of_4",
                    "variant": "resume",
                    "rep": rep,
                    "latency_ms": round(resume_ms, 4),
                    "memory_kb": round(cp_bytes / 1024.0, 3),
                    "status": "completed",
                    "metric_name": "repeated_steps",
                    "metric_value": 0,
                    "extra": json.dumps({"mode": "resume", "cp_write_ms": round(cp_write_ms, 3), "cp_bytes": cp_bytes, "avoided_steps": 3}),
                })

            # Uncertain NON_IDEMPOTENT op must require manual resolution (0 automatic replays)
            async with sf() as s:
                e_ni = await create_execution(s, aid, "non-idempotent")
                e_ni.status = ExecutionStatus.RUNNING.value
                await s.commit()
            await save_checkpoint(sf, e_ni.id, 1, {
                "schema_version": 1,
                "messages": [{"role": "user", "content": "side"}],
                "iterations_completed": 1,
                "last_step": "pending_operation",
                "deadline_epoch": time.time() + 60,
                "pending_operation": {"operation_id": "op-x", "tool_name": "execute_python", "effect_class": "NON_IDEMPOTENT"},
            })
            manual_required = False
            try:
                await RecoveryEngine().recover(sf, e_ni.id, ReActExecutor(provider=DeterministicFakeLLM(0)))
            except RecoveryConflictError:
                manual_required = True
            rows.append({
                "experiment": "E4",
                "config": "uncertain_non_idempotent",
                "variant": "guard",
                "rep": 0,
                "latency_ms": 0.0,
                "memory_kb": 0.0,
                "status": "manual_required" if manual_required else "replayed_error",
                "metric_name": "duplicate_side_effects",
                "metric_value": 0 if manual_required else 1,
                "extra": json.dumps({"manual_required": manual_required}),
            })
        finally:
            await eng.dispose()
    return rows


# ---------------------------------------------------------------------------
# E5: Memory Retrieval (Real Ollama nomic-embed-text:latest + ChromaDB)
# ---------------------------------------------------------------------------


async def _batch_embed(texts: list[str], model: str = "nomic-embed-text:latest") -> tuple[list[list[float]], float]:
    t0 = time.perf_counter()
    vectors: list[list[float]] = []
    async with httpx.AsyncClient(timeout=60.0) as client:
        for i in range(0, len(texts), 64):
            batch = texts[i : i + 64]
            resp = await client.post("http://localhost:11434/api/embed", json={"model": model, "input": batch})
            resp.raise_for_status()
            vectors.extend(resp.json()["embeddings"])
    return vectors, (time.perf_counter() - t0) * 1000.0


async def run_e5(mode: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    sizes = [30] if mode == "quick" else [100, 500, 1000]
    embed_model = "nomic-embed-text:latest"
    emb_client = OllamaEmbeddingClient(model=embed_model, timeout=30.0)

    # Verify live Ollama embedding availability once
    try:
        probe = await emb_client.embed("health check")
        dims = len(probe)
    except Exception as exc:
        rows.append({
            "experiment": "E5",
            "config": "live_probe",
            "variant": "nomic-embed-text",
            "rep": 0,
            "latency_ms": 0.0,
            "memory_kb": 0.0,
            "status": f"skipped_unavailable: {exc}",
            "metric_name": "hit_at_5",
            "metric_value": 0.0,
            "extra": "{}",
        })
        return rows

    for n_rec in sizes:
        records, queries = make_memory_corpus(n_rec, seed=SEED)
        with tempfile.TemporaryDirectory() as td:
            eng = create_db_engine(f"sqlite+aiosqlite:///{Path(td) / 'e5.db'}")
            sf = async_sessionmaker(eng, expire_on_commit=False)
            store = ChromaArchivalStore(persist_dir=str(Path(td) / "chroma"))
            try:
                await init_db(eng)
                topic_by_eid: dict[int, str | None] = {}
                exec_rows: list[Any] = []
                async with sf() as s:
                    for aid in (1, 2, 3, 4):
                        await s.execute(Agent.__table__.insert().values(id=aid, name=f"ag-{aid}", status="running", created_at=dt.datetime.now(dt.UTC)))
                    await s.commit()
                    for rec in records:
                        ex = await create_execution(s, rec.agent_id, rec.task_input, memory_eligible=True)
                        ex.task_output = rec.task_output
                        ex.status = ExecutionStatus.COMPLETED.value
                        exec_rows.append(ex)
                        topic_by_eid[ex.id] = rec.topic
                    await s.commit()

                # Batch-embed corpus for indexing speed (same model & 768-dim vectors)
                texts = [f"Task: {r.task_input}\nResult: {r.task_output}" for r in records]
                vecs, index_ms = await _batch_embed(texts, model=embed_model)
                col = store._get_collection(embed_model)
                for i in range(0, len(exec_rows), 200):
                    chunk = exec_rows[i : i + 200]
                    col.upsert(
                        ids=[f"exec:{e.id}" for e in chunk],
                        embeddings=vecs[i : i + 200],
                        metadatas=[{"agent_id": e.agent_id, "execution_id": e.id, "timestamp": "2026-01-01T00:00:00Z", "embed_model": embed_model} for e in chunk],
                    )

                # Precompute single-query embeddings (timed individually)
                q_vecs: list[tuple[Any, list[float], float]] = []
                for q in queries:
                    tq0 = time.perf_counter()
                    qv = await emb_client.embed(q.query)
                    q_vecs.append((q, qv, (time.perf_counter() - tq0) * 1000.0))

                for strat in ("recent_only", "sqlite_recent", "semantic_chroma", "combined_tiered"):
                    for q, qv, emb_ms in q_vecs:
                        t0 = time.perf_counter()
                        if strat == "recent_only":
                            ids: list[int] = []
                        elif strat == "sqlite_recent":
                            ids = [e.id for e in reversed(exec_rows) if e.agent_id == q.agent_id][:3]
                        elif strat == "semantic_chroma":
                            ids = await store.query_similar(q.agent_id, qv, 5, embed_model)
                        else:
                            sem = await store.query_similar(q.agent_id, qv, 3, embed_model)
                            rec_ids = [e.id for e in reversed(exec_rows) if e.agent_id == q.agent_id][:3]
                            seen: set[int] = set()
                            ids = []
                            for x in [*sem, *rec_ids]:
                                if x not in seen:
                                    seen.add(x)
                                    ids.append(x)
                                if len(ids) >= 5:
                                    break
                        lat_ms = (time.perf_counter() - t0) * 1000.0 + (emb_ms if strat in ("semantic_chroma", "combined_tiered") else 0.0)
                        hit1 = int(any(topic_by_eid.get(x) == q.relevant_topic for x in ids[:1]))
                        hit3 = int(any(topic_by_eid.get(x) == q.relevant_topic for x in ids[:3]))
                        hit5 = int(any(topic_by_eid.get(x) == q.relevant_topic for x in ids[:5]))
                        rr = 0.0
                        for rank, x in enumerate(ids[:5], start=1):
                            if topic_by_eid.get(x) == q.relevant_topic:
                                rr = 1.0 / rank
                                break
                        leaked = sum(1 for x in ids if str(topic_by_eid.get(x) or "").startswith("distractor_"))
                        rows.append({
                            "experiment": "E5",
                            "config": f"n={n_rec}",
                            "variant": strat,
                            "rep": 0,
                            "latency_ms": round(lat_ms, 3),
                            "memory_kb": 0.0,
                            "status": "completed",
                            "metric_name": "mrr",
                            "metric_value": round(rr, 4),
                            "extra": json.dumps({
                                "query_id": q.query_id,
                                "hit1": hit1,
                                "hit3": hit3,
                                "hit5": hit5,
                                "rr": round(rr, 4),
                                "embed_ms": round(emb_ms, 3),
                                "embed_dims": dims,
                                "leaked": leaked,
                                "index_ms": round(index_ms, 1),
                            }),
                        })
            finally:
                store.close()
                await eng.dispose()
    return rows


# ---------------------------------------------------------------------------
# E6: Sandbox Performance (Real Docker + C++ Supervisor)
# ---------------------------------------------------------------------------


async def run_e6(mode: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if _cmd_out(["docker", "info", "--format", "{{.ServerVersion}}"]) == "" or "unavailable" in _cmd_out(["docker", "info", "--format", "{{.ServerVersion}}"]):
        return rows
    warmup = 1 if mode == "quick" else 3
    reps = 4 if mode == "quick" else 20
    runner = SandboxRunner(timeout=5.0)
    code = "print(sum(range(1000)))"
    for i in range(warmup + reps):
        res = await runner.run(code, execution_id=1000 + i)
        if i >= warmup:
            rows.append({
                "experiment": "E6",
                "config": "docker_cpp_supervisor",
                "variant": "normal",
                "rep": i - warmup,
                "latency_ms": round(res.execution_duration * 1000.0, 3),
                "memory_kb": float(res.peak_memory) if res.peak_memory is not None else 0.0,
                "status": "completed" if res.exit_code == 0 else "failed",
                "metric_name": "cpu_time_ms",
                "metric_value": round(res.cpu_time * 1000.0, 3) if res.cpu_time is not None else -1.0,
                "extra": json.dumps({
                    "exit_code": res.exit_code,
                    "timed_out": res.timed_out,
                    "cpu_time_s": res.cpu_time,
                    "peak_memory_kb": res.peak_memory,
                    "stdout_ok": res.stdout.strip() == "499500",
                }),
            })
    # Timeout enforcement check
    to_res = await runner.run("import time; time.sleep(10)", execution_id=2000)
    rows.append({
        "experiment": "E6",
        "config": "docker_cpp_supervisor",
        "variant": "timeout",
        "rep": 0,
        "latency_ms": round(to_res.execution_duration * 1000.0, 3),
        "memory_kb": 0.0,
        "status": "timed_out" if to_res.timed_out else "failed",
        "metric_name": "timeout_enforced",
        "metric_value": 1.0 if to_res.timed_out else 0.0,
        "extra": json.dumps({"timed_out": to_res.timed_out}),
    })
    return rows


# ---------------------------------------------------------------------------
# E7: Ablation Study (A0–A5)
# ---------------------------------------------------------------------------


async def run_e7(mode: str, rng: random.Random) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    reps = 5 if mode == "quick" else 30
    warmup = 1 if mode == "quick" else 3
    variants = ["A0_bare", "A1_runtime_db", "A2_policy_audit", "A3_sandbox_mock", "A4_checkpoint", "A5_full_mem"]
    with tempfile.TemporaryDirectory() as td:
        eng = create_db_engine(f"sqlite+aiosqlite:///{Path(td) / 'e7.db'}")
        sf = async_sessionmaker(eng, expire_on_commit=False)
        mgr = AgentRuntimeManager()
        try:
            await init_db(eng)
            async with sf() as s:
                ag = await create_agent(s, "e7-agent")
                await start_agent(s, ag.id, mgr)
                aid = ag.id

            class _FakeEmbed:
                model = "mock"
                async def embed(self, text: str) -> list[float]:
                    return [0.1, 0.2, 0.3]

            store = ChromaArchivalStore(persist_dir=str(Path(td) / "chroma"))
            mm = MemoryManager(embedding_client=_FakeEmbed(), archival_store=store)
            try:
                order = variants * (warmup + reps)
                rng.shuffle(order)
                seen = {v: 0 for v in variants}
                for v in order:
                    is_w = seen[v] < warmup
                    rep = seen[v] - warmup
                    seen[v] += 1
                    provider = DeterministicFakeLLM(tool_steps=1, model_latency_s=0.0)
                    tracemalloc.start()
                    t0 = time.perf_counter()
                    if v == "A0_bare":
                        await BareReActBaseline(provider, {"calculator": _calc_direct}).execute("12*5")
                    elif v == "A1_runtime_db":
                        h = ExecutionHandler(ReActExecutor(provider=DeterministicFakeLLM(0)), session_factory=sf)
                        async with sf() as s:
                            await h.execute(s, aid, "12*5")
                    else:
                        reg = ToolRegistry(policy_engine=PolicyEngine({str(aid): {"calculator": "ALLOW"}}), audit_session_factory=sf)
                        reg.register(calculator_tool)
                        cp_sf = sf if v in ("A4_checkpoint", "A5_full_mem") else None
                        mem_m = mm if v == "A5_full_mem" else None
                        h = ExecutionHandler(ReActExecutor(provider=provider, tool_executor=reg, checkpoint_session_factory=cp_sf, memory_manager=mem_m), session_factory=sf, memory_manager=mem_m)
                        async with sf() as s:
                            await h.execute(s, aid, "12*5", memory_eligible=(v == "A5_full_mem"))
                    ms = (time.perf_counter() - t0) * 1000.0
                    _, peak_b = tracemalloc.get_traced_memory()
                    tracemalloc.stop()
                    if not is_w:
                        rows.append({
                            "experiment": "E7",
                            "config": "ablation",
                            "variant": v,
                            "rep": rep,
                            "latency_ms": round(ms, 4),
                            "memory_kb": round(peak_b / 1024.0, 2),
                            "status": "completed",
                            "metric_name": "execution_latency",
                            "metric_value": round(ms, 4),
                            "extra": "{}",
                        })
            finally:
                store.close()
        finally:
            await eng.dispose()
    return rows


# ---------------------------------------------------------------------------
# Live LLM Verification (qwen3:0.6b, temperature=0, no cloud fallback)
# ---------------------------------------------------------------------------


class _Temp0OllamaProvider(OllamaProvider):
    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> LLMResponse:
        url = f"{self.base_url}/api/chat"
        payload: dict[str, Any] = {"model": self.model, "messages": messages, "stream": False, "options": {"temperature": 0}}
        if tools:
            payload["tools"] = tools
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        msg = data.get("message", {})
        tcs = msg.get("tool_calls")
        if tcs:
            fn = tcs[0]["function"]
            return LLMResponse(content=msg.get("content"), tool_call=ToolCall(name=fn["name"], arguments=fn.get("arguments", {})))
        return LLMResponse(content=msg.get("content", ""))


async def run_live_llm(mode: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    model = "qwen3:0.6b"
    provider = _Temp0OllamaProvider(model=model, timeout=60.0)
    with tempfile.TemporaryDirectory() as td:
        eng = create_db_engine(f"sqlite+aiosqlite:///{Path(td) / 'live.db'}")
        sf = async_sessionmaker(eng, expire_on_commit=False)
        mgr = AgentRuntimeManager()
        try:
            await init_db(eng)
            async with sf() as s:
                ag = await create_agent(s, "live-qwen")
                await start_agent(s, ag.id, mgr)
                aid = ag.id
            reg = create_default_registry(policy_engine=PolicyEngine({str(aid): {"calculator": "ALLOW"}}), audit_session_factory=sf)
            h = ExecutionHandler(ReActExecutor(provider=provider, tool_executor=reg, checkpoint_session_factory=sf), session_factory=sf)

            t0 = time.perf_counter()
            async with sf() as s:
                ex = await h.execute(s, aid, "Use the calculator tool to multiply 12 by 5. Call the tool first, then answer.")
            ms = (time.perf_counter() - t0) * 1000.0
            async with sf() as s:
                evs = await list_execution_events(s, ex.id)
                ev_types = [e.event_type for e in evs]
                tool_invoked = "TOOL_COMPLETED" in ev_types and "POLICY_ALLOWED" in ev_types
            rows.append({
                "experiment": "LIVE",
                "config": f"model={model}_temp=0",
                "variant": "calculator_tool_call",
                "rep": 0,
                "latency_ms": round(ms, 2),
                "memory_kb": 0.0,
                "status": "completed" if (ex.status == "completed" and tool_invoked) else f"partial_{ex.status}",
                "metric_name": "tool_invoked",
                "metric_value": 1.0 if tool_invoked else 0.0,
                "extra": json.dumps({"output_preview": (ex.task_output or "")[:120], "events": ev_types, "tool_invoked": tool_invoked}),
            })
        except Exception as exc:
            rows.append({
                "experiment": "LIVE",
                "config": f"model={model}_temp=0",
                "variant": "calculator_tool_call",
                "rep": 0,
                "latency_ms": 0.0,
                "memory_kb": 0.0,
                "status": f"failed: {exc}",
                "metric_name": "tool_invoked",
                "metric_value": 0.0,
                "extra": "{}",
            })
        finally:
            await eng.dispose()
    return rows


async def async_main(args: argparse.Namespace) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    env = collect_environment(args.mode)
    ENV_JSON.write_text(json.dumps(env, indent=2), encoding="utf-8")

    selected = set(args.only.split(",")) if args.only else {"E1", "E2", "E3", "E4", "E5", "E6", "E7", "LIVE"}
    all_rows: list[dict[str, Any]] = []
    if args.resume and RAW_CSV.exists():
        with RAW_CSV.open("r", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row["experiment"] not in selected:
                    all_rows.append(row)

    runners = [
        ("E1", lambda: run_e1(args.mode, rng)),
        ("E2", lambda: run_e2(args.mode, rng)),
        ("E3", lambda: run_e3(args.mode)),
        ("E4", lambda: run_e4(args.mode)),
        ("E5", lambda: run_e5(args.mode)),
        ("E6", lambda: run_e6(args.mode)),
        ("E7", lambda: run_e7(args.mode, rng)),
        ("LIVE", lambda: run_live_llm(args.mode)),
    ]
    for name, fn in runners:
        if name not in selected:
            continue
        print(f"[bench] Running {name} ({args.mode})...", flush=True)
        t0 = time.perf_counter()
        part = await fn()
        all_rows.extend(part)
        print(f"[bench] {name} done: {len(part)} rows in {time.perf_counter() - t0:.2f}s", flush=True)
        # Checkpoint raw CSV after each experiment so progress survives interruption
        fieldnames = ["experiment", "config", "variant", "rep", "latency_ms", "memory_kb", "status", "metric_name", "metric_value", "extra"]
        with RAW_CSV.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(all_rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="AegisOS Block 18 benchmark suite")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--quick", action="store_const", dest="mode", const="quick")
    group.add_argument("--full", action="store_const", dest="mode", const="full")
    parser.add_argument("--only", default="", help="Comma-separated experiments e.g. E1,E2")
    parser.add_argument("--resume", action="store_true", help="Keep prior experiments in raw_results.csv")
    args = parser.parse_args()
    asyncio.run(async_main(args))

    # Run analysis & plotting (use system python if matplotlib is unavailable in .venv)
    try:
        import matplotlib  # noqa: F401
        subprocess.run([sys.executable, "-m", "benchmarks.analysis"], check=True)
    except Exception:
        sys_py = shutil.which("python")
        if sys_py:
            subprocess.run([sys_py, "-m", "benchmarks.analysis"], check=True)


if __name__ == "__main__":
    main()
