# AegisOS Progress & Architecture Overview

Up-to-date snapshot of the **actual implemented codebase** (Blocks 1–18, commit `8a82b05`) across `aegisos/`, `native/`, `docker/`, `desktop/`, `benchmarks/`, and `tests/`.

Architecture and flow diagrams are rendered as crisp PNG images inside [`images/`](./images/) directly from the current codebase structure and flows.

## Progress Folder Contents

| File | What's Inside |
|---|---|
| **[README.md](./README.md)** | High-level overview, status legend, overall architecture image, subsystem summary, and verification/benchmark snapshot |
| **[file-map.md](./file-map.md)** | Complete map of all current project files (backend, native, docker, desktop, benchmarks, tests, CI, docs) with module connection image |
| **[architecture-and-flows.md](./architecture-and-flows.md)** | All 11 architecture, lifecycle, execution, security, sandbox, recovery, memory, scheduler, E2E, ERD, and SDLC diagrams rendered as PNG images |
| **[block_17_verification.md](./block_17_verification.md)** | Block 17 security & runtime invariant verification report (`104 passed`, I1–I6 matrix, failure injection, desktop audit) |
| **[benchmarks/benchmark_report.md](./benchmarks/benchmark_report.md)** | Block 18 reproducible `full` benchmark report (E1–E7 + live `qwen3:0.6b`), paired with `raw_results.csv`, `summary.json`, `environment.json`, and 12 PNG/SVG figure pairs |

## Status Legend

| Style | Meaning |
|---|---|
| Green (solid border) | **Implemented** — code exists, is wired into the default runtime path, and is covered by automated tests |
| Yellow (solid border) | **Partially Implemented** — code exists and works in single-process scope, but uses an in-memory/no-op adapter or omits an optional companion piece |
| Gray (dashed border) | **Pending** — referenced by roadmap, config, or `docker-compose.yml`, not connected yet |
| Blue (solid border) | **External / Infra** — Ollama, Docker CLI/engine, SQLite DB file, ChromaDB persistent store |

## Overall System Architecture

![Overall System Architecture](./images/01-system-architecture.png)

## Current Implementation Summary (Blocks 1–18)

| Subsystem | Status | Key Entry Points |
|---|---|---|
| Config & FastAPI Server | Implemented | [config.py](../aegisos/config.py), [main.py](../aegisos/main.py), [api/routes.py](../aegisos/api/routes.py), [api/schemas.py](../aegisos/api/schemas.py) |
| Database (SQLite async + migration) | Implemented | [models.py](../aegisos/database/models.py), [session.py](../aegisos/database/session.py), [operations.py](../aegisos/database/operations.py) (`5` tables incl. `execution_events` + `executions.memory_eligible`) |
| Agent Lifecycle & Runtime Manager | Implemented | [lifecycle.py](../aegisos/runtime/lifecycle.py), [manager.py](../aegisos/runtime/manager.py) (`max_runtimes` enforced) |
| Shared Concurrency Limits | Implemented | [limits.py](../aegisos/runtime/limits.py) (`ResourceLimiter`: `max_concurrent_llm_calls=2`, `max_concurrent_tool_calls=2`) |
| Execution & ReAct Loop | Implemented | [execution.py](../aegisos/runtime/execution.py), [react.py](../aegisos/runtime/react.py), [provider.py](../aegisos/llm/provider.py) (default `execution_handler` wires `MemoryManager`, `ApprovalManager`, checkpoints, and events) |
| Tool Registry, Policy & Approvals | Implemented | [registry.py](../aegisos/tools/registry.py), [builtin.py](../aegisos/tools/builtin.py), [policy.py](../aegisos/security/policy.py) (default-deny; `default_tool_registry` wires `approval_manager.request_approval`; operator-token protected endpoints) |
| Sandbox & Pipe-Isolated C++17 Supervisor | Implemented | [sandbox.py](../aegisos/runtime/sandbox.py), [Dockerfile.sandbox](../docker/Dockerfile.sandbox), [supervisor.cpp](../native/supervisor.cpp) (`out_pipe`/`err_pipe`, `child: ` anti-spoofing prefix, `wall_s=`, `current_execution_id` telemetry) |
| Checkpointing, Recovery & Manual Resolution | Implemented | [checkpoint/manager.py](../aegisos/checkpoint/manager.py), [recovery/engine.py](../aegisos/recovery/engine.py) (`POST /executions/{id}/recover`, operator `POST /executions/{id}/resolve`) |
| Tiered Memory & Context Assembly | Implemented | [memory/manager.py](../aegisos/memory/manager.py), [archival.py](../aegisos/memory/archival.py), [context.py](../aegisos/memory/context.py) (wired by default; `.close()` cleanup; ChromaDB fallback to SQLite recall) |
| Scheduler & Auto-Dispatcher | Partially Implemented | [aegisos/scheduler/](../aegisos/scheduler/), [main.py](../aegisos/main.py) (`SchedulerAlgorithm.PRIORITY` with aging + `_run_dispatcher` loop active; uses `InMemoryTaskRepository` and `NoOpEventPublisher`) |
| Observability, Events & Metrics | Implemented (single-process) | [observability/events.py](../aegisos/observability/events.py), [observability/metrics.py](../aegisos/observability/metrics.py), [scheduler/infrastructure/metrics.py](../aegisos/scheduler/infrastructure/metrics.py) (`execution_events` + `/system/metrics` + `sandbox_by_execution`; optional Prometheus `/metrics` not mounted) |
| Electron Desktop Control Center | Implemented | [desktop/](../desktop/) (7 pages, IPC allowlist proxy, backend lifecycle management, HMAC identity verification) |
| Invariant Verification & Benchmarks | Implemented | [test_block17_invariants.py](../tests/integration/test_block17_invariants.py), [benchmarks/](../benchmarks/), [block_17_verification.md](./block_17_verification.md), [benchmarks/benchmark_report.md](./benchmarks/benchmark_report.md) |
| PostgreSQL / Redis / Distributed Bus | Pending | Defined in [docker-compose.yml](../docker-compose.yml) and [config.py](../aegisos/config.py); not connected |
| Multi-Agent / Planner / Multi-LLM Router | Pending | Not implemented |

## Verification & Benchmark Snapshot

- **Automated tests (Block 17, Windows 11 + Docker Desktop):** `104 passed`, `0 failed`, `0 skipped` (see [block_17_verification.md](./block_17_verification.md)).
- **Desktop build (`tsc --noEmit && vite build && tsc -p tsconfig.electron.json`):** PASS (`0` errors; upstream `electron 33.4.11` / `extract-zip 2.0.1` advisories noted).
- **CI workflows:** [.github/workflows/lint.yml](../.github/workflows/lint.yml) (`compileall`, `ruff`, import check across `aegisos`, `benchmarks`, `tests`) and [.github/workflows/tests.yml](../.github/workflows/tests.yml) (`python-tests` on Python 3.12 + `desktop-build` on Node 20).
- **Benchmarks (Block 18, `full` mode, seed `42`):** See [benchmarks/benchmark_report.md](./benchmarks/benchmark_report.md) for E1–E7 tables, Wilson/bootstrap 95% CIs, live `qwen3:0.6b` tool call trace (`11,380.43 ms`), and all 12 PNG/SVG figure pairs:
  - **E1 Overhead:** 1-step `0.13 ms` (B0) -> `298.76 ms` (B3); 3-step/4 KB `62.15 ms` -> `619.79 ms` (SQLite durability dominated).
  - **E2 Concurrency:** `max_llm_seen == 2` across all 30 runs; `PRIORITY_AGING` preserved Jain's fairness `1.0000` under 16-agent mixed priority (vs `0.9644` without aging).
  - **E3 Policy (29 cases):** `100%` allow rate & `100%` block rate (`0.0` false-permit/false-deny); eval median `0.0298 ms`.
  - **E4 Recovery:** Resume median `203.88 ms` (`0` repeated steps) vs restart `535.01 ms` (`3` repeated steps); checkpoint median `16.66 ms` / `651 B`.
  - **E5 Memory (`nomic-embed-text:latest` + ChromaDB):** `Hit@1 = 0.8333`, `Hit@5 = 1.0000`, `MRR = 0.9167`, `0` cross-agent leaks up to `n=1000`.
  - **E6 Sandbox + C++ Supervisor:** Wall median `844.0 ms` (`p95: 924.35 ms`), CPU `36.51 ms`, peak RSS `9,472 KB`, timeout enforced.
  - **E7 Ablation (`A0`–`A5`):** `0.09 ms` -> `55.92 ms` -> `76.47 ms` -> `81.52 ms` (mock) -> `152.60 ms` -> `200.42 ms`.

See **[architecture-and-flows.md](./architecture-and-flows.md)** for every detailed diagram and **[file-map.md](./file-map.md)** for the full file directory.
