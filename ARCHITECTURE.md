# AegisOS Architecture

## Overview

AegisOS is a modular runtime infrastructure for autonomous AI agents. This document describes the **currently implemented** architecture and clearly separates it from planned modules that are not yet built.

## Project Directory Structure

```text
.
├── .env.example
├── .github/workflows/
│   ├── lint.yml
│   └── tests.yml
├── ARCHITECTURE.md
├── README.md
├── ROADMAP.md
├── docker-compose.yml
├── pyproject.toml
├── requirements.txt
├── aegisos/
│   ├── __init__.py
│   ├── config.py                  # Centralized Settings (pydantic-settings)
│   ├── main.py                    # FastAPI app, lifespan, router mounting, GET /health
│   ├── api/
│   │   ├── __init__.py
│   │   ├── routes.py              # Agent, execution, runtime, and lifecycle endpoints
│   │   └── schemas.py             # API request/response Pydantic schemas
│   ├── database/
│   │   ├── __init__.py
│   │   ├── models.py              # SQLAlchemy ORM models (Base, Agent, Execution) + ExecutionStatus
│   │   ├── operations.py          # Async CRUD helpers for agents and executions
│   │   └── session.py             # Async engine factory, session maker, init_db, get_session
│   ├── runtime/
│   │   ├── __init__.py
│   │   ├── lifecycle.py           # AgentStatus state machine and DB/runtime sync
│   │   └── manager.py             # In-memory AgentRuntimeManager
│   └── scheduler/
│       ├── __init__.py
│       ├── domain/                # Task, TaskStatus, SchedulerAlgorithm, events, exceptions
│       ├── application/           # Ports (interfaces) and use cases
│       ├── infrastructure/        # SchedulerEngine, algorithms (FIFO/Priority/RR), InMemoryTaskRepository, metrics, publisher
│       └── presentation/          # FastAPI router (/scheduler/*) and schemas
├── docs/
│   ├── OVERVIEW.md                # Empty placeholder
│   └── research/AgesOS_paper.pdf
├── frontend/                      # Empty directory (planned dashboard)
├── scripts/
│   └── seed.py                    # Empty placeholder
└── tests/
    ├── integration/               # FastAPI + SQLite async integration tests
    └── unit/                      # Config, runtime manager, and scheduler unit tests
```

## Implemented vs. Unimplemented Modules

| Component | Status | Location / Notes |
|---|---|---|
| Configuration | Implemented | `aegisos/config.py` (`pydantic-settings`, loads env vars and `.env`) |
| API Layer | Implemented | `aegisos/main.py`, `aegisos/api/` |
| Database Layer | Implemented | `aegisos/database/` (async SQLAlchemy + SQLite default via `aiosqlite`) |
| Runtime Core | Implemented | `aegisos/runtime/` (`AgentRuntimeManager`, lifecycle state machine) |
| Agent Scheduler | Implemented (in-memory) | `aegisos/scheduler/` (mounted at `/scheduler/*`; in-memory repo, no-op event publisher, optional Prometheus metrics) |
| Memory Manager | Not implemented | Planned |
| Permission Engine | Not implemented | Planned |
| Context Manager | Not implemented | Planned |
| Tool Runtime | Not implemented | Planned |
| Checkpoint Manager | Not implemented | Planned |
| Recovery Engine | Not implemented | Planned |
| Planner | Not implemented | Planned |
| Observability Module | Not implemented | Only scheduler-local optional Prometheus adapter exists |
| Policy Engine | Not implemented | Planned |
| Communication Bus | Not implemented | Only scheduler-local `NoOpEventPublisher` exists |
| Dashboard / Frontend | Not implemented | `frontend/` is empty |
| Demonstration Apps | Not implemented | None in repository |

## Layer Responsibilities

### Configuration (`aegisos/config.py`)

Uses `pydantic-settings` (`BaseSettings`) with `env_file=".env"` and `extra="ignore"`. Environment variables override `.env`, and `.env` overrides defaults. Variables are evaluated when `Settings()` is instantiated (not via import-time `os.getenv` calls).

Standardized environment variables:

- `APP_NAME` (default: `AegisOS`)
- `DEBUG` (default: `false`)
- `HOST` (default: `127.0.0.1`)
- `PORT` (default: `8000`)
- `DATABASE_URL` (default: `sqlite+aiosqlite:///./aegisos.db`)
- `REDIS_URL` (default: `redis://localhost:6379/0`; reserved for future Redis integration)

### API Layer (`aegisos/main.py`, `aegisos/api/`)

- `aegisos/main.py` initializes the FastAPI application, runs `init_db()` on startup and `engine.dispose()` on shutdown, exposes `GET /health`, and mounts both `aegisos.api.routes.router` and `aegisos.scheduler.presentation.router.router`.
- `aegisos/api/routes.py` exposes:
  - `POST /agents`, `GET /agents`, `GET /agents/{agent_id}`
  - `POST /agents/{agent_id}/executions`, `GET /agents/{agent_id}/executions`, `GET /executions/{execution_id}`
  - `POST /agents/{agent_id}/start`, `pause`, `resume`, `stop`
  - `GET /system/runtimes`
- `aegisos/api/schemas.py` defines Pydantic request/response schemas for agents, executions, and active runtimes.

### Runtime Core (`aegisos/runtime/`)

- `AgentRuntimeManager` (`manager.py`) tracks active in-memory `AgentRuntime(agent_id: int, status: str)` entries behind an `asyncio.Lock`.
- `lifecycle.py` enforces valid `AgentStatus` state transitions, persists the updated status to the database, and synchronizes the in-memory `AgentRuntime`:

```text
created -> initializing -> running <-> paused
              |              |           |
              v              v           v
           stopped        stopped     stopped
```

### Scheduler (`aegisos/scheduler/`)

Follows Clean Architecture with four internal layers:

- **Domain (`domain/`)**: `Task`, `TaskStatus`, `SchedulerAlgorithm`, `TaskPriority`, typed exceptions, and immutable domain events (`TaskQueued`, `TaskStarted`, `TaskCompleted`, `TaskFailed`, `TaskCancelled`).
- **Application (`application/`)**: Ports (`ITaskRepository`, `ISchedulerEngine`, `IEventPublisher`, `IMetricsRecorder`) and use cases (`SubmitTaskUseCase`, `GetTaskUseCase`, `ListTasksUseCase`, `CancelTaskUseCase`, `GetSchedulerStatsUseCase`).
- **Infrastructure (`infrastructure/`)**:
  - `SchedulerEngine` wrapping pluggable `FIFOScheduler`, `PriorityScheduler`, or `RoundRobinScheduler` (default: FIFO).
  - `InMemoryTaskRepository` (single-process in-memory dict store).
  - `NoOpEventPublisher` (logs events at `DEBUG` level).
  - `create_metrics()` returning `PrometheusMetrics` if `prometheus_client` is installed, otherwise a silent no-op recorder.
- **Presentation (`presentation/`)**: Exposes `/scheduler/tasks` (`POST`, `GET`), `/scheduler/tasks/{task_id}` (`GET`, `DELETE`), `/scheduler/stats` (`GET`), and `/scheduler/health` (`GET`).

Shared module-level dependency providers (`get_repository`, `get_engine`, `get_publisher`, `get_metrics`) are injected via FastAPI `Depends` into both `/scheduler/*` routes and `POST /agents/{agent_id}/executions`.

### Database Layer (`aegisos/database/`)

- `models.py`: SQLAlchemy 2.0 ORM models `Agent` and `Execution`, plus `ExecutionStatus`.
- `session.py`: `create_db_engine()` (enables SQLite `PRAGMA foreign_keys=ON`), `engine`, `async_session_factory`, `init_db()`, and `get_session()`.
- `operations.py`: Async CRUD operations for `Agent` and `Execution`.

## Identifier and Status Consistency

| Concept | Identifier Type | Status Enum / Values |
|---|---|---|
| Agent | `int` (`Agent.id`, `AgentRuntime.agent_id`, `Task.agent_id`, event `agent_id`) | `AgentStatus`: `created`, `initializing`, `running`, `paused`, `stopped` |
| Execution (persisted) | `int` (`Execution.id`, optional `Task.execution_id`) | `ExecutionStatus`: `queued`, `running`, `completed`, `failed`, `cancelled` |
| Task (scheduled) | `uuid.UUID` (`Task.id`) | `TaskStatus`: `PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED` |

Status correspondence between scheduler tasks and persisted executions:

- `TaskStatus.PENDING` ↔ `ExecutionStatus.QUEUED`
- `TaskStatus.RUNNING` ↔ `ExecutionStatus.RUNNING`
- `TaskStatus.COMPLETED` ↔ `ExecutionStatus.COMPLETED`
- `TaskStatus.FAILED` ↔ `ExecutionStatus.FAILED`
- `TaskStatus.CANCELLED` ↔ `ExecutionStatus.CANCELLED`

## Current Module Dependencies

```mermaid
flowchart TD
    Main["aegisos/main.py"] --> API["aegisos/api/"]
    Main --> SchedPres["aegisos/scheduler/presentation/"]
    Main --> DB["aegisos/database/"]
    Main --> Config["aegisos/config.py"]

    API --> Runtime["aegisos/runtime/"]
    API --> DB
    API --> SchedApp["aegisos/scheduler/application/"]
    API --> SchedPres

    Runtime --> DB
    DB --> Config

    SchedPres --> SchedApp
    SchedPres --> SchedInfra["aegisos/scheduler/infrastructure/"]
    SchedInfra --> SchedApp
    SchedInfra --> SchedDomain["aegisos/scheduler/domain/"]
    SchedApp --> SchedDomain
```

## Current Execution Lifecycle

```text
POST /agents
  -> Persist Agent (status="created")

POST /agents/{id}/start | pause | resume | stop
  -> Validate AgentStatus transition
  -> Persist new Agent.status in DB
  -> Sync in-memory AgentRuntime in AgentRuntimeManager

POST /agents/{id}/executions
  -> Verify Agent exists (404 otherwise)
  -> Persist Execution (status="queued")
  -> Submit linked Task(agent_id=id, execution_id=execution.id, status=PENDING)
     via SubmitTaskUseCase to the shared SchedulerEngine

GET /scheduler/tasks | /scheduler/stats | /scheduler/health
DELETE /scheduler/tasks/{task_id}
  -> Inspect or cancel queued tasks in the shared SchedulerEngine
```

> **Note:** No background worker loop currently dequeues and executes tasks against an LLM or tool runtime. Execution records stay `"queued"` and scheduled tasks stay `PENDING` until an execution worker is implemented.
