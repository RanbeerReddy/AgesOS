# AegisOS Architecture & Flow Diagrams

All 11 architecture diagrams and execution flows rendered as PNG images in [`images/`](./images/) directly from the **current implemented codebase** (Blocks 1–18, commit `8a82b05`).

Back to [README.md](./README.md) · File directory in [file-map.md](./file-map.md)

**Contents:** [1. System Architecture](#1-overall-system-architecture) · [2. Agent Lifecycle](#2-agent-lifecycle-state-machine) · [3. Execution & ReAct Loop](#3-task-execution--react-loop) · [4. Tool Registry, Auth & Approvals](#4-tool-registry-authorization--approvals) · [5. Docker Sandbox & C++ Supervisor](#5-docker-sandbox--pipe-isolated-c-supervisor) · [6. Checkpointing, Recovery & Resolution](#6-checkpointing-crash-recovery--manual-resolution) · [7. Memory & Retrieval](#7-memory-management--semantic-retrieval) · [8. Scheduling, Aging & Concurrency](#8-scheduling-priority-aging--concurrency) · [9. End-to-End Flow](#9-complete-end-to-end-execution-flow) · [10. Database ERD](#10-database-entity-relationship-diagram) · [11. Development & Verification Lifecycle](#11-development--verification-lifecycle)

**Color Legend:** Green = Implemented · Yellow = Partially Implemented · Gray (dashed) = Pending · Blue = External / Infra

---

## 1. Overall System Architecture

![Overall System Architecture](./images/01-system-architecture.png)

- **Active by default:** Electron desktop app, FastAPI loopback API with operator HMAC identity verification, `PRIORITY` scheduler with aging and background `_run_dispatcher()`, `ResourceLimiter`, 3-phase `ExecutionHandler`, `ReActExecutor`, `MemoryManager` wired into default handler, `ToolRegistry` wired with `approval_manager.request_approval`, pipe-isolated C++17 Docker sandbox, explicit recovery + operator manual resolution, and structured `execution_events` + `/system/metrics`.
- **Single-process scope:** `InMemoryTaskRepository`, `NoOpEventPublisher`, `ApprovalManager`, `AgentRuntimeManager`, and `RuntimeMetrics` are in-memory single-process stores. PostgreSQL (`pgvector`), Redis, distributed locking, and multi-agent planning remain pending.

---

## 2. Agent Lifecycle State Machine

Enforced by [lifecycle.py](../aegisos/runtime/lifecycle.py) (`AgentStatus`, `ALLOWED_TRANSITIONS`) and synchronized with [manager.py](../aegisos/runtime/manager.py) (`AgentRuntimeManager`, enforcing `max_runtimes`).

### State Transitions

![Agent Lifecycle States](./images/02-agent-lifecycle-states.png)

### Transition, Runtime Capacity & Dispatcher Interaction

![Agent Lifecycle Flow](./images/02-agent-lifecycle-flow.png)

| Endpoint | Valid Starting Status | Result Status | Runtime & Dispatcher Effect |
|---|---|---|---|
| `POST /agents` | — | `created` | No runtime created |
| `POST /agents/{id}/start` | `created` or `initializing` | `running` | Creates/updates `AgentRuntime` (subject to `max_runtimes`); queued tasks become eligible |
| `POST /agents/{id}/pause` | `running` | `paused` | Updates runtime status; queued tasks stay `PENDING` and are skipped |
| `POST /agents/{id}/resume` | `paused` | `running` | Updates runtime status; queued tasks become eligible again |
| `POST /agents/{id}/stop` | `initializing`, `running`, or `paused` | `stopped` | Removes `AgentRuntime`; queued tasks are cancelled by `dispatch_next()` |

---

## 3. Task Execution & ReAct Loop

Covers [execution.py](../aegisos/runtime/execution.py) (`ExecutionHandler`), [react.py](../aegisos/runtime/react.py) (`ReActExecutor`), [provider.py](../aegisos/llm/provider.py) (`OllamaProvider`), and [limits.py](../aegisos/runtime/limits.py) (`ResourceLimiter`).

![Task Execution and ReAct Loop](./images/03-execution-react-loop.png)

- `ExecutionHandler` **always** closes Phase 1 before any LLM, ChromaDB, or Docker I/O so no DB lock is held during slow calls.
- Default global `execution_handler` wires `OllamaProvider()`, `default_tool_registry`, `checkpoint_session_factory=async_session_factory`, and `default_memory_manager = MemoryManager()`.
- `POST /agents/{id}/execute` and `POST /agents/{id}/executions` both accept `memory_eligible: bool = False`.

---

## 4. Tool Registry, Authorization & Approvals

Based on [registry.py](../aegisos/tools/registry.py), [builtin.py](../aegisos/tools/builtin.py), and [policy.py](../aegisos/security/policy.py).

![Tool Registry and Authorization Flow](./images/04-tool-registry-authorization.png)

| Tool Name | Args Schema | `RiskLevel` | `EffectClass` | Handler Target | Default Policy |
|---|---|---|---|---|---|
| `calculator` | `CalculatorArgs` (`add`, `subtract`, `multiply`, `divide`) | `READ` | `PURE` | `_calculate` (in-process) | `DENY` unless configured in `agent_tool_permissions` |
| `execute_python` | `ExecutePythonArgs` (`code`, max `sandbox_max_source_bytes`) | `EXEC` | `NON_IDEMPOTENT` | `default_sandbox_runner.run()` | Escalates `ALLOW` to `ASK`; awaits single-use operator approval |

---

## 5. Docker Sandbox & Pipe-Isolated C++ Supervisor

Covers [sandbox.py](../aegisos/runtime/sandbox.py) (`SandboxRunner`), [Dockerfile.sandbox](../docker/Dockerfile.sandbox), and [supervisor.cpp](../native/supervisor.cpp).

### Execution, Pipe Isolation & Process Tree

![Docker Sandbox and C++ Supervision](./images/05-sandbox-supervision.png)

### Two-Stage Image Build

![Sandbox Docker Build](./images/05-sandbox-docker-build.png)

- All container limits come from [config.py](../aegisos/config.py). Signal exit codes follow `128 + WTERMSIG(status)`.
- Because the child's stderr goes through `err_pipe` and receives the `child: ` prefix, a sandboxed script printing `[supervisor] ...` cannot spoof CPU/RSS metrics.

---

## 6. Checkpointing, Crash Recovery & Manual Resolution

Based on [checkpoint/manager.py](../aegisos/checkpoint/manager.py), [react.py](../aegisos/runtime/react.py), and [recovery/engine.py](../aegisos/recovery/engine.py).

### ReAct Checkpoint Write Points & Schema v1

![Checkpoint Write Points](./images/06-checkpoint-write-points.png)

In addition to the 3 `ReActExecutor` write points above, `RecoveryEngine.resolve_uncertain()` persists resolution checkpoints with `last_step` set to `operator_aborted`, `operator_confirmed_completed`, or `operator_retry_authorized` (clearing `pending_operation`).

### Recovery & Operator Resolution Flow

![Crash Recovery Flow](./images/06-crash-recovery-flow.png)

---

## 7. Memory Management & Semantic Retrieval

Covers [memory/manager.py](../aegisos/memory/manager.py), [memory/archival.py](../aegisos/memory/archival.py), and [memory/context.py](../aegisos/memory/context.py).

![Memory Management and Semantic Retrieval](./images/07-memory-retrieval.png)

- `ChromaArchivalStore.close()` and `MemoryManager.close()` stop the underlying Chroma system and clear cache to avoid Windows `WinError 32` file locks.
- Archival indexing failure logs a warning and returns `False` without invalidating a `completed` execution.

---

## 8. Scheduling, Priority Aging & Concurrency

Covers [aegisos/scheduler/](../aegisos/scheduler/), `_run_dispatcher()` in [main.py](../aegisos/main.py), and [limits.py](../aegisos/runtime/limits.py).

![Scheduling and Concurrency Architecture](./images/08-scheduling-concurrency.png)

| Mechanism | File | Implementation | What It Protects |
|---|---|---|---|
| `PriorityScheduler` | [algorithms/priority.py](../aegisos/scheduler/infrastructure/algorithms/priority.py) | 4 `deque` queues + `aging_interval_seconds=30.0` | Priority ordering without starvation; `dequeue_matching()` skips paused agents |
| `FIFOScheduler` | [algorithms/fifo.py](../aegisos/scheduler/infrastructure/algorithms/fifo.py) | `deque` + `dequeue_matching()` | Async-safe FIFO without paused head-of-line blocking |
| `SchedulerEngine` | [engine.py](../aegisos/scheduler/infrastructure/engine.py) | Default `PRIORITY` in `router.py`, wakeup `Event`, `shutdown()` | Auto-cancels stopped/missing-agent tasks, tracks & cleanly cancels running tasks |
| `AgentRuntimeManager` | [runtime/manager.py](../aegisos/runtime/manager.py) | `asyncio.Lock` + `max_runtimes=5` | Prevents duplicate runtimes and bounds active runtime capacity |
| `ResourceLimiter` | [runtime/limits.py](../aegisos/runtime/limits.py) | `asyncio.Semaphore` (`LLM=2`, `Tool=2`) | Shared concurrency cap across chat, embeddings, and tools |
| `RecoveryEngine` | [recovery/engine.py](../aegisos/recovery/engine.py) | `asyncio.Lock` + `_active_executions` | Prevents concurrent recovery on the same `execution_id` |
| `ExecutionHandler` | [runtime/execution.py](../aegisos/runtime/execution.py) | 3-phase scoped sessions + shielded cancel | Never holds DB transaction across slow I/O |
| `ChromaArchivalStore` | [memory/archival.py](../aegisos/memory/archival.py) | `asyncio.to_thread()` | Keeps synchronous ChromaDB I/O off event loop |
| `SandboxRunner` | [runtime/sandbox.py](../aegisos/runtime/sandbox.py) | `gather()` + `wait_for()` + `shield()` | Bounded reads; guaranteed kill/remove on timeout/cancel |

---

## 9. Complete End-to-End Execution Flow

![Complete End-to-End Execution Flow](./images/09-end-to-end-flow.png)

---

## 10. Database Entity-Relationship Diagram

Actual SQLAlchemy 2.0 schema defined in [aegisos/database/models.py](../aegisos/database/models.py). SQLite enables `PRAGMA foreign_keys=ON` and runs `_migrate_sqlite()` in [aegisos/database/session.py](../aegisos/database/session.py).

![Database Entity-Relationship Diagram](./images/10-database-erd.png)

| Non-SQL Store | Module | Structure | Status |
|---|---|---|---|
| `AgentRuntimeManager` | [runtime/manager.py](../aegisos/runtime/manager.py) | `dict[int, AgentRuntime]` (capped by `max_runtimes`) | Implemented (in-memory) |
| `InMemoryTaskRepository` | [scheduler/infrastructure/repository.py](../aegisos/scheduler/infrastructure/repository.py) | `dict[UUID, Task]` | Partially Implemented (in-memory) |
| `ApprovalManager` | [security/policy.py](../aegisos/security/policy.py) | `dict[str, PendingApproval]` with TTL futures | Implemented (in-memory) |
| `RuntimeMetrics` | [observability/metrics.py](../aegisos/observability/metrics.py) | Counters, duration stats, `sandbox_by_execution` (latest 100) | Implemented (in-memory) |
| `ChromaArchivalStore` | [memory/archival.py](../aegisos/memory/archival.py) | Collection `aegisos_memory_{embed_model}`, id `exec:{id}` | Implemented (persistent local) |
| PostgreSQL (`pgvector`) + Redis | [docker-compose.yml](../docker-compose.yml) | Containerized services | Pending (not connected) |

---

## 11. Development & Verification Lifecycle

![Software Development Lifecycle](./images/11-software-development-lifecycle.png)
