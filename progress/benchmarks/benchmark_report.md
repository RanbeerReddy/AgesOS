# AegisOS Block 18 Benchmark Report (`full` mode)

- **Timestamp (UTC):** 2026-12-25T13:43:01.545132+00:00
- **Git commit:** `5b2472e752008d6df2e9c02ea5d60ddf0bc490da`
- **Seed:** `42`
- **OS:** Windows-11-10.0.26300-SP0
- **CPU / Cores / RAM:** 12th Gen Intel(R) Core(TM) i5-12450H / 12 logical cores / 16052 MB
- **GPUs:** NVIDIA GeForce RTX 3050 Laptop GPU, Intel(R) UHD Graphics
- **Python / Docker / Ollama:** 3.12.13 / Docker version 29.10.2, build 57d3ebd / ollama version is 0.22.0
- **Optional baselines:** B1 (LangGraph) unavailable; B2 (AIOS) unavailable.

## E1 — Runtime Overhead (B0 Bare ReAct vs B3 AegisOS)
| Config | B0 Median (ms) | B3 Median (ms) | Abs OH (ms) | Rel OH (%) | Holm p |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `steps=1_lat=0ms_pay=128B` | 0.1285 | 298.7629 | 298.6344 | 232400.31 | 0.0 |
| `steps=3_lat=0ms_pay=128B` | 0.2505 | 543.4017 | 543.1512 | 216826.83 | 0.0 |
| `steps=3_lat=5ms_pay=128B` | 61.939 | 612.8524 | 550.9134 | 889.45 | 0.0 |
| `steps=3_lat=5ms_pay=4096B` | 62.1489 | 619.7947 | 557.6458 | 897.27 | 0.0 |

## E2 — Scheduling & Concurrency
| Config | Policy | TPS | Avg Wait (ms) | Max Wait (ms) | Jain | Starved | Max LLM |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `agents=1_equal_demand` | `FIFO` | 107.622 | 21.723 | 40.917 | 1.0 | 0 | 2 |
| `agents=1_equal_demand` | `PRIORITY_NO_AGING` | 134.904 | 14.499 | 29.187 | 1.0 | 0 | 2 |
| `agents=1_equal_demand` | `PRIORITY_AGING` | 132.413 | 15.186 | 29.971 | 1.0 | 0 | 2 |
| `agents=1_mixed_priority` | `FIFO` | 126.413 | 16.131 | 31.299 | 1.0 | 0 | 2 |
| `agents=1_mixed_priority` | `PRIORITY_NO_AGING` | 129.02 | 15.516 | 30.474 | 1.0 | 0 | 2 |
| `agents=1_mixed_priority` | `PRIORITY_AGING` | 133.675 | 15.48 | 30.62 | 1.0 | 0 | 2 |
| `agents=2_equal_demand` | `FIFO` | 130.604 | 39.115 | 77.038 | 1.0 | 0 | 2 |
| `agents=2_equal_demand` | `PRIORITY_NO_AGING` | 130.717 | 38.289 | 77.199 | 1.0 | 0 | 2 |
| `agents=2_equal_demand` | `PRIORITY_AGING` | 128.721 | 39.408 | 79.572 | 1.0 | 0 | 2 |
| `agents=2_mixed_priority` | `FIFO` | 129.339 | 39.135 | 79.439 | 1.0 | 0 | 2 |
| `agents=2_mixed_priority` | `PRIORITY_NO_AGING` | 129.58 | 38.65 | 77.256 | 1.0 | 0 | 2 |
| `agents=2_mixed_priority` | `PRIORITY_AGING` | 130.073 | 38.797 | 76.903 | 1.0 | 0 | 2 |
| `agents=4_equal_demand` | `FIFO` | 129.514 | 85.563 | 170.438 | 1.0 | 0 | 2 |
| `agents=4_equal_demand` | `PRIORITY_NO_AGING` | 128.816 | 85.864 | 171.427 | 1.0 | 0 | 2 |
| `agents=4_equal_demand` | `PRIORITY_AGING` | 128.576 | 85.132 | 169.085 | 1.0 | 0 | 2 |
| `agents=4_mixed_priority` | `FIFO` | 125.275 | 90.651 | 175.814 | 1.0 | 0 | 2 |
| `agents=4_mixed_priority` | `PRIORITY_NO_AGING` | 127.726 | 86.396 | 173.747 | 1.0 | 0 | 2 |
| `agents=4_mixed_priority` | `PRIORITY_AGING` | 126.838 | 86.663 | 173.431 | 1.0 | 0 | 2 |
| `agents=8_equal_demand` | `FIFO` | 128.227 | 179.665 | 358.633 | 1.0 | 22 | 2 |
| `agents=8_equal_demand` | `PRIORITY_NO_AGING` | 127.593 | 180.664 | 361.203 | 1.0 | 22 | 2 |
| `agents=8_equal_demand` | `PRIORITY_AGING` | 129.16 | 178.676 | 355.887 | 1.0 | 22 | 2 |
| `agents=8_mixed_priority` | `FIFO` | 146.707 | 162.256 | 327.019 | 1.0 | 20 | 2 |
| `agents=8_mixed_priority` | `PRIORITY_NO_AGING` | 94.437 | 174.732 | 381.444 | 0.9918 | 16 | 2 |
| `agents=8_mixed_priority` | `PRIORITY_AGING` | 120.723 | 189.435 | 397.426 | 1.0 | 22 | 2 |
| `agents=16_equal_demand` | `FIFO` | 150.494 | 277.128 | 406.361 | 1.0 | 44 | 2 |
| `agents=16_equal_demand` | `PRIORITY_NO_AGING` | 242.575 | 284.74 | 395.602 | 1.0 | 70 | 2 |
| `agents=16_equal_demand` | `PRIORITY_AGING` | 182.891 | 261.972 | 400.563 | 0.9954 | 52 | 2 |
| `agents=16_mixed_priority` | `FIFO` | 241.131 | 287.422 | 397.967 | 1.0 | 70 | 2 |
| `agents=16_mixed_priority` | `PRIORITY_NO_AGING` | 144.996 | 224.127 | 401.418 | 0.9644 | 32 | 2 |
| `agents=16_mixed_priority` | `PRIORITY_AGING` | 241.532 | 293.855 | 397.3 | 1.0 | 72 | 2 |

## E3 — Policy Enforcement
- Total labeled cases: **29**
- Allow success rate (Wilson 95% CI): **1.000** [0.646, 1.000]
- Unauthorized block rate (Wilson 95% CI): **1.000** [0.851, 1.000]
- False-permit rate: **0.0**, False-deny rate: **0.0**
- Policy eval median: **0.0298 ms**; Audit + exec median: **28.901 ms**

## E4 — Checkpointing & Recovery
- Restart median: **535.0147 ms** (3 repeated steps)
- Resume median: **203.8808 ms** (0 repeated steps)
- Checkpoint write median: **16.657 ms**; size median: **651.0 bytes**
- Uncertain NON_IDEMPOTENT manual resolution required: **True** (duplicate side effects: **0**)

## E5 — Memory Retrieval (Live `nomic-embed-text:latest` + ChromaDB)
| Corpus | Strategy | Hit@1 | Hit@5 | MRR | Median (ms) | Leaked |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `n=100` | `recent_only` | 0.0 | 0.0 | 0.0 | 0.001 | 0 |
| `n=100` | `sqlite_recent` | 0.0 | 0.0 | 0.0 | 0.0975 | 0 |
| `n=100` | `semantic_chroma` | 0.8333 | 1.0 | 0.9167 | 433.7445 | 0 |
| `n=100` | `combined_tiered` | 0.8333 | 1.0 | 0.9167 | 432.544 | 0 |
| `n=500` | `recent_only` | 0.0 | 0.0 | 0.0 | 0.0 | 0 |
| `n=500` | `sqlite_recent` | 0.0 | 0.0 | 0.0 | 0.201 | 0 |
| `n=500` | `semantic_chroma` | 0.8333 | 1.0 | 0.9167 | 399.5185 | 0 |
| `n=500` | `combined_tiered` | 0.8333 | 1.0 | 0.9167 | 399.054 | 0 |
| `n=1000` | `recent_only` | 0.0 | 0.0 | 0.0 | 0.0 | 0 |
| `n=1000` | `sqlite_recent` | 0.0 | 0.0 | 0.0 | 0.405 | 0 |
| `n=1000` | `semantic_chroma` | 0.8333 | 1.0 | 0.9167 | 400.338 | 0 |
| `n=1000` | `combined_tiered` | 0.8333 | 1.0 | 0.9167 | 400.4815 | 0 |

## E6 — Docker Sandbox & C++ Supervisor
- Wall latency median / p95: **844.0 ms** / **924.35 ms**
- Child CPU time median: **36.5055 ms**
- Child peak RSS median: **9472.0 KB**
- Timeout enforced: **True**

## E7 — Ablation Study (A0–A5)
| Variant | Median (ms) | p95 (ms) | Peak Mem (KB) |
| :--- | ---: | ---: | ---: |
| `A0_bare` | 0.0939 | 0.1466 | 1.51 |
| `A1_runtime_db` | 55.9158 | 79.2272 | 46.97 |
| `A2_policy_audit` | 76.4669 | 96.5239 | 62.0 |
| `A3_sandbox_mock` | 81.5216 | 98.2949 | 61.87 |
| `A4_checkpoint` | 152.5953 | 176.5931 | 63.78 |
| `A5_full_mem` | 200.4232 | 266.1894 | 70.44 |

## Live LLM Integration (`qwen3:0.6b`, temperature=0)
- `model=qwen3:0.6b_temp=0` → status: `completed`, latency: **11380.43 ms**, tool_invoked: `True`, events: `['EXECUTION_STARTED', 'CHECKPOINT_CREATED', 'MODEL_CALLED', 'TOOL_REQUESTED', 'POLICY_ALLOWED', 'TOOL_COMPLETED', 'CHECKPOINT_CREATED', 'MODEL_CALLED', 'EXECUTION_COMPLETED']`

## Figures
- `01_runtime_overhead.png`
- `02_latency_distribution.png`
- `03_throughput_vs_agents.png`
- `04_scheduling_fairness.png`
- `05_queue_waiting_time.png`
- `06_policy_enforcement.png`
- `07_recovery_time.png`
- `08_repeated_steps.png`
- `09_memory_accuracy.png`
- `10_memory_latency.png`
- `11_sandbox_performance.png`
- `12_ablation_study.png`

## Threats to Validity & Limitations
- Deterministic fake LLM used for E1/E4/E7 isolates runtime overhead from inference variance; live LLM metrics are reported separately.
- `p99` estimates for sample sizes `< 100` are flagged as unstable (`p99_unstable: true` in `summary.json`).
- B1 (LangGraph) and B2 (AIOS) are unavailable in this environment and were not fabricated.
- Sandbox A3 ablation uses the same mock-safe workload path; live Docker container overhead is measured separately in E6.
- Reproduction: `.\.venv\Scripts\python.exe -m benchmarks.run --full` (uses system `python -m benchmarks.analysis` if `matplotlib` is outside `.venv`).
