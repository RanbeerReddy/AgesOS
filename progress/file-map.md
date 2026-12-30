# Complete Project File Map

Every current source, native, container, desktop, benchmark, test, CI, config, doc, and progress file in the repository (Blocks 1–18, commit `8a82b05`).

Back to [README.md](./README.md) · See all flow diagrams in [architecture-and-flows.md](./architecture-and-flows.md)

## Module Connection Overview

![Module Connection Overview](./images/module-connections.png)

---

## Application Entry & Configuration

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/\_\_init\_\_.py](../aegisos/__init__.py) | Implemented | Root package marker for `aegisos`. |
| [aegisos/config.py](../aegisos/config.py) | Implemented | `Settings(BaseSettings)` (`pydantic-settings`, reads `.env`, `extra="ignore"`) and singleton `settings`. Covers app/server, DB/Redis URLs, Ollama chat/embed settings, reasoning limits, `agent_tool_permissions`, sandbox limits, memory/context budgets, `aging_interval_seconds` (`30.0`), `max_runtimes` (`5`), `max_concurrent_llm_calls` (`2`), `max_concurrent_tool_calls` (`2`), `approval_timeout_seconds` (`120.0`), `operator_token`, and `operator_token_path` (`./.aegisos_operator_token`). |
| [aegisos/main.py](../aegisos/main.py) | Implemented | Creates FastAPI `app` with `lifespan` (`init_db()`, `init_operator_token()`, starts `_run_dispatcher()` background task, shuts down scheduler & disposes DB engine on exit). Mounts `aegisos.api.routes.router` and `aegisos.scheduler.presentation.router.router`. Exposes `GET /health` (with `X-AegisOS-Service: aegisos` header) and `GET /system/identity?nonce=...` (HMAC-SHA256 identity proof). |

## API Layer (`aegisos/api/`)

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/api/\_\_init\_\_.py](../aegisos/api/__init__.py) | Implemented | Re-exports `router` from `routes.py`. |
| [aegisos/api/schemas.py](../aegisos/api/schemas.py) | Implemented | Pydantic schemas: `AgentCreate`, `AgentResponse`, `ExecutionCreate` (incl. `memory_eligible`, `priority` `0..3`), `ExecutionResponse`, `RuntimesResponse`, `RecoveryResponse`, `SchedulerStatusResponse`, `ExecutionEventResponse`, `PaginatedExecutionsResponse`, `AuditLogResponse`, `PaginatedAuditResponse`, `ApprovalResponse`, `ResolutionRequest`. |
| [aegisos/api/routes.py](../aegisos/api/routes.py) | Implemented | REST API router with `require_operator` (`X-Operator-Token`) guard. Routes: agents (`POST/GET /agents`, `GET /agents/{id}`), lifecycle (`POST /agents/{id}/{start\|pause\|resume\|stop}`), executions (`POST/GET /agents/{id}/executions`, `POST /agents/{id}/execute`, `GET /executions` paginated/filtered, `GET /executions/{id}`, `GET /executions/{id}/events`, `POST /executions/{id}/cancel`, `POST /executions/{id}/recover`, operator `POST /executions/{id}/resolve`), system (`GET /system/{runtimes\|scheduler\|metrics\|audit\|config}`), and operator approvals (`GET /approvals`, `POST /approvals/{request_id}/{approve\|reject}`). |

## Database Layer (`aegisos/database/`)

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/database/\_\_init\_\_.py](../aegisos/database/__init__.py) | Implemented | Re-exports ORM models (`Base`, `Agent`, `Execution`, `ExecutionStatus`, `AuditLog`, `Checkpoint`, `ExecutionEvent`), session helpers, and CRUD functions. |
| [aegisos/database/models.py](../aegisos/database/models.py) | Implemented | SQLAlchemy 2.0 ORM definitions for 5 tables: `agents`, `executions` (with `memory_eligible: bool`), `audit_logs`, `checkpoints`, and `execution_events`, plus `ExecutionStatus` (`queued`, `running`, `completed`, `failed`, `cancelled`). |
| [aegisos/database/session.py](../aegisos/database/session.py) | Implemented | Builds async engine via `create_db_engine()`, enables `PRAGMA foreign_keys=ON` for SQLite, defines idempotent `_migrate_sqlite()` (adds `executions.memory_eligible` if missing), exposes `engine`, `async_session_factory`, `init_db()`, and `get_session()`. |
| [aegisos/database/operations.py](../aegisos/database/operations.py) | Implemented | Async CRUD & pagination helpers: `create_agent`, `get_agent`, `list_agents`, `create_execution`, `get_execution`, `list_executions_by_agent`, `list_executions_paginated`, `list_audit_logs_paginated`, and `create_audit_log`. |

## Runtime Core (`aegisos/runtime/`)

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/runtime/\_\_init\_\_.py](../aegisos/runtime/__init__.py) | Implemented | Re-exports lifecycle, runtime manager, and execution handler symbols. |
| [aegisos/runtime/manager.py](../aegisos/runtime/manager.py) | Implemented | In-memory `AgentRuntime` dataclass and `AgentRuntimeManager` singleton (`runtime_manager`) guarded by `asyncio.Lock`, enforcing `max_runtimes` capacity (`settings.max_runtimes`). |
| [aegisos/runtime/lifecycle.py](../aegisos/runtime/lifecycle.py) | Implemented | `AgentStatus` FSM (`created -> initializing -> running <-> paused -> stopped`), `ALLOWED_TRANSITIONS`, `AgentNotFoundError`, `InvalidTransitionError`, `transition_agent`, `start_agent`, `pause_agent`, `resume_agent`, `stop_agent`, and `_sync_runtime`. |
| [aegisos/runtime/limits.py](../aegisos/runtime/limits.py) | Implemented | `ResourceLimiter` singleton (`resource_limiter`) exposing shared `asyncio.Semaphore` guards (`acquire_llm()`, `acquire_tool()`) and `snapshot()` counters for active LLM/tool calls. |
| [aegisos/runtime/execution.py](../aegisos/runtime/execution.py) | Implemented | `Executor` protocol and `ExecutionHandler` with 3-phase scoped DB sessions, active task cancellation tracking (`cancel()`), `runtime_metrics.track_execution()`, `EventType` recording, and optional `memory_eligible` archival indexing. Default `execution_handler` wires `OllamaProvider`, `default_tool_registry`, `checkpoint_session_factory`, and `default_memory_manager`. |
| [aegisos/runtime/react.py](../aegisos/runtime/react.py) | Implemented | `ToolExecutor` protocol and `ReActExecutor` with `execute()`, `resume()` (deadline budget enforcement), max iterations, `MemoryManager` retrieval + `assemble_context()`, `EventType` recording (`MEMORY_RETRIEVED`, `MODEL_CALLED`, `TOOL_REQUESTED`, `TOOL_COMPLETED`, `CHECKPOINT_CREATED`), `before_execute` non-idempotent checkpointing, and `PermissionDeniedError` observation feedback. |
| [aegisos/runtime/sandbox.py](../aegisos/runtime/sandbox.py) | Implemented | `SandboxError`, `SandboxResult`, `current_execution_id` `ContextVar`, hardened `_parse_supervisor_metrics()` (validates `child: ` prefix and single trailing `[supervisor]` line against spoofing), and `SandboxRunner` (`default_sandbox_runner`) recording telemetry into `runtime_metrics`. Runs `docker create` + `docker start -a -i` with `--network=none`, `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, CPU/RAM/PID/tmpfs limits, UID `10001`, bounded reads, and shielded cleanup. |

## LLM, Tools, Security, Checkpointing, Recovery, Memory & Observability

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/llm/provider.py](../aegisos/llm/provider.py) | Implemented | `ToolCall`, `LLMResponse`, `LLMProviderError`, `LLMProvider` protocol, and `OllamaProvider` (`POST /api/chat`) guarded by `ResourceLimiter.acquire_llm()` and recording `model_request` duration. |
| [aegisos/tools/registry.py](../aegisos/tools/registry.py) | Implemented | `RiskLevel`, `EffectClass`, `ToolDefinition`, and `ToolRegistry` (registration, policy-filtered `list_tools()`, Pydantic validation, `PolicyEngine`, `ApprovalCallback`, mandatory fail-closed `AuditLog`, `POLICY_ALLOWED`/`POLICY_DENIED` events, `before_execute` hook, `current_execution_id` ContextVar, `ResourceLimiter.acquire_tool()`, and `tool_execution` duration). |
| [aegisos/tools/builtin.py](../aegisos/tools/builtin.py) | Implemented | `calculator` (`READ`, `PURE`) and `execute_python` (`EXEC`, `NON_IDEMPOTENT`, delegates to `default_sandbox_runner`), `create_default_registry()`, and `default_tool_registry` wired with `approval_callback=approval_manager.request_approval`. |
| [aegisos/security/policy.py](../aegisos/security/policy.py) | Implemented | `PolicyDecision` (`ALLOW`/`DENY`/`ASK`), `ExecutionContext`, `PolicyResult`, `ApprovalRequest`, `ApprovalCallback`, `PendingApproval`, `ApprovalManager` singleton (`approval_manager`, TTL expiration, single-use resolve), fail-closed `PolicyEngine` (`EXEC` + `ALLOW` -> `ASK`), `init_operator_token()`, `verify_operator_token()`, and `compute_identity_hmac()`. |
| [aegisos/checkpoint/manager.py](../aegisos/checkpoint/manager.py) | Implemented | `CHECKPOINT_SCHEMA_VERSION = 1`, `validate_checkpoint_state()`, transactional `save_checkpoint()`, and `load_latest_checkpoint()` ordered by `(step_number DESC, id DESC)`. |
| [aegisos/recovery/engine.py](../aegisos/recovery/engine.py) | Implemented | `RecoveryEngine` singleton (`recovery_engine`) with per-execution `_active_executions` lock, active task `cancel()`, `recover()` (guards terminal/non-running/non-idempotent pending ops), `resolve_uncertain()` (`confirm_completed`, `authorize_retry` with `acknowledge_uncertainty`, `abort`), `RECOVERY_STARTED` events, `runtime_metrics`, and DI getters. |
| [aegisos/memory/archival.py](../aegisos/memory/archival.py) | Implemented | `EmbeddingError`, `ArchivalMemoryError`, `EmbeddingClient`, `OllamaEmbeddingClient` (`POST /api/embed`, guarded by `ResourceLimiter.acquire_llm()`), and `ChromaArchivalStore` (lazy `PersistentClient`, `asyncio.to_thread`, metadata filtering by `agent_id` + `embed_model`, `.close()` for clean Windows teardown). |
| [aegisos/memory/context.py](../aegisos/memory/context.py) | Implemented | `ContextBudgetError`, conservative char-based `estimate_tokens()`, `_group_turns()`, untrusted memory prefixing, and `assemble_context()` enforcing `max_tokens - reserved_output_tokens` and `memory_budget_tokens`. |
| [aegisos/memory/manager.py](../aegisos/memory/manager.py) | Implemented | `MemoryManager` combining SQLite recent eligible executions with ChromaDB semantic hits (fallback on archival errors, deduped, capped by `max_combined`), `index_execution()`, `memory_retrieval` timing, and `.close()`. Wired into default `execution_handler` and `ReActExecutor`. |
| [aegisos/observability/events.py](../aegisos/observability/events.py) | Implemented | `EventType` (13 structured event types), `sanitize_details()` redacting sensitive keys (`api_key`, `secret`, `password`, `token`, `prompt`, `messages`, `reasoning`, `arguments`, `memory_content`, `content`, `task_input`, `task_output`), best-effort `record_event()`, and `list_execution_events()`. |
| [aegisos/observability/metrics.py](../aegisos/observability/metrics.py) | Implemented | `RuntimeMetrics` singleton (`runtime_metrics`) tracking scheduled/direct/recovery execution counts, recovery attempts, duration stats (`model_request`, `tool_execution`, `memory_retrieval`, `sandbox_execution`), `last_sandbox`, bounded `sandbox_by_execution` (latest 100 runs), and DB-backed `snapshot()`. |

## Scheduler Module (`aegisos/scheduler/`)

| File | Status | Purpose & Connections |
|---|---|---|
| [aegisos/scheduler/\_\_init\_\_.py](../aegisos/scheduler/__init__.py) | Implemented | Package marker for the Scheduler bounded context. |
| [aegisos/scheduler/domain/\_\_init\_\_.py](../aegisos/scheduler/domain/__init__.py) | Implemented | Re-exports domain models, events, and exceptions. |
| [aegisos/scheduler/domain/models.py](../aegisos/scheduler/domain/models.py) | Implemented | `TaskStatus`, `SchedulerAlgorithm`, `TaskPriority` (`0=CRITICAL..3=LOW`), and `Task` Pydantic model (`id: UUID`, `agent_id: int`, optional `execution_id: int`, `priority` `0..3`, transition helpers, `duration_ms`). |
| [aegisos/scheduler/domain/events.py](../aegisos/scheduler/domain/events.py) | Implemented | Frozen event dataclasses: `DomainEvent`, `TaskQueued`, `TaskStarted`, `TaskCompleted`, `TaskFailed`, `TaskCancelled`. |
| [aegisos/scheduler/domain/exceptions.py](../aegisos/scheduler/domain/exceptions.py) | Implemented | `SchedulerError`, `TaskNotFoundError`, `TaskAlreadyExistsError`, `QueueFullError`, `InvalidTaskTransitionError`, `UnsupportedAlgorithmError`. |
| [aegisos/scheduler/application/\_\_init\_\_.py](../aegisos/scheduler/application/__init__.py) | Implemented | Re-exports interfaces and use cases. |
| [aegisos/scheduler/application/interfaces.py](../aegisos/scheduler/application/interfaces.py) | Implemented | Abstract ports: `ITaskRepository`, `ISchedulerEngine`, `IEventPublisher`, `IMetricsRecorder`. |
| [aegisos/scheduler/application/use_cases.py](../aegisos/scheduler/application/use_cases.py) | Implemented | `SubmitTaskUseCase`, `GetTaskUseCase`, `ListTasksUseCase`, `CancelTaskUseCase`, `GetSchedulerStatsUseCase`. |
| [aegisos/scheduler/infrastructure/\_\_init\_\_.py](../aegisos/scheduler/infrastructure/__init__.py) | Implemented | Re-exports infrastructure adapters. |
| [aegisos/scheduler/infrastructure/algorithms/\_\_init\_\_.py](../aegisos/scheduler/infrastructure/algorithms/__init__.py) | Implemented | Re-exports scheduling algorithm base class and implementations. |
| [aegisos/scheduler/infrastructure/algorithms/base.py](../aegisos/scheduler/infrastructure/algorithms/base.py) | Implemented | `BaseSchedulingAlgorithm` ABC (`enqueue`, `dequeue`, `remove`, `size`, `name`). |
| [aegisos/scheduler/infrastructure/algorithms/fifo.py](../aegisos/scheduler/infrastructure/algorithms/fifo.py) | Implemented | `FIFOScheduler` backed by `collections.deque` with `dequeue_matching(predicate)` and `snapshot()` (prevents paused head-of-line blocking). |
| [aegisos/scheduler/infrastructure/algorithms/priority.py](../aegisos/scheduler/infrastructure/algorithms/priority.py) | Implemented | `PriorityScheduler` with 4 fixed FIFO queues (`0..3`), starvation-preventing aging (`aging_interval_seconds`), and `dequeue_matching(predicate)`. |
| [aegisos/scheduler/infrastructure/algorithms/round_robin.py](../aegisos/scheduler/infrastructure/algorithms/round_robin.py) | Implemented | `RoundRobinScheduler` backed by `collections.deque`. |
| [aegisos/scheduler/infrastructure/engine.py](../aegisos/scheduler/infrastructure/engine.py) | Implemented | `SchedulerEngine` supporting `next_eligible_task()`, `dispatch_next()` (cancels queued tasks for stopped/missing agents, dispatches eligible running-agent tasks as tracked background tasks), wakeup `asyncio.Event`, and `shutdown()`. |
| [aegisos/scheduler/infrastructure/repository.py](../aegisos/scheduler/infrastructure/repository.py) | Partially Implemented | `InMemoryTaskRepository` dict store (non-persistent, single-process). |
| [aegisos/scheduler/infrastructure/publisher.py](../aegisos/scheduler/infrastructure/publisher.py) | Partially Implemented | `NoOpEventPublisher` logging events at `DEBUG` (placeholder for Redis event bus). |
| [aegisos/scheduler/infrastructure/metrics.py](../aegisos/scheduler/infrastructure/metrics.py) | Partially Implemented | `PrometheusMetrics` if `prometheus_client` is installed, else `_NoOpMetrics`; `/metrics` endpoint is not mounted. |
| [aegisos/scheduler/presentation/\_\_init\_\_.py](../aegisos/scheduler/presentation/__init__.py) | Implemented | Re-exports scheduler router. |
| [aegisos/scheduler/presentation/schemas.py](../aegisos/scheduler/presentation/schemas.py) | Implemented | `SubmitTaskRequest`, `TaskResponse`, `TaskListResponse`, `SchedulerStatsResponse`, `SchedulerHealthResponse`. |
| [aegisos/scheduler/presentation/router.py](../aegisos/scheduler/presentation/router.py) | Implemented | `/scheduler` router (`POST/GET /tasks`, `GET/DELETE /tasks/{task_id}`, `GET /stats`, `GET /health`) and singleton DI providers. Default `_engine = SchedulerEngine(algorithm=SchedulerAlgorithm.PRIORITY)`. |

## Native & Container Files

| File | Status | Purpose & Connections |
|---|---|---|
| [native/supervisor.cpp](../native/supervisor.cpp) | Implemented | C++17 child-process supervisor inside the sandbox image. Creates `out_pipe` and `err_pipe`, forks & execs `/usr/local/bin/python3 -I -B -` (no shell), multiplexes pipes with `poll()`, prefixes every child stderr line with `child: `, measures `CLOCK_MONOTONIC` wall time and `wait4()` `rusage`, forwards `SIGTERM`/`SIGINT`, and emits `[supervisor] exit_code=... signal=... wall_s=... user_cpu_s=... sys_cpu_s=... max_rss_kb=...`. |
| [docker/Dockerfile.sandbox](../docker/Dockerfile.sandbox) | Implemented | Two-stage build: compiles `native/supervisor.cpp` in `gcc:13-bookworm`, copies binary to `python:3.12-slim-bookworm`, creates non-root `sandbox` user (UID `10001`), sets `ENTRYPOINT ["/usr/local/bin/supervisor"]`. |
| [docker-compose.yml](../docker-compose.yml) | Pending | Defines `postgres` (`ankane/pgvector:v0.5.1`) and `redis` (`redis:7-alpine`); reserved for future distributed persistence/event bus. |

## Desktop Control Center (`desktop/`)

Electron `33` + React `18` + TypeScript `5.7` + Vite `6` + Tailwind CSS `3` + TanStack Query `5` + Recharts `2`.

| File | Status | Purpose & Connections |
|---|---|---|
| [desktop/electron/main.ts](../desktop/electron/main.ts) | Implemented | Electron main process: manages loopback backend lifecycle (auto-starts/stops `.venv` uvicorn if needed), verifies external backend via `X-AegisOS-Service: aegisos` header + HMAC nonce challenge against `.aegisos_operator_token`, and enforces strict `ALLOWED_ROUTES` IPC allowlist proxy so tokens stay out of the renderer. |
| [desktop/electron/preload.ts](../desktop/electron/preload.ts) | Implemented | `contextBridge` exposing `window.aegisos.request()` and `window.aegisos.backendStatus()`. |
| [desktop/src/main.tsx](../desktop/src/main.tsx) | Implemented | React root entrypoint configured with TanStack `QueryClient`. |
| [desktop/src/App.tsx](../desktop/src/App.tsx) | Implemented | Control center shell, sidebar navigation (7 pages), polling interval control, create-agent / submit-task modals, toasts, and backend connection/error banners (including external verification warnings). |
| [desktop/src/api/client.ts](../desktop/src/api/client.ts) | Implemented | Typed IPC API client and TypeScript interfaces covering agents, executions, events, scheduler, metrics (`sandbox_by_execution`), audit logs, config, approvals, and resolution. |
| [desktop/src/components/ui.tsx](../desktop/src/components/ui.tsx) | Implemented | Shared UI primitives: `cn`, `Card`, `StatusBadge`, `Button`, `Input`, `Textarea`, `Select`, `ProgressBar`, `StatTile`, `EmptyState`, `ErrorBanner`, `Modal`. |
| [desktop/src/pages/Overview.tsx](../desktop/src/pages/Overview.tsx) | Implemented | Overview dashboard with live Recharts metric trends, stat tiles, and recent activity. |
| [desktop/src/pages/Agents.tsx](../desktop/src/pages/Agents.tsx) | Implemented | Agent listing, lifecycle controls (`start`/`pause`/`resume`/`stop`), task submission, and per-agent execution list. |
| [desktop/src/pages/Executions.tsx](../desktop/src/pages/Executions.tsx) | Implemented | Paginated/filterable executions table, detail drawer, event timeline, sandbox telemetry (matched by `execution_id`), cancel, recover, and manual resolution actions. |
| [desktop/src/pages/Approvals.tsx](../desktop/src/pages/Approvals.tsx) | Implemented | Pending operator approval requests with one-click approve/reject controls. |
| [desktop/src/pages/Scheduler.tsx](../desktop/src/pages/Scheduler.tsx) | Implemented | Scheduler queue view, task cancellation, and concurrency semaphore capacity bars. |
| [desktop/src/pages/Observability.tsx](../desktop/src/pages/Observability.tsx) | Implemented | Latency metrics breakdown, sandbox telemetry matched by `execution_id`, structured events viewer, and paginated audit log table. |
| [desktop/src/pages/Settings.tsx](../desktop/src/pages/Settings.tsx) | Implemented | Backend mode/status, active runtime config snapshot (`/system/config`), and polling preferences. |
| [desktop/index.html](../desktop/index.html) / [desktop/src/index.css](../desktop/src/index.css) | Implemented | HTML entrypoint and Tailwind base styling. |
| [desktop/package.json](../desktop/package.json) / [desktop/package-lock.json](../desktop/package-lock.json) | Implemented | Node dependencies and scripts (`dev`, `build`, `build:ui`, `build:electron`, `electron`, `start`). |
| [desktop/vite.config.ts](../desktop/vite.config.ts) / [desktop/tsconfig.json](../desktop/tsconfig.json) / [desktop/tsconfig.electron.json](../desktop/tsconfig.electron.json) / [desktop/tailwind.config.js](../desktop/tailwind.config.js) / [desktop/postcss.config.js](../desktop/postcss.config.js) | Implemented | Vite, TypeScript (renderer + Electron main), Tailwind, and PostCSS configs. |

## Benchmark Suite (`benchmarks/`)

| File | Status | Purpose & Connections |
|---|---|---|
| [benchmarks/run.py](../benchmarks/run.py) | Implemented | CLI runner (`python -m benchmarks.run --quick \| --full`, seed `42`) executing E1–E7 (runtime overhead, scheduling/concurrency, policy enforcement, checkpoint/recovery, live memory retrieval, live Docker sandbox, A0–A5 ablation) + live `qwen3:0.6b` tool call. Writes `environment.json`, `raw_results.csv`, `summary.json` under `progress/benchmarks/`. |
| [benchmarks/workloads.py](../benchmarks/workloads.py) | Implemented | Shared deterministic workloads: `DeterministicFakeLLM`, `BareReActBaseline` (`B0`), `make_policy_dataset()` (29 labeled cases), and `make_memory_corpus()`. |
| [benchmarks/analysis.py](../benchmarks/analysis.py) | Implemented | Statistical analysis (bootstrap 95% median CI, Wilson 95% CI, Holm-Bonferroni correction, Wilcoxon test), generates 12 PNG/SVG figure pairs in `progress/benchmarks/figures/` and writes `progress/benchmarks/benchmark_report.md`. |

## Tests (`tests/` — 104 tests total)

| File | Tests | What It Tests |
|---|---|---|
| [tests/unit/test_config.py](../tests/unit/test_config.py) | 2 | `Settings` defaults and env var overrides. |
| [tests/unit/runtime/test_manager.py](../tests/unit/runtime/test_manager.py) | 4 | `AgentRuntimeManager` CRUD, duplicate prevention, concurrent creation. |
| [tests/unit/scheduler/test_algorithms.py](../tests/unit/scheduler/test_algorithms.py) | 16 | `FIFOScheduler` (incl. paused head-of-line skip), `PriorityScheduler`, `RoundRobinScheduler`. |
| [tests/unit/scheduler/test_use_cases.py](../tests/unit/scheduler/test_use_cases.py) | 11 | All 5 scheduler use cases with mocked ports. |
| [tests/integration/test_health.py](../tests/integration/test_health.py) | 1 | `GET /health`. |
| [tests/integration/test_database.py](../tests/integration/test_database.py) | 5 | Table creation, startup init, CRUD, SQLite FK enforcement. |
| [tests/integration/test_api.py](../tests/integration/test_api.py) | 6 | Agent/execution endpoints, 404/422 errors, linked scheduler task enqueue & cancel. |
| [tests/integration/test_runtime.py](../tests/integration/test_runtime.py) | 1 | `GET /system/runtimes`. |
| [tests/integration/test_lifecycle.py](../tests/integration/test_lifecycle.py) | 4 | Lifecycle state transitions, runtime sync, `/start`, `/pause`, `/resume`, `/stop`. |
| [tests/integration/test_execution.py](../tests/integration/test_execution.py) | 7 | `ExecutionHandler` success/fail/cancel/conflict and `POST /agents/{id}/execute`. |
| [tests/integration/test_llm_react.py](../tests/integration/test_llm_react.py) | 5 | `OllamaProvider` (mock transport) and `ReActExecutor` loop/timeouts/errors. |
| [tests/integration/test_policy.py](../tests/integration/test_policy.py) | 4 | `PolicyEngine` rules, `EXEC` -> `ASK` escalation, approval callback, audit failures. |
| [tests/integration/test_tools.py](../tests/integration/test_tools.py) | 4 | `ToolRegistry` validation, permission filtering, `calculator`, `execute_python` dispatch. |
| [tests/integration/test_sandbox.py](../tests/integration/test_sandbox.py) | 5 | `SandboxRunner` args/metric parsing, timeout/cancel/truncation, live Docker isolation test. |
| [tests/integration/test_recovery.py](../tests/integration/test_recovery.py) | 5 | Checkpoint validation, non-idempotent refusal, concurrency conflict, `POST /executions/{id}/recover`. |
| [tests/integration/test_memory.py](../tests/integration/test_memory.py) | 4 | `OllamaEmbeddingClient`, `ChromaArchivalStore`, `MemoryManager` fallback/dedup, `assemble_context()`. |
| [tests/integration/test_observability.py](../tests/integration/test_observability.py) | 4 | Idempotent SQLite migration, `sanitize_details()` + supervisor spoof rejection, metric counters, automatic dispatch event traces. |
| [tests/integration/test_scheduling_limits.py](../tests/integration/test_scheduling_limits.py) | 5 | Priority ordering & aging, `max_runtimes` & limiter release, lifecycle dispatch/shutdown, shared concurrency fairness, default `MemoryManager` wiring & `/system/scheduler`. |
| [tests/integration/test_block16.py](../tests/integration/test_block16.py) | 4 | Execution pagination/filters, audit & config endpoints, operator auth & approval workflow, active/terminal cancel, manual recovery resolution workflows. |
| [tests/integration/test_block17_invariants.py](../tests/integration/test_block17_invariants.py) | 7 | Security & runtime invariants I1–I6 + HMAC identity challenge, `execution_id` sandbox association, and ChromaDB `.close()` cleanup. |

## Progress Artifacts (`progress/`)

| Path | Status | Contents |
|---|---|---|
| [progress/README.md](./README.md) | Implemented | Up-to-date overview, overall architecture image, subsystem table, and verification/benchmark snapshot. |
| [progress/file-map.md](./file-map.md) | Implemented | This complete file map and module connection image. |
| [progress/architecture-and-flows.md](./architecture-and-flows.md) | Implemented | All 11 updated architecture, flow, sequence, ERD, and SDLC diagram images. |
| [progress/block_17_verification.md](./block_17_verification.md) | Implemented | Block 17 security & invariant verification report. |
| [progress/benchmarks/](./benchmarks/) | Implemented | `benchmark_report.md`, `environment.json`, `raw_results.csv`, `summary.json`, and 12 PNG/SVG figure pairs (`01_runtime_overhead` through `12_ablation_study`). |
| [progress/images/](./images/) | Implemented | All 15 up-to-date rendered PNG diagrams (`01-system-architecture.png` through `11-software-development-lifecycle.png` plus `module-connections.png`). |

## Project Config, CI, Docs & Placeholders

| File | Status | Purpose |
|---|---|---|
| [pyproject.toml](../pyproject.toml) | Implemented | Package metadata (`aegisos`), Python `>=3.12`, pinned runtime & dev deps, `uv_build`, `pytest` config (`pythonpath = ["."]`). Note: `chromadb` is in `requirements.txt` but not mirrored here. |
| [requirements.txt](../requirements.txt) | Implemented | Pinned pip dependencies used by CI and local `.venv` (incl. `chromadb==1.5.9`). |
| [.env](../.env) / [.env.example](../.env.example) | Implemented | Local and example environment variable defaults. |
| [.gitignore](../.gitignore) | Implemented | Ignores caches, virtualenvs, `.env`, `*.db`, `.aegisos_operator_token`, `chroma_db/`, `node_modules/`, `desktop/dist/`, `desktop/dist-electron/`, `.vs/`. |
| [.python-version](../.python-version) | Implemented | Pinned Python `3.13` for `uv`. |
| [.agents/AGENTS.md](../.agents/AGENTS.md) | Implemented | Repository coding standards and constraints for agents. |
| [.github/workflows/lint.yml](../.github/workflows/lint.yml) | Implemented | Python 3.12 CI: `compileall`, `ruff check --select E9,F63,F7,F82`, and `import aegisos.main` across `aegisos`, `benchmarks`, and `tests`. |
| [.github/workflows/tests.yml](../.github/workflows/tests.yml) | Implemented | Dual-job CI: `python-tests` (Python 3.12, `requirements.txt`, `pytest -v` on in-memory SQLite) and `desktop-build` (Node 20, `npm ci`, `npm run build`). |
| [README.md](../README.md) | Implemented | Up-to-date project overview covering Blocks 1–18, setup, endpoints, testing, and Block 18 benchmark summary (note: contains `file:///d:/pojects/AgesOS/...` links from the Windows machine). |
| [ARCHITECTURE.md](../ARCHITECTURE.md) | Partially Implemented | Older architecture doc predating Blocks 8–18 (refer to [progress/architecture-and-flows.md](./architecture-and-flows.md) for current architecture). |
| [ROADMAP.md](../ROADMAP.md) | Partially Implemented | Long-term 10-phase roadmap; checklist not updated for current completed blocks. |
| [docs/research/AgesOS_paper.pdf](../docs/research/AgesOS_paper.pdf) | Implemented | Research paper reference PDF (preserved untouched). |
| [docs/OVERVIEW.md](../docs/OVERVIEW.md) | Pending | Empty placeholder file. |
| [scripts/seed.py](../scripts/seed.py) | Pending | Empty placeholder file. |
