# AegisOS

**A local-first runtime infrastructure for autonomous AI agents** — combining bounded async orchestration, priority scheduling with aging, fail-closed tool authorization with persistent audit logging, hardened Docker sandboxing with a pipe-isolated C++17 process supervisor, effect-aware checkpoint/recovery, tiered SQLite + ChromaDB memory, structured observability, and an Electron desktop control center.

---

## Implemented Architecture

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

---

## Python vs C++ Responsibilities

- **Python (`aegisos/`):** Asynchronous FastAPI REST API, agent lifecycle & runtime manager, `SchedulerEngine` (FIFO/priority/aging), `ExecutionHandler`, `ReActExecutor`, `ToolRegistry` & `PolicyEngine`, `ApprovalManager`, `CheckpointManager`, `RecoveryEngine`, `MemoryManager` (SQLite + ChromaDB), structured observability events/metrics, and `SandboxRunner` (Docker CLI orchestration).
- **C++17 (`native/supervisor.cpp`):** Runs *inside* the sandbox container (compiled during multi-stage [Dockerfile.sandbox](file:///d:/pojects/AgesOS/docker/Dockerfile.sandbox)). Uses `fork()`/`exec()` without a shell, isolates child stdout/stderr over pipes (`child: ` prefix to prevent metric spoofing), captures child CPU user/sys time and peak RSS via `wait4()`, measures monotonic wall time, and forwards termination signals.
- **Desktop (`desktop/`):** Electron 33 + React 18 + TypeScript + Vite 6 + Tailwind 3 + TanStack Query + Recharts. Automatically detects/verifies (via `/health` header + HMAC nonce challenge) or starts/stops the loopback FastAPI backend, keeping operator credentials strictly inside the main process.

---

## Actual Implemented Status (Blocks 1–18)

| Subsystem | Status | Key Modules |
| :--- | :--- | :--- |
| Config & FastAPI Server | Implemented | [config.py](file:///d:/pojects/AgesOS/aegisos/config.py), [main.py](file:///d:/pojects/AgesOS/aegisos/main.py), [routes.py](file:///d:/pojects/AgesOS/aegisos/api/routes.py) |
| Async SQLite Persistence | Implemented | [models.py](file:///d:/pojects/AgesOS/aegisos/database/models.py), [session.py](file:///d:/pojects/AgesOS/aegisos/database/session.py), [operations.py](file:///d:/pojects/AgesOS/aegisos/database/operations.py) |
| Runtime & Lifecycle Manager | Implemented | [manager.py](file:///d:/pojects/AgesOS/aegisos/runtime/manager.py), [lifecycle.py](file:///d:/pojects/AgesOS/aegisos/runtime/lifecycle.py), [limits.py](file:///d:/pojects/AgesOS/aegisos/runtime/limits.py) |
| Execution & ReAct Loop | Implemented | [execution.py](file:///d:/pojects/AgesOS/aegisos/runtime/execution.py), [react.py](file:///d:/pojects/AgesOS/aegisos/runtime/react.py), [provider.py](file:///d:/pojects/AgesOS/aegisos/llm/provider.py) |
| Tool Registry, Policy & Approvals | Implemented | [registry.py](file:///d:/pojects/AgesOS/aegisos/tools/registry.py), [builtin.py](file:///d:/pojects/AgesOS/aegisos/tools/builtin.py), [policy.py](file:///d:/pojects/AgesOS/aegisos/security/policy.py) |
| Docker Sandbox & C++ Supervisor | Implemented | [sandbox.py](file:///d:/pojects/AgesOS/aegisos/runtime/sandbox.py), [supervisor.cpp](file:///d:/pojects/AgesOS/native/supervisor.cpp), [Dockerfile.sandbox](file:///d:/pojects/AgesOS/docker/Dockerfile.sandbox) |
| Checkpointing & Crash Recovery | Implemented | [checkpoint/manager.py](file:///d:/pojects/AgesOS/aegisos/checkpoint/manager.py), [recovery/engine.py](file:///d:/pojects/AgesOS/aegisos/recovery/engine.py) |
| Tiered Memory (SQLite + ChromaDB) | Implemented | [memory/manager.py](file:///d:/pojects/AgesOS/aegisos/memory/manager.py), [archival.py](file:///d:/pojects/AgesOS/aegisos/memory/archival.py), [context.py](file:///d:/pojects/AgesOS/aegisos/memory/context.py) |
| Scheduler (FIFO / Priority + Aging) | Implemented | [aegisos/scheduler/](file:///d:/pojects/AgesOS/aegisos/scheduler/) |
| Observability & Events | Implemented | [events.py](file:///d:/pojects/AgesOS/aegisos/observability/events.py), [metrics.py](file:///d:/pojects/AgesOS/aegisos/observability/metrics.py) |
| Electron Control Center | Implemented | [desktop/](file:///d:/pojects/AgesOS/desktop/) (Overview, Agents, Executions, Approvals, Scheduler, Observability, Settings) |
| Invariant Verification & Benchmarks | Implemented | [test_block17_invariants.py](file:///d:/pojects/AgesOS/tests/integration/test_block17_invariants.py), [benchmarks/](file:///d:/pojects/AgesOS/benchmarks/) |

*Single-process local runtime. PostgreSQL/Redis in `docker-compose.yml` are reserved for future distributed work.*

---

## Setup & Usage (Windows)

### 1. Python backend environment
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
Copy-Item .env.example .env
```

### 2. Docker sandbox image (optional; required for `execute_python`)
```powershell
docker build -f docker/Dockerfile.sandbox -t aegisos-sandbox:latest .
```

### 3. Ollama local models
```powershell
ollama pull qwen3:0.6b
ollama pull nomic-embed-text
```
Configure `OLLAMA_MODEL=qwen3:0.6b` and `OLLAMA_EMBED_MODEL=nomic-embed-text` in `.env` (default `agent_tool_permissions` remains `{}` / default-deny; grant tools explicitly only when intended).

### 4. Start Backend (manual) or Desktop Control Center (automatic backend lifecycle)
```powershell
# Manual API server (loopback only)
.\.venv\Scripts\python.exe -m uvicorn aegisos.main:app --host 127.0.0.1 --port 8000

# Desktop Control Center (auto-starts backend if not already running)
npm install --prefix desktop
npm start --prefix desktop
```

---

## Key REST Endpoints

- **Health & Identity:** `GET /health` (`X-AegisOS-Service: aegisos`), `GET /system/identity?nonce=...`
- **Agents & Lifecycle:** `POST /agents`, `GET /agents`, `GET /agents/{id}`, `POST /agents/{id}/{start|pause|resume|stop}`
- **Executions:** `POST /agents/{id}/executions` (scheduled, priority `0–3`), `POST /agents/{id}/execute` (direct), `GET /executions` (paginated, filterable), `GET /executions/{id}`, `GET /executions/{id}/events`, `POST /executions/{id}/cancel`, `POST /executions/{id}/recover`
- **Observability & System:** `GET /system/runtimes`, `GET /system/scheduler`, `GET /system/metrics`, `GET /system/audit`, `GET /system/config`
- **Operator-Protected (`X-Operator-Token`):** `GET /approvals`, `POST /approvals/{request_id}/{approve|reject}`, `POST /executions/{id}/resolve`

---

## Testing & Benchmarks

```powershell
# Full Python suite (104 tests including live Docker isolation)
.\.venv\Scripts\pytest.exe tests/ -v

# Desktop typecheck + production build
npm run build --prefix desktop

# Reproducible benchmarks (--quick for smoke test, --full for research dataset + PNG/SVG figures)
.\.venv\Scripts\python.exe -m benchmarks.run --quick
.\.venv\Scripts\python.exe -m benchmarks.run --full
```

---

## Block 18 Benchmark Summary (`full` mode, seed `42`)

Measured on Windows 11, Intel i5-12450H (12 logical cores), 16 GB RAM, RTX 3050 Laptop GPU, Docker `29.10.2`, Ollama `0.22.0` (`qwen3:0.6b`, `nomic-embed-text:latest`). Full data, CIs, and 12 PNG/SVG figure pairs are in [progress/benchmarks/benchmark_report.md](file:///d:/pojects/AgesOS/progress/benchmarks/benchmark_report.md).

- **E1 Runtime Overhead (`B0` Bare ReAct vs `B3` AegisOS, n=30):** 1-step `0.13 ms` → `298.76 ms`; 3-step/4 KB `62.15 ms` → `619.79 ms` (Holm `p = 0.0`), dominated by synchronous SQLite durability writes.
- **E2 Scheduling & Concurrency:** `max_llm_seen == 2` across all 30 runs (limit never exceeded). Under 16-agent mixed priority, `PRIORITY_NO_AGING` dropped Jain's fairness to `0.9644`, while `PRIORITY_AGING` and `FIFO` maintained `1.0000`.
- **E3 Policy Enforcement (29 labeled cases):** `100%` allow rate (Wilson 95% CI `[0.646, 1.000]`), `100%` unauthorized block rate (`[0.851, 1.000]`), `0.0` false-permit / false-deny; pure policy eval median **`0.0298 ms`**.
- **E4 Checkpointing & Recovery (step 3 of 4):** Restart median **`535.01 ms`** (3 repeated steps) vs resume median **`203.88 ms`** (0 repeated steps, **2.62× faster**); checkpoint write **`16.66 ms`**, size **`651 B`**; uncertain non-idempotent ops require manual resolution (`0` duplicate side effects).
- **E5 Memory Retrieval (live `nomic-embed-text:latest` + ChromaDB, up to 1,000 records):** Recency-only scored `0.000` MRR on early paraphrased queries; `semantic_chroma` & `combined_tiered` achieved **Hit@1 = `0.8333`**, **Hit@5 = `1.0000`**, **MRR = `0.9167`**, **`0` cross-agent leaks**, ~`400 ms` median total latency (embedding-dominated).
- **E6 Docker Sandbox + C++ Supervisor (n=20):** Median end-to-end wall latency **`844.0 ms`** (`p95: 924.35 ms`), child CPU **`36.51 ms`**, peak RSS **`9,472 KB`**, timeout enforced, `0` orphan containers.
- **E7 Ablation (`A0`–`A5`, n=30):** `A0` `0.09 ms` → `A1` `55.92 ms` → `A2` `76.47 ms` → `A3 (mock)` `81.52 ms` → `A4` `152.60 ms` → `A5` `200.42 ms`.
- **Live LLM (`qwen3:0.6b`, temperature `0`):** Completed real calculator tool call in **`11,380.43 ms`** with verified event trace (`TOOL_REQUESTED` → `POLICY_ALLOWED` → `TOOL_COMPLETED` → `EXECUTION_COMPLETED`).

---

## Known Limitations & Research Paper

- Single-process local runtime; no distributed locks or automatic crash recovery on startup.
- Abrupt process termination or DB outage during finalization requires explicit `recover`/`resolve`.
- Optional baselines `B1` (LangGraph) and `B2` (AIOS) are not installed and were not fabricated.
- Graphical Electron screenshots at `1366x768` / `1920x1080` remain untested in headless CI sessions.
- `desktop/` carries 2 upstream high-severity advisories (`electron 33.4.11` / `extract-zip 2.0.1`), requiring a major Electron upgrade to `45.8.2`.
- Original research paper PDF at [docs/research/AgesOS_paper.pdf](file:///d:/pojects/AgesOS/docs/research/AgesOS_paper.pdf) is preserved untouched. Block 17 verification details live in [progress/block_17_verification.md](file:///d:/pojects/AgesOS/progress/block_17_verification.md).

## License

MIT License
