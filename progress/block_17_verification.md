# Block 17 — AegisOS Security & Runtime Invariant Verification Report

## 1. Test Environment
- **OS:** Windows (`win32`)
- **RAM:** 16,052 MB total; 3,613 MB free at inspection time
- **Python:** 3.12.13 (`.venv\Scripts\python.exe`), pytest 9.2.0, pytest-asyncio 1.5.0
- **Docker:** Docker Desktop 29.10.2 (`aegisos-sandbox:latest` built with pipe-isolated `native/supervisor.cpp`)
- **Ollama:** Running on `http://localhost:11434`
  - Installed local models: `nomic-embed-text:latest` (274 MB), `llama3:latest` (4.7 GB), `llama3.1:8b` (4.9 GB)
  - Cloud model present (NOT used): `kimi-k2.6:cloud`
  - Requested lightweight tool-capable model `qwen3:0.6b`: **not installed**
- **Desktop:** Electron `33.4.11` (`extract-zip: 2.0.1`), Vite `6.4.6`, React `18.3.1`

## 2. Actual Test Commands & Counts
- **Previous baseline (Block 16):** 97 passed, 0 failed, 0 skipped
- **Current run:** `.\.venv\Scripts\pytest.exe tests/ -v` (no `--noconftest`) → **`104 passed in 45.80s`** (0 failed, 0 skipped)
- **Focused Block 17 suite:** `.\.venv\Scripts\pytest.exe tests/integration/test_block17_invariants.py -v` → **`7 passed in 10.75s`**
- **Desktop build:** `npm run build --prefix desktop` (`tsc --noEmit && vite build && tsc -p tsconfig.electron.json`) → **PASS** (0 errors; Vite >500 kB chunk warning)
- **Dependency audit:** `npm audit --prefix desktop --json` → 2 high-severity advisories (see Section 8)
- **Orphan containers:** `docker ps -a --filter "name=aegisos-sb-"` → none
- **Root hygiene:** `aegisos.db`, `agesos.db`, `chroma_db`, `.aegisos_operator_token` → all absent

## 3. Newly Added Test Cases (`tests/integration/test_block17_invariants.py`)
1. `test_i1_bounded_runtime_llm_and_tool_concurrency_shared`
2. `test_i2_execution_gating_all_states_and_dispatch_race`
3. `test_i3_session_scoping_commit_failure_and_runtime_isolation`
4. `test_i4_failure_finalization_across_cancellation_paths`
5. `test_i5_bounded_iterations_timeouts_and_recovery_budget`
6. `test_i6_complete_mediation_audit_before_exec_and_model_spoof`
7. `test_identity_hmac_sandbox_exec_id_and_chroma_close`

## 4. Invariant Verification Matrix

| Invariant | Status | Mode | Key Tests | Implementation Files |
| :--- | :--- | :--- | :--- | :--- |
| **I1 — Bounded concurrency** | **PASS** (single-process tested scope) | Automated / mocked | `test_i1_bounded_runtime_llm_and_tool_concurrency_shared`, `test_concurrency_limits_shared_and_fairness`, `test_runtime_capacity_and_limiter_release`, `test_concurrent_runtime_creation` | `aegisos/runtime/manager.py`, `aegisos/runtime/limits.py`, `aegisos/llm/provider.py`, `aegisos/tools/registry.py` |
| **I2 — Execution gating** | **PASS** (single-process tested scope) | Automated / mocked | `test_i2_execution_gating_all_states_and_dispatch_race`, `test_execution_rejects_missing_paused_and_stopped_agents`, `test_lifecycle_dispatch_paused_stopped_and_shutdown` | `aegisos/runtime/execution.py`, `aegisos/runtime/lifecycle.py`, `aegisos/scheduler/infrastructure/engine.py` |
| **I3 — Database session scoping** | **PASS** | Automated / SQLite | `test_i3_session_scoping_commit_failure_and_runtime_isolation`, `test_fallbacks_session_lifetime_and_recovery_compatibility` | `aegisos/runtime/execution.py`, `aegisos/runtime/manager.py`, `aegisos/database/session.py` |
| **I4 — Failure finalization** | **PARTIAL** (abrupt process kill / DB outage require explicit recovery) | Automated / mocked + live Docker timeout | `test_i4_failure_finalization_across_cancellation_paths`, `test_failed_execution_persists_error`, `test_cancelled_execution_marked_cancelled_and_reraised`, `test_sandbox_timeout_cancellation_and_truncation` | `aegisos/runtime/execution.py`, `aegisos/recovery/engine.py`, `aegisos/scheduler/infrastructure/engine.py`, `aegisos/main.py` |
| **I5 — Bounded reasoning** | **PASS** (deterministic fake provider; live tool timeout not tested) | Automated / mocked | `test_i5_bounded_iterations_timeouts_and_recovery_budget`, `test_react_max_iterations_and_timeout_recorded_as_failed`, `test_recovery_guards_limits_auth_and_concurrency`, `test_operator_auth_and_approval_workflow` | `aegisos/runtime/react.py`, `aegisos/llm/provider.py`, `aegisos/security/policy.py` |
| **I6 — Complete mediation** | **PASS** (model-to-tool path with spy counters) | Automated / mocked | `test_i6_complete_mediation_audit_before_exec_and_model_spoof`, `test_execute_python_policy_approval_and_audits`, `test_operator_auth_and_approval_workflow`, `test_recovery_guards_limits_auth_and_concurrency` | `aegisos/tools/registry.py`, `aegisos/security/policy.py`, `aegisos/runtime/react.py` |

*Note:* Passing these test scenarios does not constitute a formal or universal proof across arbitrary OS crashes, multi-process deployments, or unmodeled race conditions.

## 5. Failure-Injection & Recovery Results
- **Ollama unavailable / HTTP 400 (`llama3:latest` tool call):** Verified live — execution finalized cleanly as `failed` (`EXECUTION_STARTED` → `CHECKPOINT_CREATED` → `EXECUTION_FAILED`), 0 audit rows.
- **Embedding provider unavailable:** Verified automated — falls back to SQLite recall without crashing.
- **ChromaDB / indexing failure:** Verified automated — optional indexing failure does not invalidate a `completed` execution.
- **Docker unavailable / missing image / timeout / cancellation / truncation:** Verified automated (`test_sandbox.py`).
- **Database commit / FK failure:** Verified automated — raises exception and rolls back cleanly without false success.
- **Invalid checkpoint / interrupted execution / uncertain non-idempotent operation / concurrent recovery / double resolution:** Verified automated (`test_recovery.py`, `test_block16.py`).
- **Checkpoint persistence failure:** Note — `ExecutionHandler` propagates errors as `FAILED`; explicit recovery refuses missing/invalid checkpoints (`404`/`422`).
- **Abrupt process crash / DB outage during finalization:** Cannot be finalized synchronously by the terminated worker; remains `RUNNING` until explicit `POST /executions/{id}/recover` or `POST /executions/{id}/resolve`.

## 6. Live Infrastructure Verification
- **Docker Desktop (`test_real_docker_sandbox_isolation`):** **PASS** (verified inside the 104-test suite).
  - Enforced non-root UID, read-only rootfs, `--network=none`, timeout termination, and zero orphan containers.
- **Ollama `nomic-embed-text:latest` + ChromaDB (verified in Block 16):** **PASS** (768-dim embedding, semantic recall matched expected ID, cross-agent and ineligible exclusions held).
- **Ollama `llama3:latest` basic live chat:** **PASS** (`LIVE_BASIC: 'READY' tool_call: None`).
- **Ollama `llama3:latest` live tool calling:** **FAIL / NOT SUPPORTED BY MODEL** — returned HTTP `400 Bad Request` when `tools` were passed (`llama3:latest` lacks native tool-calling support). No cloud fallback was used; `qwen3:0.6b` was not installed.
- **Live `llama3.1:8b`:** **NOT TESTED** in Block 17 (prior Block 16 check failed with HTTP 500: required 4.8 GiB vs 1.4 GiB free).

## 7. Desktop Verification
- **Build & TypeScript checks (`tsc --noEmit && vite build && tsc -p tsconfig.electron.json`):** **PASS**.
- **Graphical Electron launch & screenshot capture at `1366x768` / `1920x1080`:** **NOT TESTED** in this headless session (`progress/screenshots/` not created). Untested live UI workflows: visual inspection, reopening/quit cycle, and interactive click-through of agent lifecycle, approval/rejection, cancellation, event timeline, and manual recovery resolution.

## 8. Dependency Audit (`npm audit --prefix desktop`)
- **Installed versions:** `electron: 33.4.11` (direct devDependency), `extract-zip: 2.0.1` (transitive via `electron`).
- **Findings:** **2 high-severity vulnerabilities**, 0 critical, 0 moderate, 0 low (summary count).
  - `electron` (`<=42.11.15`): includes multiple advisories such as `GHSA-vmqv-hx8q-j7mg` (ASAR integrity bypass), `GHSA-532v-xpq5-8h95` (offscreen paint UAF), `GHSA-jr5w-w6x2-84p9` (eMudhra intermediate cert mitigation), and others.
  - `extract-zip` (`<=2.0.1`): `GHSA-jmr9-qjv8-65gv` and `GHSA-7pqw-9j4j-h8q3` (symlink path traversal, CWE-22, CVSS 8.1).
- **Available fix:** `electron@45.8.2` (`isSemVerMajor: true`, 12 major versions ahead of `33.4.11`). Not blindly applied (`npm audit fix --force` avoided) and findings are not suppressed.

## 9. Defects Discovered & Corrected
1. **Unverified external backend could receive operator credentials:**
   - Added `X-AegisOS-Service: aegisos` header on `GET /health` (preserving exact `{"status": "ok"}` JSON body) and added `GET /system/identity?nonce=...` returning HMAC-SHA256 using the active operator token (`aegisos/main.py`, `aegisos/security/policy.py`).
   - Updated `desktop/electron/main.ts` to verify both the header and cryptographic nonce HMAC (`crypto.timingSafeEqual`) before setting `externalVerified = true` and sending `X-Operator-Token` to an external backend; otherwise operator credentials are withheld (`403`).
2. **Sandbox telemetry lacked `execution_id` association:**
   - Added `current_execution_id` `ContextVar` (`aegisos/runtime/sandbox.py`, set in `aegisos/tools/registry.py`) and bounded `sandbox_by_execution` map (`aegisos/observability/metrics.py`).
   - Updated `desktop/src/api/client.ts`, `desktop/src/pages/Executions.tsx`, and `desktop/src/pages/Observability.tsx` so sandbox metrics only render for their exact matching `execution_id`.
3. **Windows ChromaDB file-lock cleanup (`WinError 32`):**
   - Added `ChromaArchivalStore.close()` (`aegisos/memory/archival.py`) and `MemoryManager.close()` (`aegisos/memory/manager.py`), stopping the underlying Chroma system and clearing cache. Verified clean teardown on Windows temp dir in `test_identity_hmac_sandbox_exec_id_and_chroma_close`.
4. **Warning visibility on unverified external backend:**
   - Updated `desktop/src/App.tsx` to display `backendStatus.error` even when `mode === "external"`.

## 10. Remaining Limitations
- Single-process architecture; no distributed locking, multi-worker coordination, or automated crash recovery on startup.
- Abrupt process kills or database outages during finalization leave executions in `RUNNING` until manual recovery.
- Live tool-calling via Ollama remains unverified because no lightweight tool-capable local model (`qwen3:0.6b`) is installed and `llama3:latest` rejects `tools`. Default `Settings.ollama_model` (`llama3.2`) is not installed locally.
- Electron GUI visual verification and screenshots at `1366x768` / `1920x1080` remain untested.
- Upstream `electron` / `extract-zip` advisories remain until a planned major Electron upgrade is tested.
- `sandbox_by_execution` keeps only the latest 100 runs in memory per backend session (not persisted per execution in SQLite).
- Default `agent_tool_permissions` remains `{}` (default-deny).
