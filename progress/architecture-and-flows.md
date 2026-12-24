# AegisOS Architecture & Flow Diagrams

All 11 architecture diagrams and execution flows rendered as PNG images from the actual codebase.

Back to [README.md](./README.md) · File directory in [file-map.md](./file-map.md)

**Contents:** [1. System Architecture](#1-overall-system-architecture) · [2. Agent Lifecycle](#2-agent-lifecycle-state-machine) · [3. Execution & ReAct Loop](#3-task-execution--react-loop) · [4. Tool Registry & Auth](#4-tool-registry--authorization-flow) · [5. Docker Sandbox & C++ Supervisor](#5-docker-sandbox--c-process-supervision) · [6. Checkpointing & Recovery](#6-checkpointing--crash-recovery) · [7. Memory & Retrieval](#7-memory-management--semantic-retrieval) · [8. Scheduling & Concurrency](#8-scheduling--concurrency-management) · [9. End-to-End Flow](#9-complete-end-to-end-execution-flow) · [10. Database ERD](#10-database-entity-relationship-diagram) · [11. Software Development Lifecycle](#11-software-development-lifecycle)

**Color Legend:** Green = Implemented · Yellow = Partially Implemented · Gray (dashed) = Pending · Blue = External / Infra

---

## 1. Overall System Architecture

![Overall System Architecture](./images/01-system-architecture.png)

- **Implemented:** FastAPI shell, SQLite async persistence, agent lifecycle FSM, 3-phase `ExecutionHandler`, `ReActExecutor`, `OllamaProvider`, `PolicyEngine`, Docker + C++ supervisor sandbox, checkpointing, and explicit crash recovery.
- **Partially implemented:** `ToolRegistry` defaults to `approval_callback=None` (blocks `EXEC` tools), `MemoryManager` is not wired into the default `execution_handler`, the scheduler uses in-memory storage + `NoOpEventPublisher` + hardcoded `FIFO` default engine, and `/metrics` is unmounted.
- **Pending:** Background scheduler worker loop, Redis event bus, PostgreSQL production wiring, frontend dashboard, planner, multi-LLM routing, and multi-agent coordination.

---

## 2. Agent Lifecycle State Machine

Enforced by [lifecycle.py](../aegisos/runtime/lifecycle.py) (`AgentStatus`, `ALLOWED_TRANSITIONS`) and synchronized with [manager.py](../aegisos/runtime/manager.py) (`AgentRuntimeManager`).

### State Transitions

![Agent Lifecycle States](./images/02-agent-lifecycle-states.png)

### Transition & Runtime Sync Flow

![Agent Lifecycle Flow](./images/02-agent-lifecycle-flow.png)

| Endpoint | Function | Valid Starting Status | Result Status | In-Memory Runtime Effect |
|---|---|---|---|---|
| `POST /agents` | `create_agent` | — | `created` | None |
| `POST /agents/{id}/start` | `start_agent` | `created` or `initializing` | `running` | Creates/updates `AgentRuntime` |
| `POST /agents/{id}/pause` | `pause_agent` | `running` | `paused` | Updates `AgentRuntime.status` |
| `POST /agents/{id}/resume` | `resume_agent` | `paused` | `running` | Updates `AgentRuntime.status` |
| `POST /agents/{id}/stop` | `stop_agent` | `initializing`, `running`, or `paused` | `stopped` | Removes `AgentRuntime` |

- `start_agent()` transitions `created -> initializing -> running` in two sequential DB commits inside one request.

---

## 3. Task Execution & ReAct Loop

Covers [execution.py](../aegisos/runtime/execution.py) (`ExecutionHandler`), [react.py](../aegisos/runtime/react.py) (`ReActExecutor`), and [provider.py](../aegisos/llm/provider.py) (`OllamaProvider`).

![Task Execution and ReAct Loop](./images/03-execution-react-loop.png)

- `ExecutionHandler` closes the Phase 1 SQLAlchemy session before calling the executor so slow LLM or Docker I/O never holds a DB transaction open.
- Default `execution_handler` wires `OllamaProvider()`, `default_tool_registry`, and `checkpoint_session_factory=async_session_factory`, **without** `memory_manager`, and `POST /agents/{id}/execute` does not pass `memory_eligible=True`.

---

## 4. Tool Registry & Authorization Flow

Based on [registry.py](../aegisos/tools/registry.py), [builtin.py](../aegisos/tools/builtin.py), and [policy.py](../aegisos/security/policy.py).

![Tool Registry and Authorization Flow](./images/04-tool-registry-authorization.png)

| Tool Name | Args Schema | `RiskLevel` | `EffectClass` | Handler Target | Default Policy |
|---|---|---|---|---|---|
| `calculator` | `CalculatorArgs` (`add`, `subtract`, `multiply`, `divide`) | `READ` | `PURE` | `_calculate` (in-process) | `DENY` unless configured in `agent_tool_permissions` |
| `execute_python` | `ExecutePythonArgs` (`code`, max `sandbox_max_source_bytes`) | `EXEC` | `NON_IDEMPOTENT` | `default_sandbox_runner.run()` | Escalates `ALLOW` to `ASK`; denied when `approval_callback=None` |

- `AuditLog` persistence is **mandatory and fail-closed**: if `create_audit_log()` fails, `AuditPersistenceError` aborts execution before the tool handler runs.

---

## 5. Docker Sandbox & C++ Process Supervision

Covers [sandbox.py](../aegisos/runtime/sandbox.py) (`SandboxRunner`), [Dockerfile.sandbox](../docker/Dockerfile.sandbox), and [supervisor.cpp](../native/supervisor.cpp).

### Execution & Process Tree

![Docker Sandbox and C++ Supervision](./images/05-sandbox-supervision.png)

### Two-Stage Image Build

![Sandbox Docker Build](./images/05-sandbox-docker-build.png)

- All limits (`sandbox_image`, `sandbox_cpus`, `sandbox_memory`, `sandbox_pids_limit`, `sandbox_timeout_seconds`, `sandbox_tmpfs_size`, `sandbox_max_output_bytes`) come from [config.py](../aegisos/config.py).
- Python runs with `-I` (isolated) and `-B` (no `.pyc` writes) reading code strictly from stdin (`-`). Signal exit codes use `128 + WTERMSIG(status)`.

---

## 6. Checkpointing & Crash Recovery

Based on [checkpoint/manager.py](../aegisos/checkpoint/manager.py), [react.py](../aegisos/runtime/react.py), and [recovery/engine.py](../aegisos/recovery/engine.py).

### Checkpoint Write Points & Schema v1

![Checkpoint Write Points](./images/06-checkpoint-write-points.png)

### Explicit Recovery Flow (`POST /executions/{execution_id}/recover`)

![Crash Recovery Flow](./images/06-crash-recovery-flow.png)

- Recovery is **explicit only** (`POST /executions/{execution_id}/recover`); automatic crash detection/retry and a manual resolution endpoint for halted `NON_IDEMPOTENT` pending operations are not implemented.

---

## 7. Memory Management & Semantic Retrieval

Covers [memory/manager.py](../aegisos/memory/manager.py), [memory/archival.py](../aegisos/memory/archival.py), and [memory/context.py](../aegisos/memory/context.py).

![Memory Management and Semantic Retrieval](./images/07-memory-retrieval.png)

- `assemble_context()` **is active** on every `ReActExecutor` call; `MemoryManager` is implemented and tested, but **not wired** into the default global `execution_handler`.
- Collections are isolated by embedding model (`aegisos_memory_{safe_model}`, max 63 chars). Archival storage uses local ChromaDB (`./chroma_db`); PostgreSQL `pgvector` is pending.

---

## 8. Scheduling & Concurrency Management

Covers the Clean Architecture scheduler under [aegisos/scheduler/](../aegisos/scheduler/) and concurrency guards across AegisOS.

![Scheduling and Concurrency Architecture](./images/08-scheduling-concurrency.png)

| Component | File | Mechanism | What It Protects |
|---|---|---|---|
| `AgentRuntimeManager` | [runtime/manager.py](../aegisos/runtime/manager.py) | `asyncio.Lock` | Prevents duplicate runtime creation and races on `_runtimes` |
| `RecoveryEngine` | [recovery/engine.py](../aegisos/recovery/engine.py) | `asyncio.Lock` + `_active_executions` set | Prevents concurrent recovery of the same `execution_id` |
| `ExecutionHandler` | [runtime/execution.py](../aegisos/runtime/execution.py) | 3-phase scoped `AsyncSession` | Closes DB session before LLM/Docker I/O; shielded cancel commit |
| `ChromaArchivalStore` | [memory/archival.py](../aegisos/memory/archival.py) | `asyncio.to_thread()` | Keeps synchronous ChromaDB I/O off the event loop |
| `SandboxRunner` | [runtime/sandbox.py](../aegisos/runtime/sandbox.py) | `gather()` + `wait_for()` + `shield()` | Concurrent bounded reads; guaranteed kill/remove on timeout/cancel |
| `FIFOScheduler` | [algorithms/fifo.py](../aegisos/scheduler/infrastructure/algorithms/fifo.py) | `asyncio.Queue` | Async-safe FIFO enqueue/dequeue |

- In [router.py](../aegisos/scheduler/presentation/router.py), `_engine = SchedulerEngine()` defaults to `FIFO`, so submitted tasks always enter the FIFO engine even if another algorithm name is passed. Queued tasks remain `PENDING` until a worker calls `engine.next_task()`.

---

## 9. Complete End-to-End Execution Flow

![Complete End-to-End Execution Flow](./images/09-end-to-end-flow.png)

- Covers agent creation/start, queued `/agents/{id}/executions` submission, synchronous `/agents/{id}/execute` loop with policy audit + checkpointing + sandbox supervision, and explicit `/executions/{id}/recover`.

---

## 10. Database Entity-Relationship Diagram

Actual SQLAlchemy 2.0 schema defined in [aegisos/database/models.py](../aegisos/database/models.py). SQLite enables `PRAGMA foreign_keys=ON` in [aegisos/database/session.py](../aegisos/database/session.py).

![Database Entity-Relationship Diagram](./images/10-database-erd.png)

| Non-SQL Store | Module | Structure | Status |
|---|---|---|---|
| `AgentRuntimeManager` | [runtime/manager.py](../aegisos/runtime/manager.py) | `dict[int, AgentRuntime]` keyed by `agent_id` | Implemented (in-memory) |
| `InMemoryTaskRepository` | [scheduler/infrastructure/repository.py](../aegisos/scheduler/infrastructure/repository.py) | `dict[UUID, Task]` (`agent_id: int`, optional `execution_id: int`) | Partially Implemented (in-memory) |
| `ChromaArchivalStore` | [memory/archival.py](../aegisos/memory/archival.py) | Collection `aegisos_memory_{embed_model}`, id `exec:{execution_id}` | Partially Implemented (opt-in) |
| PostgreSQL (`pgvector`) + Redis | [docker-compose.yml](../docker-compose.yml) | Provisioned via Docker Compose | Pending (not connected) |

---

## 11. Software Development Lifecycle

![Software Development Lifecycle](./images/11-software-development-lifecycle.png)

- Follows AegisOS's progression from [ROADMAP.md](../ROADMAP.md) and [ARCHITECTURE.md](../ARCHITECTURE.md) through Python (`aegisos/`) and C++ (`native/`) implementation, CI checks ([lint.yml](../.github/workflows/lint.yml), [tests.yml](../.github/workflows/tests.yml)), Docker packaging ([Dockerfile.sandbox](../docker/Dockerfile.sandbox), [docker-compose.yml](../docker-compose.yml)), and production/roadmap iteration.
