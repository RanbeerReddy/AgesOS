# AegisOS

> **An Intelligent Runtime Infrastructure for Autonomous AI Agents**

AegisOS is an open-source runtime platform designed to provide the foundational infrastructure required to build reliable, secure, scalable, and stateful AI agents.

Instead of building another AI agent, AegisOS provides the **runtime layer** that powers autonomous agents—similar to how operating systems provide services for traditional applications.

---

## Vision

Modern AI agent frameworks focus primarily on prompt orchestration and workflow execution. However, production-grade autonomous agents require significantly more than prompts.

They need:

- Persistent memory
- Secure tool execution
- Runtime scheduling
- Failure recovery
- Permission management
- Context optimization
- Observability
- Multi-agent communication

AegisOS brings these capabilities together into a unified runtime architecture inspired by operating systems.

---

## Why AegisOS?

Every AI agent today reinvents the same infrastructure.

Developers repeatedly implement:

- Memory systems
- Tool wrappers
- Retry mechanisms
- Checkpointing
- Permission controls
- Logging
- Context management

AegisOS abstracts these responsibilities into reusable runtime services, allowing developers to focus on **agent intelligence instead of infrastructure**.

---

# Architecture

```
                  Applications
 ┌─────────────────────────────────────────────┐
 │ Coding Agent                               │
 │ Research Agent                             │
 │ Customer Support Agent                     │
 │ Data Analysis Agent                        │
 │ Workflow Automation Agent                  │
 └─────────────────────────────────────────────┘

                    ▲
                    │

             AegisOS Runtime
 ┌─────────────────────────────────────────────┐
 │ Agent Scheduler                             │
 │ Memory Manager                              │
 │ Context Manager                             │
 │ Tool Runtime                                │
 │ Permission Engine                           │
 │ Policy Engine                               │
 │ Checkpoint Manager                          │
 │ Recovery Engine                             │
 │ Communication Bus                           │
 │ Observability Module                        │
 └─────────────────────────────────────────────┘

                    ▲
                    │

             LLM Providers
 ┌─────────────────────────────────────────────┐
 │ OpenAI │ Claude │ Gemini │ Llama │ Mistral │
 └─────────────────────────────────────────────┘

                    ▲
                    │

             Infrastructure
 ┌─────────────────────────────────────────────┐
 │ Linux                                       │
 │ Docker                                      │
 │ PostgreSQL                                  │
 │ Redis                                       │
 │ Vector Database                             │
 └─────────────────────────────────────────────┘
```

---

# Project Structure

```text
.
├── aegisos/
│   ├── config.py          # Centralized environment-backed configuration (Settings)
│   ├── main.py            # FastAPI entrypoint, lifespan, and router registration
│   ├── api/               # REST API routes and Pydantic request/response schemas
│   ├── runtime/           # Runtime core: AgentRuntimeManager and lifecycle state machine
│   ├── database/          # Persistence layer: ORM models, async session, CRUD operations
│   └── scheduler/         # Agent Scheduler module (domain, application, infrastructure, presentation)
├── docs/                  # Research paper and project documentation
├── frontend/              # Reserved for future dashboard UI
├── scripts/               # Utility scripts (seed.py placeholder)
├── tests/
│   ├── unit/              # Isolated unit tests (config, runtime, scheduler)
│   └── integration/       # FastAPI and SQLite async integration tests
├── docker-compose.yml     # Local PostgreSQL (pgvector) and Redis services
├── pyproject.toml         # Project metadata and pytest configuration
└── requirements.txt       # Runtime and test dependencies
```

### Runtime Module Status

- **Implemented:** Runtime Core (`aegisos/runtime/`), Agent Scheduler (`aegisos/scheduler/` — note: HTTP router is not yet mounted in `aegisos/main.py`).
- **Not yet implemented:** Memory Manager, Permission Engine, Context Manager, Tool Runtime, Checkpoint Manager, Recovery Engine, Planner, Observability Module, Policy Engine, Communication Bus.

### Starting the Application

```bash
uvicorn aegisos.main:app --reload
```

Health check: `GET /health`

---

# Core Components

## Agent Scheduler

Coordinates multiple AI agents and manages execution.

Features:

- Concurrent execution
- Priority scheduling
- Task queues
- Resource allocation
- Agent lifecycle management

---

## Memory Manager

Hierarchical memory system inspired by cognitive architectures.

Memory Types

- Working Memory
- Short-Term Memory
- Episodic Memory
- Semantic Memory
- Long-Term Memory

Capabilities

- Context retrieval
- Memory persistence
- Vector search
- Memory compression
- Knowledge organization

---

## Tool Runtime

Provides secure execution of external tools.

Supports:

- Plugin architecture
- Tool registration
- Retry logic
- Timeouts
- Sandboxed execution
- Output validation

---

## Permission Engine

Controls runtime access to external resources.

Permissions include:

- File System
- Internet
- Terminal
- Database
- Docker
- APIs
- Python Execution

Every tool request is validated before execution.

---

## Context Manager

Optimizes context windows for LLMs.

Responsibilities:

- Context compression
- Prompt optimization
- Token budgeting
- Relevant memory retrieval
- Context ranking

---

## Checkpoint Manager

Creates execution snapshots.

Stores:

- Planner state
- Memory state
- Tool outputs
- Conversation history
- Current execution step

Supports:

- Resume after failure
- Rollback
- Version history

---

## Recovery Engine

Automatically restores failed executions.

Capabilities:

- Failure detection
- Retry policies
- State restoration
- Recovery workflows

---

## Policy Engine

Applies runtime policies.

Examples:

- Disable Internet
- Restrict tools
- Token budgets
- Time limits
- Cost limits
- Memory limits

---

## Communication Bus

Enables collaboration between agents.

Supports:

- Event publishing
- Task delegation
- Shared memory
- Inter-agent messaging

---

## Observability

Provides runtime monitoring and debugging.

Metrics include:

- Token usage
- Tool execution
- Memory operations
- Planner decisions
- Runtime latency
- Agent health
- Cost analysis

---

# Technology Stack

## Backend

- Python
- FastAPI
- PostgreSQL
- Redis

## AI

- LangGraph
- LangChain
- OpenAI SDK
- HuggingFace
- Sentence Transformers

## Infrastructure

- Docker
- Docker Compose
- Kubernetes (Future)

## Monitoring

- Prometheus
- Grafana

## Vector Database

- Qdrant / pgvector

## Frontend

- React
- TypeScript
- TailwindCSS

---

# Demonstration Applications

AegisOS is designed to support many different autonomous systems.

Examples include:

- AI Coding Assistant
- Research Assistant
- Customer Support Agent
- Workflow Automation
- Data Analysis Agent

Each application shares the same runtime infrastructure while implementing different business logic.

---

# Research Goals

AegisOS explores several systems-oriented research problems:

- Runtime architecture for autonomous AI agents
- Hierarchical memory management
- Runtime permission enforcement
- Checkpoint-based recovery
- Adaptive scheduling
- Multi-agent coordination
- Unified observability

---

# Roadmap

## Phase 1

- [ ] Runtime Core
- [ ] Agent Scheduler
- [ ] Tool Runtime
- [ ] Plugin System

## Phase 2

- [ ] Memory Manager
- [ ] Context Manager
- [ ] Permission Engine
- [ ] Policy Engine

## Phase 3

- [ ] Checkpoint Manager
- [ ] Recovery Engine
- [ ] Observability Dashboard

## Phase 4

- [ ] Multi-Agent Communication
- [ ] Distributed Runtime
- [ ] Benchmark Suite

---

# Future Vision

AegisOS aims to evolve into a complete operating environment for autonomous AI systems.

Future directions include:

- Distributed multi-node execution
- Federated agent collaboration
- Reinforcement-learning-based scheduling
- Adaptive memory optimization
- Secure confidential computing
- Edge deployment
- Agent plugin marketplace
- Agent-as-a-Service platform

---

# Contributing

Contributions are welcome.

Whether you're interested in runtime systems, distributed computing, AI infrastructure, memory architectures, or developer tooling, we'd love your help.

Please open an issue before making significant changes.

---

# License

MIT License

---

# Inspiration

Traditional software has operating systems.

Containers have Docker.

Distributed applications have Kubernetes.

**Autonomous AI Agents deserve their own runtime.**

**That's what AegisOS is building.**