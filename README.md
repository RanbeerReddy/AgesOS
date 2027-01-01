# AegisOS

<p align="center">
  <strong>Local-first runtime infrastructure for autonomous AI agents — bounded, fail-closed, and crash-recoverable.</strong>
</p>

**AegisOS** is a local-first runtime and orchestration kernel for autonomous AI agents. Instead of running an LLM inside an unguarded loop, AegisOS gives agents bounded async execution, priority scheduling with aging, default-deny tool permissions with single-use operator approvals, hardened Docker sandboxing backed by a C++17 process supervisor, effect-aware checkpointing and crash recovery, tiered SQLite + ChromaDB memory, and an Electron desktop control center.

[Architecture](#architecture) · [REST API](#key-rest-endpoints) · [Benchmarks](progress/benchmarks/benchmark_report.md) · [License](LICENSE)

## Get Started

Short version on Windows:

Clone AegisOS and set up the Python environment:

```powershell
gh repo clone RanbeerReddy/AgesOS
cd AgesOS
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
Copy-Item .env.example .env
```

<details>
<summary>Without GitHub CLI</summary>

1. Fork or clone [RanbeerReddy/AgesOS](https://github.com/RanbeerReddy/AgesOS) on GitHub
2. `git clone https://github.com/<your-username>/AgesOS.git`
3. `cd AgesOS`

</details>

Pull the local Ollama models and configure `.env` (`OLLAMA_MODEL=qwen3:0.6b`, `OLLAMA_EMBED_MODEL=nomic-embed-text`):

```powershell
ollama pull qwen3:0.6b
ollama pull nomic-embed-text
```

Default `agent_tool_permissions` remains `{}` (default-deny); grant tools per agent explicitly only when intended.

Build the hardened Docker sandbox image *(optional; required for `execute_python`)*:

```powershell
docker build -f docker/Dockerfile.sandbox -t aegisos-sandbox:latest .
```

Start AegisOS:

```powershell
# Manual loopback API server (127.0.0.1:8000)
.\.venv\Scripts\python.exe -m uvicorn aegisos.main:app --host 127.0.0.1 --port 8000
```

Or launch the Electron Desktop Control Center, which automatically detects, verifies, or starts the loopback backend:

```powershell
npm install --prefix desktop
npm start --prefix desktop
```

## How AegisOS Works

- **Scheduling stays bounded and fair** — `SchedulerEngine` supports `FIFO`, `PRIORITY` (with aging to prevent starvation), and `ROUND_ROBIN`, while `ResourceLimiter` caps concurrent runtimes, LLM calls, and tool executions.
- **Tool access is fail-closed by default** — `PolicyEngine` denies tools unless explicitly allowed, writes an `AuditLog` entry before execution, and gates high-risk tools behind single-use `X-Operator-Token` approvals.
- **Untrusted code runs inside a locked-down box** — `SandboxRunner` launches non-root, read-only, network-disabled Docker containers with all Linux capabilities dropped, supervised by a C++17 `fork()`/`exec()`/`wait4()` binary ([native/supervisor.cpp](native/supervisor.cpp)) that isolates child output (`child: `) to prevent metric spoofing.
- **Checkpoints are effect-aware** — `CheckpointManager` and `RecoveryEngine` persist versioned ReAct state after every step, resume `PURE` tools without repeating them, and block `NON_IDEMPOTENT` operations for explicit operator resolution (`confirm_completed`, `authorize_retry`, or `abort`).
- **Memory is tiered and isolated** — `MemoryManager` combines recent SQLite execution recall with semantic ChromaDB vector search via Ollama embeddings (`/api/embed`), enforcing per-agent isolation and token budgets.
- **Everything is observable locally** — structured lifecycle events, runtime metrics, audit logs, and recovery state are exposed over loopback HTTP and rendered in the Electron control center ([desktop/](desktop/)).

## Architecture

```mermaid
flowchart TB
    UI["Electron Desktop Control Center\n(React + TypeScript + IPC Allowlist Proxy)"]
    API["FastAPI Loopback Server\n(127.0.0.1:8000, Operator HMAC Auth)"]
    Sched["SchedulerEngine\n(FIFO / Priority + Aging, Auto-Dispatcher)"]
    Exec["ExecutionHandler & ReActExecutor\n(Scoped DB Sessions, ResourceLimiter)"]
    Policy["ToolRegistry & PolicyEngine\n(Default-Deny, Single-Use Approval, AuditLog)"]
    CP["CheckpointManager & RecoveryEngine\n(Effect-Aware, Manual Non-Idempotent Resolution)"]
    Mem["MemoryManager\n(SQLite Recall + ChromaDB + Ollama /api/embed)"]
    SB["SandboxRunner -> Docker Container\n(Non-Root, Read-Only, No Net, Drop ALL Caps)"]
    CPP["C++17 Process Supervisor\n(fork/exec, wait4 rusage, Pipe-Isolated Metrics)"]
    LLM["OllamaProvider (/api/chat)"]
    DB[("SQLite (aiosqlite)\nAgents, Executions, Audit, Checkpoints, Events")]

    UI -->|IPC Allowlist| API
    API --> Sched --> Exec
    API --> Exec
    API --> CP
    Exec --> LLM
    Exec --> Policy
    Exec --> CP
    Exec --> Mem
    Policy --> SB --> CPP
    Exec --> DB
    Policy --> DB
    CP --> DB
    Mem --> DB
```

- **Python (`aegisos/`):** FastAPI REST API, agent lifecycle & runtime manager, `SchedulerEngine`, `ExecutionHandler`, `ReActExecutor`, `ToolRegistry` & `PolicyEngine`, `ApprovalManager`, `CheckpointManager`, `RecoveryEngine`, `MemoryManager`, structured observability, and `SandboxRunner`.
- **C++17 (`native/supervisor.cpp`):** Compiled during the multi-stage [docker/Dockerfile.sandbox](docker/Dockerfile.sandbox) build. Uses `fork()`/`exec()` without a shell, isolates child stdout/stderr over pipes, captures CPU user/sys time and peak RSS via `wait4()`, and forwards termination signals.
- **Desktop (`desktop/`):** Electron 33 + React 18 + TypeScript + Vite 6 + Tailwind 3 + TanStack Query + Recharts. Verifies the backend via `/health` header + HMAC nonce challenge and keeps operator credentials strictly in the main process.

### Module Index

| Subsystem | Status | Key Modules |
| :--- | :--- | :--- |
| Config & FastAPI Server | Implemented | [aegisos/config.py](aegisos/config.py), [aegisos/main.py](aegisos/main.py), [aegisos/api/routes.py](aegisos/api/routes.py) |
| Async SQLite Persistence | Implemented | [aegisos/database/models.py](aegisos/database/models.py), [aegisos/database/session.py](aegisos/database/session.py), [aegisos/database/operations.py](aegisos/database/operations.py) |
| Runtime & Lifecycle Manager | Implemented | [aegisos/runtime/manager.py](aegisos/runtime/manager.py), [aegisos/runtime/lifecycle.py](aegisos/runtime/lifecycle.py), [aegisos/runtime/limits.py](aegisos/runtime/limits.py) |
| Execution & ReAct Loop | Implemented | [aegisos/runtime/execution.py](aegisos/runtime/execution.py), [aegisos/runtime/react.py](aegisos/runtime/react.py), [aegisos/llm/provider.py](aegisos/llm/provider.py) |
| Tool Registry, Policy & Approvals | Implemented | [aegisos/tools/registry.py](aegisos/tools/registry.py), [aegisos/tools/builtin.py](aegisos/tools/builtin.py), [aegisos/security/policy.py](aegisos/security/policy.py) |
| Docker Sandbox & C++ Supervisor | Implemented | [aegisos/runtime/sandbox.py](aegisos/runtime/sandbox.py), [native/supervisor.cpp](native/supervisor.cpp), [docker/Dockerfile.sandbox](docker/Dockerfile.sandbox) |
| Checkpointing & Crash Recovery | Implemented | [aegisos/checkpoint/manager.py](aegisos/checkpoint/manager.py), [aegisos/recovery/engine.py](aegisos/recovery/engine.py) |
| Tiered Memory (SQLite + ChromaDB) | Implemented | [aegisos/memory/manager.py](aegisos/memory/manager.py), [aegisos/memory/archival.py](aegisos/memory/archival.py), [aegisos/memory/context.py](aegisos/memory/context.py) |
| Scheduler (FIFO / Priority + Aging) | Implemented | [aegisos/scheduler/](aegisos/scheduler/) |
| Observability & Events | Implemented | [aegisos/observability/events.py](aegisos/observability/events.py), [aegisos/observability/metrics.py](aegisos/observability/metrics.py) |
| C++20 Windows Native Runtime | Implemented | [native/](native/), [aegisos/native/](aegisos/native/), [aegisos/security/capabilities.py](aegisos/security/capabilities.py) |
| Unified AI Providers (NIM + Ollama) | Implemented | [aegisos/llm/nim.py](aegisos/llm/nim.py), [aegisos/llm/provider.py](aegisos/llm/provider.py), [aegisos/llm/router.py](aegisos/llm/router.py) |
| Electron Control Center | Implemented | [desktop/](desktop/) |
| Verification & Benchmarks | Implemented | [tests/](tests/), [benchmarks/](benchmarks/) |

*Single-process local runtime. PostgreSQL/Redis in [docker-compose.yml](docker-compose.yml) are reserved for future distributed work.*

## Key REST Endpoints

- **Health & Identity:** `GET /health` (`X-AegisOS-Service: aegisos`), `GET /system/identity?nonce=...`
- **Agents & Lifecycle:** `POST /agents`, `GET /agents`, `GET /agents/{id}`, `DELETE /agents/{id}`, `POST /agents/{id}/{start|pause|resume|stop}`
- **Executions & Recovery:** `POST /agents/{id}/executions`, `POST /agents/{id}/execute`, `GET /executions`, `GET /executions/{id}`, `GET /executions/{id}/events`, `POST /executions/{id}/cancel`, `POST /executions/{id}/recover`
- **Scheduler:** `POST /scheduler/tasks`, `GET /scheduler/tasks`, `GET /scheduler/tasks/{id}`, `DELETE /scheduler/tasks/{id}`, `GET /scheduler/stats`, `GET /scheduler/health`
- **Observability & System:** `GET /system/runtimes`, `GET /system/scheduler`, `GET /system/metrics`, `GET /system/audit`, `GET /system/config`
- **Operator-Protected (`X-Operator-Token`):** `GET /approvals`, `POST /approvals/{request_id}/{approve|reject}`, `POST /executions/{id}/resolve`, `POST /ai/providers/nvidia_nim/configure`, `POST /ai/providers/ollama/pull`, `POST /security/capabilities`, `POST /security/capabilities/{grant_id}/revoke`
- **AI Providers & Native Runtime:** `GET /ai/providers`, `POST /ai/providers/select`, `GET /ai/providers/{provider}/models`, `GET /native/health`, `GET /native/system`, `GET /native/processes`, `GET /security/capabilities`

## Testing & Benchmarks

```powershell
# Full Python test suite
.\.venv\Scripts\python.exe -m pytest tests/ -v

# Desktop typecheck + production build
npm run build --prefix desktop

# Reproducible benchmarks (--quick for smoke test, --full for research dataset + PNG/SVG figures)
.\.venv\Scripts\python.exe -m benchmarks.run --quick
.\.venv\Scripts\python.exe -m benchmarks.run --full
```

Measured on Windows 11, Intel i5-12450H, 16 GB RAM, RTX 3050 Laptop GPU, Docker `29.10.2`, Ollama `0.22.0` (`qwen3:0.6b`, `nomic-embed-text:latest`). Full data, CIs, and 12 PNG/SVG figure pairs are in [progress/benchmarks/benchmark_report.md](progress/benchmarks/benchmark_report.md).

- **Runtime Overhead (E1, n=30):** 1-step `0.13 ms` → `298.76 ms`; 3-step/4 KB `62.15 ms` → `619.79 ms` (dominated by synchronous SQLite durability writes).
- **Scheduling & Concurrency (E2):** `max_llm_seen == 2` across all 30 runs; `PRIORITY_AGING` and `FIFO` maintained `1.0000` Jain's fairness under 16-agent mixed load.
- **Policy Enforcement (E3, 29 cases):** `100%` allow rate and `100%` unauthorized block rate (`0` false-permits / false-denies; `0.0298 ms` median eval).
- **Checkpointing & Recovery (E4, step 3 of 4):** Restart median `535.01 ms` (3 repeated steps) vs resume median `203.88 ms` (0 repeated steps, **2.62× faster**); `0` duplicate side effects.
- **Memory Retrieval (E5, up to 1,000 records):** `semantic_chroma` & `combined_tiered` achieved **Hit@1 = `0.8333`**, **Hit@5 = `1.0000`**, **MRR = `0.9167`**, and **`0` cross-agent leaks**.
- **Docker Sandbox + C++ Supervisor (E6, n=20):** Median wall latency `844.0 ms` (`p95: 924.35 ms`), child CPU `36.51 ms`, peak RSS `9,472 KB`, `0` orphan containers.

## Known Limitations

- Single-process local runtime; no distributed locks or automatic crash recovery on startup.
- Abrupt process termination or DB outage during finalization requires explicit `recover`/`resolve`.
- Optional baselines `B1` (LangGraph) and `B2` (AIOS) are not installed and were not fabricated.
- Graphical Electron screenshots at `1366x768` / `1920x1080` remain untested in headless CI sessions.
- `desktop/` carries 2 upstream high-severity advisories (`electron 33.4.11` / `extract-zip 2.0.1`), requiring a major Electron upgrade to `45.8.2`.
- Original research paper PDF: [docs/research/AgesOS_paper.pdf](docs/research/AgesOS_paper.pdf). Block 17 verification details: [progress/block_17_verification.md](progress/block_17_verification.md).

## License

MIT
