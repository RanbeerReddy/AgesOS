# Complete Project File Map

Every source, config, infrastructure, doc, and test file in the repository, what it does, and how it connects to the rest of AegisOS.

Back to [README.md](./README.md) · See all flow diagrams in [architecture-and-flows.md](./architecture-and-flows.md)

## Module Connection Overview

![Module Connection Overview](./images/module-connections.png)

---

## Application Entry & Configuration

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/\_\_init\_\_.py](../aegisos/__init__.py) | Implemented | Empty root package marker for `aegisos`. |
| [aegisos/config.py](../aegisos/config.py) | Implemented | Defines `Settings(BaseSettings)` (`pydantic-settings`, reads `.env`, `extra="ignore"`) and module singleton `settings`. Covers app/server, DB/Redis URLs, Ollama chat & embed settings, reasoning limits, `agent_tool_permissions`, sandbox limits, memory limits, and context token budgets. Imported by `session.py`, `provider.py`, `archival.py`, `context.py`, `memory/manager.py`, `react.py`, `sandbox.py`, `policy.py`, `tools/builtin.py`, and `main.py`. |
| [aegisos/main.py](../aegisos/main.py) | Implemented | Creates FastAPI `app` with `lifespan` (`init_db()` on startup, `engine.dispose()` on shutdown), mounts `aegisos.api.routes.router` and `aegisos.scheduler.presentation.router.router`, and exposes `GET /health`. Does not mount `/metrics`. |

## API Layer (`aegisos/api/`)

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/api/\_\_init\_\_.py](../aegisos/api/__init__.py) | Implemented | Re-exports `router` from `routes.py`. |
| [aegisos/api/schemas.py](../aegisos/api/schemas.py) | Implemented | Pydantic request/response models: `AgentCreate`, `AgentResponse`, `ExecutionCreate`, `ExecutionResponse`, `RuntimesResponse`, `RecoveryResponse`. |
| [aegisos/api/routes.py](../aegisos/api/routes.py) | Implemented | Exposes REST routes for agents (`POST/GET /agents`, `GET /agents/{id}`), executions (`POST/GET /agents/{id}/executions`, `GET /executions/{id}`), lifecycle (`POST /agents/{id}/start\|pause\|resume\|stop`), synchronous execution (`POST /agents/{id}/execute`), crash recovery (`POST /executions/{id}/recover`), and active runtimes (`GET /system/runtimes`). Uses FastAPI `Depends` for DB sessions, `ExecutionHandler`, `RecoveryEngine`, and shared scheduler providers. |

## Database Layer (`aegisos/database/`)

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/database/\_\_init\_\_.py](../aegisos/database/__init__.py) | Implemented | Re-exports ORM models (`Agent`, `AuditLog`, `Base`, `Checkpoint`, `Execution`, `ExecutionStatus`), session helpers, and CRUD operations. |
| [aegisos/database/models.py](../aegisos/database/models.py) | Implemented | SQLAlchemy 2.0 ORM definitions (`Base`, `Agent`, `Execution`, `AuditLog`, `Checkpoint`) and `ExecutionStatus` enum (`queued`, `running`, `completed`, `failed`, `cancelled`). |
| [aegisos/database/session.py](../aegisos/database/session.py) | Implemented | Builds async SQLAlchemy engine via `create_db_engine()`, enables `PRAGMA foreign_keys=ON` for SQLite connections, creates global `engine` and `async_session_factory`, provides `init_db()` and `get_session()`. |
| [aegisos/database/operations.py](../aegisos/database/operations.py) | Implemented | Async CRUD functions: `create_agent`, `get_agent`, `list_agents`, `create_execution`, `get_execution`, `list_executions_by_agent`, and `create_audit_log`. |

## Runtime Core (`aegisos/runtime/`)

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/runtime/\_\_init\_\_.py](../aegisos/runtime/__init__.py) | Implemented | Re-exports lifecycle, runtime manager, and execution handler symbols. |
| [aegisos/runtime/manager.py](../aegisos/runtime/manager.py) | Implemented | In-memory `AgentRuntime` dataclass and `AgentRuntimeManager` singleton (`runtime_manager`) guarded by `asyncio.Lock` (`create_runtime`, `get_runtime`, `remove_runtime`, `active_count`, `active_agent_ids`). |
| [aegisos/runtime/lifecycle.py](../aegisos/runtime/lifecycle.py) | Implemented | `AgentStatus` enum, `ALLOWED_TRANSITIONS` map, `AgentNotFoundError`, `InvalidTransitionError`, `transition_agent`, `start_agent`, `pause_agent`, `resume_agent`, `stop_agent`, and `_sync_runtime` linking DB status with `AgentRuntimeManager`. |
| [aegisos/runtime/execution.py](../aegisos/runtime/execution.py) | Partially Implemented | `Executor` protocol, `ExecutionHandler` with 3-phase scoped DB sessions (validate/mark RUNNING -> close session -> execute -> fresh session finalize), optional `memory_eligible` indexing. Default global `execution_handler` wires `OllamaProvider`, `default_tool_registry`, and `checkpoint_session_factory`, **but does not pass `memory_manager` yet**. |
| [aegisos/runtime/react.py](../aegisos/runtime/react.py) | Implemented | `ToolExecutor` protocol and `ReActExecutor` with `execute()`, `resume()`, bounded timeout (`asyncio.wait_for`), max iterations, `assemble_context()`, tool schema discovery, `before_execute` non-idempotent checkpointing, and `PermissionDeniedError` observation feedback. |
| [aegisos/runtime/sandbox.py](../aegisos/runtime/sandbox.py) | Implemented | `SandboxError`, `SandboxResult`, `_parse_supervisor_metrics()`, and `SandboxRunner` (`default_sandbox_runner`) executing code via `docker create` + `docker start -a -i` with hardened isolation flags, bounded stdout/stderr reading, timeout/cancel kill, and forced container removal. |

## LLM, Tools, Security, Checkpointing, Recovery, Memory

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/llm/provider.py](../aegisos/llm/provider.py) | Implemented | `ToolCall`, `LLMResponse`, `LLMProviderError`, `LLMProvider` protocol, and `OllamaProvider` calling Ollama `POST /api/chat` via `httpx.AsyncClient` with optional `tools` payload and response validation. |
| [aegisos/tools/registry.py](../aegisos/tools/registry.py) | Partially Implemented | `RiskLevel`, `EffectClass`, `ToolDefinition`, and `ToolRegistry` (registration, policy-filtered `list_tools()`, schema validation, `PolicyEngine` evaluation, optional `ApprovalCallback`, mandatory `AuditLog` persistence, `before_execute` hook, sync/async handler dispatch). Default `approval_callback` is `None`. |
| [aegisos/tools/builtin.py](../aegisos/tools/builtin.py) | Implemented | Defines `calculator` (`READ`, `PURE`) and `execute_python` (`EXEC`, `NON_IDEMPOTENT`, delegates to `default_sandbox_runner`), plus `create_default_registry()` and `default_tool_registry`. |
| [aegisos/security/policy.py](../aegisos/security/policy.py) | Implemented | `PolicyDecision` (`ALLOW`, `DENY`, `ASK`), `ExecutionContext`, `PolicyResult`, `ApprovalRequest`, `ApprovalCallback`, `PermissionDeniedError`, `AuditPersistenceError`, and fail-closed `PolicyEngine` (escalates `EXEC` + `ALLOW` to `ASK`). |
| [aegisos/checkpoint/manager.py](../aegisos/checkpoint/manager.py) | Implemented | `CHECKPOINT_SCHEMA_VERSION = 1`, `validate_checkpoint_state()`, transactional `save_checkpoint()`, and `load_latest_checkpoint()` ordered by `(step_number DESC, id DESC)`. |
| [aegisos/recovery/engine.py](../aegisos/recovery/engine.py) | Implemented | `RecoveryEngine` singleton (`recovery_engine`) with per-execution `_active_executions` lock guard, terminal-state/agent-running/non-idempotent-op checks, `ReActExecutor.resume()`, and DI getters used by `POST /executions/{execution_id}/recover`. |
| [aegisos/memory/archival.py](../aegisos/memory/archival.py) | Implemented | `EmbeddingError`, `ArchivalMemoryError`, `EmbeddingClient` protocol, `OllamaEmbeddingClient` (`POST /api/embed`), and `ChromaArchivalStore` (lazy `chromadb.PersistentClient`, `asyncio.to_thread` upsert/query filtered by `agent_id` and `embed_model`). |
| [aegisos/memory/context.py](../aegisos/memory/context.py) | Implemented | `ContextBudgetError`, conservative char-based `estimate_tokens()`, tool-turn grouping (`_group_turns()`), untrusted memory prefixing, and `assemble_context()` dropping memories/oldest middle turns to stay within `max_tokens - reserved_output_tokens`. |
| [aegisos/memory/manager.py](../aegisos/memory/manager.py) | Partially Implemented | `MemoryManager` combining SQLite recent completed executions with ChromaDB semantic hits (fallback on archival errors, deduplicated, capped by `max_combined`) and `index_execution()`. Not wired into default global `execution_handler` yet. |

## Scheduler Module (`aegisos/scheduler/`)

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/scheduler/\_\_init\_\_.py](../aegisos/scheduler/__init__.py) | Implemented | Package marker for the Scheduler bounded context. |
| [aegisos/scheduler/domain/\_\_init\_\_.py](../aegisos/scheduler/domain/__init__.py) | Implemented | Re-exports domain models, events, and exceptions. |
| [aegisos/scheduler/domain/models.py](../aegisos/scheduler/domain/models.py) | Implemented | `TaskStatus`, `SchedulerAlgorithm`, `TaskPriority`, and `Task` Pydantic model (`id: UUID`, `agent_id: int`, optional `execution_id: int`, state transition helpers, `duration_ms`). |
| [aegisos/scheduler/domain/events.py](../aegisos/scheduler/domain/events.py) | Implemented | Frozen event dataclasses: `DomainEvent`, `TaskQueued`, `TaskStarted`, `TaskCompleted`, `TaskFailed`, `TaskCancelled`. |
| [aegisos/scheduler/domain/exceptions.py](../aegisos/scheduler/domain/exceptions.py) | Implemented | `SchedulerError`, `TaskNotFoundError`, `TaskAlreadyExistsError`, `QueueFullError`, `InvalidTaskTransitionError`, `UnsupportedAlgorithmError`. |
| [aegisos/scheduler/application/\_\_init\_\_.py](../aegisos/scheduler/application/__init__.py) | Implemented | Re-exports interfaces and use cases. |
| [aegisos/scheduler/application/interfaces.py](../aegisos/scheduler/application/interfaces.py) | Implemented | Abstract ports: `ITaskRepository`, `ISchedulerEngine`, `IEventPublisher`, `IMetricsRecorder`. |
| [aegisos/scheduler/application/use_cases.py](../aegisos/scheduler/application/use_cases.py) | Implemented | `SubmitTaskUseCase`, `GetTaskUseCase`, `ListTasksUseCase`, `CancelTaskUseCase`, `GetSchedulerStatsUseCase`. |
| [aegisos/scheduler/infrastructure/\_\_init\_\_.py](../aegisos/scheduler/infrastructure/__init__.py) | Implemented | Re-exports infrastructure adapters. |
| [aegisos/scheduler/infrastructure/algorithms/\_\_init\_\_.py](../aegisos/scheduler/infrastructure/algorithms/__init__.py) | Implemented | Re-exports scheduling algorithm base class and implementations. |
| [aegisos/scheduler/infrastructure/algorithms/base.py](../aegisos/scheduler/infrastructure/algorithms/base.py) | Implemented | `BaseSchedulingAlgorithm` ABC (`enqueue`, `dequeue`, `remove`, `size`, `name`). |
| [aegisos/scheduler/infrastructure/algorithms/fifo.py](../aegisos/scheduler/infrastructure/algorithms/fifo.py) | Implemented | `FIFOScheduler` backed by `asyncio.Queue` and `_task_ids` set. |
| [aegisos/scheduler/infrastructure/algorithms/priority.py](../aegisos/scheduler/infrastructure/algorithms/priority.py) | Implemented | `PriorityScheduler` backed by a sorted list of `(-priority, seq, task)`. |
| [aegisos/scheduler/infrastructure/algorithms/round_robin.py](../aegisos/scheduler/infrastructure/algorithms/round_robin.py) | Implemented | `RoundRobinScheduler` backed by `collections.deque`. |
| [aegisos/scheduler/infrastructure/engine.py](../aegisos/scheduler/infrastructure/engine.py) | Partially Implemented | `SchedulerEngine` wrapping one algorithm chosen at construction time (default `FIFO`). `next_task()` is implemented but no background worker calls it yet. |
| [aegisos/scheduler/infrastructure/repository.py](../aegisos/scheduler/infrastructure/repository.py) | Partially Implemented | `InMemoryTaskRepository` dict store (non-persistent, single-process). |
| [aegisos/scheduler/infrastructure/publisher.py](../aegisos/scheduler/infrastructure/publisher.py) | Partially Implemented | `NoOpEventPublisher` logging events at `DEBUG` (placeholder for Redis event bus). |
| [aegisos/scheduler/infrastructure/metrics.py](../aegisos/scheduler/infrastructure/metrics.py) | Partially Implemented | `PrometheusMetrics` if `prometheus_client` is installed, else `_NoOpMetrics`. `/metrics` endpoint is not mounted in `main.py`. |
| [aegisos/scheduler/presentation/\_\_init\_\_.py](../aegisos/scheduler/presentation/__init__.py) | Implemented | Re-exports scheduler router. |
| [aegisos/scheduler/presentation/schemas.py](../aegisos/scheduler/presentation/schemas.py) | Implemented | `SubmitTaskRequest`, `TaskResponse`, `TaskListResponse`, `SchedulerStatsResponse`, `SchedulerHealthResponse`. |
| [aegisos/scheduler/presentation/router.py](../aegisos/scheduler/presentation/router.py) | Partially Implemented | `/scheduler` router (`POST/GET /tasks`, `GET/DELETE /tasks/{task_id}`, `GET /stats`, `GET /health`) and module-level singleton DI providers (`_engine = SchedulerEngine()` always uses `FIFO`). |

## Native & Container Files

| File | Status | Purpose & Connections |
|---|---|---|
| [native/supervisor.cpp](../native/supervisor.cpp) | Implemented | C++17 child-process supervisor compiled into the sandbox image. Forwards `SIGTERM`/`SIGINT`, forks and execs `/usr/local/bin/python3 -I -B -`, calls `wait4()` with `rusage`, and writes `[supervisor] exit_code=... signal=... user_cpu_s=... sys_cpu_s=... max_rss_kb=...` to stderr. |
| [docker/Dockerfile.sandbox](../docker/Dockerfile.sandbox) | Implemented | Two-stage build: compiles `native/supervisor.cpp` in `gcc:13-bookworm`, copies binary into `python:3.12-slim-bookworm`, adds non-root `sandbox` user (UID `10001`), sets `ENTRYPOINT ["/usr/local/bin/supervisor"]`. |
| [docker-compose.yml](../docker-compose.yml) | Pending | Defines `postgres` (`ankane/pgvector:v0.5.1`) and `redis` (`redis:7-alpine`) services; neither is used by the default SQLite/in-memory runtime yet. |

## Tests (`tests/`)

| File | Status | What It Tests |
|---|---|---|
| [tests/unit/test_config.py](../tests/unit/test_config.py) | Implemented | `Settings` defaults and environment variable overrides. |
| [tests/unit/runtime/test_manager.py](../tests/unit/runtime/test_manager.py) | Implemented | `AgentRuntimeManager` CRUD, duplicate prevention, and concurrent creation. |
| [tests/unit/scheduler/test_algorithms.py](../tests/unit/scheduler/test_algorithms.py) | Implemented | `FIFOScheduler`, `PriorityScheduler`, and `RoundRobinScheduler` ordering/removal. |
| [tests/unit/scheduler/test_use_cases.py](../tests/unit/scheduler/test_use_cases.py) | Implemented | All 5 scheduler use cases with mocked ports. |
| [tests/integration/test_health.py](../tests/integration/test_health.py) | Implemented | `GET /health`. |
| [tests/integration/test_database.py](../tests/integration/test_database.py) | Implemented | Table creation, startup init, agent/execution CRUD, SQLite FK enforcement. |
| [tests/integration/test_api.py](../tests/integration/test_api.py) | Implemented | Agent/execution endpoints, 404/422 errors, linked scheduler task enqueue & cancel. |
| [tests/integration/test_runtime.py](../tests/integration/test_runtime.py) | Implemented | `GET /system/runtimes`. |
| [tests/integration/test_lifecycle.py](../tests/integration/test_lifecycle.py) | Implemented | Lifecycle state transitions, runtime sync, and `/start`, `/pause`, `/resume`, `/stop`. |
| [tests/integration/test_execution.py](../tests/integration/test_execution.py) | Implemented | `ExecutionHandler` success/fail/cancel/conflict and `POST /agents/{id}/execute`. |
| [tests/integration/test_llm_react.py](../tests/integration/test_llm_react.py) | Implemented | `OllamaProvider` (mock transport) and `ReActExecutor` loop/timeouts/errors. |
| [tests/integration/test_policy.py](../tests/integration/test_policy.py) | Implemented | `PolicyEngine` rules, `EXEC` -> `ASK` escalation, approval callback, audit log failures. |
| [tests/integration/test_tools.py](../tests/integration/test_tools.py) | Implemented | `ToolRegistry` validation, permission filtering, `calculator`, `execute_python` dispatch. |
| [tests/integration/test_sandbox.py](../tests/integration/test_sandbox.py) | Implemented | `SandboxRunner` arg/metric parsing + real Docker test (skipped if image/daemon unavailable). |
| [tests/integration/test_recovery.py](../tests/integration/test_recovery.py) | Implemented | Checkpoint validation, non-idempotent op refusal, concurrency conflict, `POST /executions/{id}/recover`. |
| [tests/integration/test_memory.py](../tests/integration/test_memory.py) | Implemented | `OllamaEmbeddingClient`, `ChromaArchivalStore`, `MemoryManager` fallback/dedup, `assemble_context()` budgets. |

## Project Config, CI, Docs & Placeholders

| File | Status | Purpose |
|---|---|---|
| [pyproject.toml](../pyproject.toml) | Implemented | Package metadata (`aegisos`), Python `>=3.12`, runtime & dev deps, `pytest` `pythonpath = ["."]`. Note: `chromadb` is in `requirements.txt` but not yet mirrored here. |
| [requirements.txt](../requirements.txt) | Implemented | Pinned pip dependencies including `chromadb==1.5.9`, `httpx==0.29.0`, `pydantic-settings==2.16.4`, `sqlalchemy[asyncio]==2.1.10`. |
| [.env](../.env) / [.env.example](../.env.example) | Implemented | Local and example environment variable defaults. |
| [.gitignore](../.gitignore) | Implemented | Ignores caches, virtualenvs, `.env`, `*.db`, etc. (`.vs/` not yet listed). |
| [.python-version](../.python-version) | Implemented | Pinned local Python version for `uv`. |
| [.agents/AGENTS.md](../.agents/AGENTS.md) | Implemented | Repository coding standards and constraints for agents. |
| [.github/workflows/lint.yml](../.github/workflows/lint.yml) | Partially Implemented | CI workflow calling `hatch run ruff check .` and `hatch run mypy aegisos` (uses Python 3.11 / `hatch` while `pyproject.toml` targets `uv_build` and Python `>=3.12`). |
| [.github/workflows/tests.yml](../.github/workflows/tests.yml) | Partially Implemented | CI workflow running `hatch run pytest` against Postgres & Redis services. |
| [README.md](../README.md) | Partially Implemented | Project overview; slightly outdated note stating scheduler router is not mounted. |
| [ARCHITECTURE.md](../ARCHITECTURE.md) | Partially Implemented | Architecture doc predating tools, policy, sandbox, checkpointing, recovery, and memory. |
| [ROADMAP.md](../ROADMAP.md) | Partially Implemented | Long-term 10-phase roadmap; checklist items not yet updated for Phases 1–6 progress. |
| [docs/research/AgesOS_paper.pdf](../docs/research/AgesOS_paper.pdf) | Implemented | Research paper reference PDF. |
| [docs/OVERVIEW.md](../docs/OVERVIEW.md) | Pending | Empty placeholder file. |
| [scripts/seed.py](../scripts/seed.py) | Pending | Empty placeholder file. |
