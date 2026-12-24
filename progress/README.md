# AegisOS Progress & Architecture Overview

Snapshot of the **actual implemented codebase** under `aegisos/`, `native/`, `docker/`, and `tests/`. All diagrams are rendered as PNG images inside [`images/`](./images/) directly from the codebase structure and flows.

## The 3 Main Files

| File | What's Inside |
|---|---|
| **[README.md](./README.md)** | High-level overview, status legend, subsystem summary, and system architecture image |
| **[file-map.md](./file-map.md)** | Complete map of all project files, what each does, module connection image, and direct clickable links |
| **[architecture-and-flows.md](./architecture-and-flows.md)** | All 10 architectural & flow diagrams rendered as PNG images with concise implementation notes |

## Status Legend

| Style | Meaning |
|---|---|
| Green (solid border) | **Implemented** — code exists and is active in the runtime path |
| Yellow (solid border) | **Partially Implemented** — code exists but is not wired by default, uses an in-memory/no-op adapter, or misses a companion piece |
| Gray (dashed border) | **Pending** — referenced by roadmap, config, or interfaces, not implemented yet |
| Blue (solid border) | **External / Infra** — Ollama, Docker CLI/engine, SQLite file, ChromaDB storage |

## Overall System Architecture

![Overall System Architecture](./images/01-system-architecture.png)

## Current Implementation Summary

| Subsystem | Status | Key Entry Points |
|---|---|---|
| Config & FastAPI Shell | Implemented | [config.py](../aegisos/config.py), [main.py](../aegisos/main.py), [api/routes.py](../aegisos/api/routes.py) |
| Database (SQLite async) | Implemented | [models.py](../aegisos/database/models.py), [session.py](../aegisos/database/session.py), [operations.py](../aegisos/database/operations.py) |
| Agent Lifecycle & Runtime Manager | Implemented | [lifecycle.py](../aegisos/runtime/lifecycle.py), [manager.py](../aegisos/runtime/manager.py) |
| Execution & ReAct Loop | Implemented | [execution.py](../aegisos/runtime/execution.py), [react.py](../aegisos/runtime/react.py), [provider.py](../aegisos/llm/provider.py) |
| Tool Registry & Policy | Partially Implemented | [registry.py](../aegisos/tools/registry.py), [builtin.py](../aegisos/tools/builtin.py), [policy.py](../aegisos/security/policy.py) (`approval_callback=None` by default) |
| Sandbox & C++ Supervisor | Implemented | [sandbox.py](../aegisos/runtime/sandbox.py), [Dockerfile.sandbox](../docker/Dockerfile.sandbox), [supervisor.cpp](../native/supervisor.cpp) |
| Checkpointing & Recovery | Implemented | [checkpoint/manager.py](../aegisos/checkpoint/manager.py), [recovery/engine.py](../aegisos/recovery/engine.py) |
| Tiered Memory & Context | Partially Implemented | [memory/manager.py](../aegisos/memory/manager.py), [archival.py](../aegisos/memory/archival.py), [context.py](../aegisos/memory/context.py) (`memory_manager` not passed to default `execution_handler`) |
| Scheduler | Partially Implemented | [aegisos/scheduler/](../aegisos/scheduler/) (in-memory repo, `NoOpEventPublisher`, `FIFO` hardcoded in default `_engine`, no worker loop) |
| Observability / Metrics | Partially Implemented | [metrics.py](../aegisos/scheduler/infrastructure/metrics.py) (optional `prometheus_client`, `/metrics` not mounted) |
| PostgreSQL / Redis / Event Bus | Pending | Configured in [docker-compose.yml](../docker-compose.yml) and [config.py](../aegisos/config.py); not connected |
| Frontend Dashboard | Pending | `frontend/` directory is empty |
| Multi-Agent / Planner / LLM Router | Pending | Not implemented |

See **[architecture-and-flows.md](./architecture-and-flows.md)** for every detailed diagram (lifecycle, ReAct loop, tool auth, Docker sandbox + C++ supervisor, checkpoint/recovery, memory retrieval, scheduler concurrency, end-to-end sequence, and database ERD).
