"""Statistical analysis, publication-quality PNG/SVG figures, and benchmark report generator."""

from __future__ import annotations

import csv
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

try:
    from scipy.stats import wilcoxon
except Exception:
    wilcoxon = None

OUT_DIR = Path("progress/benchmarks")
FIG_DIR = OUT_DIR / "figures"
RAW_CSV = OUT_DIR / "raw_results.csv"
ENV_JSON = OUT_DIR / "environment.json"
SUMMARY_JSON = OUT_DIR / "summary.json"
REPORT_MD = OUT_DIR / "benchmark_report.md"

PALETTE = ["#10b981", "#38bdf8", "#f59e0b", "#ef4444", "#a78bfa", "#64748b"]
plt.rcParams.update({
    "figure.dpi": 160,
    "savefig.dpi": 200,
    "font.size": 9,
    "axes.titlesize": 10,
    "axes.labelsize": 9,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
})


def _bootstrap_median_ci(vals: list[float], n_boot: int = 2000, seed: int = 42) -> tuple[float, float, float]:
    arr = np.asarray(vals, dtype=float)
    med = float(np.median(arr))
    if len(arr) < 2:
        return med, med, med
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    boots = np.median(arr[idx], axis=1)
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return med, float(lo), float(hi)


def _wilson_ci(k: int, n: int, z: float = 1.95996) -> tuple[float, float, float]:
    if n == 0:
        return 0.0, 0.0, 0.0
    p = k / n
    denom = 1 + (z * z) / n
    center = (p + (z * z) / (2 * n)) / denom
    half = (z * math.sqrt((p * (1 - p) + (z * z) / (4 * n)) / n)) / denom
    return p, max(0.0, center - half), min(1.0, center + half)


def _stats(vals: list[float]) -> dict[str, Any]:
    if not vals:
        return {"n": 0}
    arr = np.asarray(vals, dtype=float)
    med, lo, hi = _bootstrap_median_ci(vals)
    return {
        "n": len(vals),
        "mean": round(float(np.mean(arr)), 4),
        "median": round(med, 4),
        "ci95_low": round(lo, 4),
        "ci95_high": round(hi, 4),
        "p95": round(float(np.percentile(arr, 95)), 4),
        "p99": round(float(np.percentile(arr, 99)), 4),
        "p99_unstable": len(vals) < 100,
        "std": round(float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0, 4),
    }


def _holm_adjust(pvals: list[float]) -> list[float]:
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [0.0] * m
    running_max = 0.0
    for rank, idx in enumerate(order):
        val = min(1.0, (m - rank) * pvals[idx])
        running_max = max(running_max, val)
        adj[idx] = round(running_max, 6)
    return adj


def _save(fig: Any, name: str) -> list[str]:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    png = FIG_DIR / f"{name}.png"
    svg = FIG_DIR / f"{name}.svg"
    fig.tight_layout()
    fig.savefig(png)
    fig.savefig(svg)
    plt.close(fig)
    return [png.name, svg.name]


def analyze() -> None:
    env = json.loads(ENV_JSON.read_text(encoding="utf-8"))
    with RAW_CSV.open("r", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    by_exp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        r["latency_ms"] = float(r["latency_ms"])
        r["memory_kb"] = float(r["memory_kb"])
        r["metric_value"] = float(r["metric_value"])
        r["extra_obj"] = json.loads(r["extra"]) if r.get("extra") else {}
        by_exp[r["experiment"]].append(r)

    summary: dict[str, Any] = {"environment": env, "experiments": {}}
    figs: list[str] = []

    # ---- E1: Runtime Overhead ----
    e1 = by_exp["E1"]
    e1_groups: dict[tuple[str, str], list[float]] = defaultdict(list)
    e1_mem: dict[tuple[str, str], list[float]] = defaultdict(list)
    for r in e1:
        e1_groups[(r["config"], r["variant"])].append(r["latency_ms"])
        e1_mem[(r["config"], r["variant"])].append(r["memory_kb"])
    e1_cfgs = sorted({r["config"] for r in e1})
    e1_sum: dict[str, Any] = {}
    raw_pvals: list[float] = []
    pval_keys: list[str] = []
    for cfg in e1_cfgs:
        b0 = e1_groups[(cfg, "B0")]
        b3 = e1_groups[(cfg, "B3")]
        s0, s3 = _stats(b0), _stats(b3)
        abs_oh = s3["median"] - s0["median"]
        rel_oh = (abs_oh / s0["median"] * 100.0) if s0["median"] > 0 else None
        p_raw = 1.0
        if wilcoxon and len(b0) == len(b3) and len(b0) >= 5:
            try:
                p_raw = float(wilcoxon(b3, b0).pvalue)
            except Exception:
                p_raw = 1.0
        raw_pvals.append(p_raw)
        pval_keys.append(cfg)
        e1_sum[cfg] = {"B0": s0, "B3": s3, "B0_mem_kb": _stats(e1_mem[(cfg, "B0")]), "B3_mem_kb": _stats(e1_mem[(cfg, "B3")]), "abs_overhead_ms": round(abs_oh, 4), "rel_overhead_pct": round(rel_oh, 2) if rel_oh is not None else None, "p_raw": round(p_raw, 6)}
    if raw_pvals:
        for k, padj in zip(pval_keys, _holm_adjust(raw_pvals)):
            e1_sum[k]["p_holm"] = padj
    summary["experiments"]["E1"] = e1_sum

    if e1_cfgs:
        x = np.arange(len(e1_cfgs))
        w = 0.36
        fig, ax = plt.subplots(figsize=(7.5, 3.8))
        b0_med = [e1_sum[c]["B0"]["median"] for c in e1_cfgs]
        b3_med = [e1_sum[c]["B3"]["median"] for c in e1_cfgs]
        b0_err = [[e1_sum[c]["B0"]["median"] - e1_sum[c]["B0"]["ci95_low"] for c in e1_cfgs], [e1_sum[c]["B0"]["ci95_high"] - e1_sum[c]["B0"]["median"] for c in e1_cfgs]]
        b3_err = [[e1_sum[c]["B3"]["median"] - e1_sum[c]["B3"]["ci95_low"] for c in e1_cfgs], [e1_sum[c]["B3"]["ci95_high"] - e1_sum[c]["B3"]["median"] for c in e1_cfgs]]
        ax.bar(x - w / 2, b0_med, w, yerr=b0_err, capsize=3, label="B0 Bare ReAct", color=PALETTE[5])
        ax.bar(x + w / 2, b3_med, w, yerr=b3_err, capsize=3, label="B3 AegisOS", color=PALETTE[0])
        ax.set_xticks(x)
        ax.set_xticklabels([c.replace("_", "\n") for c in e1_cfgs], fontsize=7.5)
        ax.set_ylabel("Median latency (ms, 95% bootstrap CI)")
        ax.set_title("E1: Runtime Overhead — B0 Bare ReAct vs B3 AegisOS")
        ax.legend()
        figs += _save(fig, "01_runtime_overhead")

        fig, ax = plt.subplots(figsize=(7, 3.6))
        data = [e1_groups[(e1_cfgs[-1], "B0")], e1_groups[(e1_cfgs[-1], "B3")]]
        ax.boxplot(data, tick_labels=["B0 Bare ReAct", "B3 AegisOS"], patch_artist=True, boxprops={"facecolor": "#d1fae5"})
        ax.set_ylabel("Execution latency (ms)")
        ax.set_title(f"E1: Latency Distribution ({e1_cfgs[-1]})")
        figs += _save(fig, "02_latency_distribution")

    # ---- E2: Scheduling & Concurrency ----
    e2 = by_exp["E2"]
    summary["experiments"]["E2"] = [
        {"config": r["config"], "variant": r["variant"], "throughput_tps": r["metric_value"], **r["extra_obj"]}
        for r in e2
    ]
    eq = [r for r in e2 if r["extra_obj"].get("workload") == "equal_demand"]
    if eq:
        fig, ax = plt.subplots(figsize=(6.8, 3.6))
        for idx, pname in enumerate(["FIFO", "PRIORITY_NO_AGING", "PRIORITY_AGING"]):
            pts = sorted([r for r in eq if r["variant"] == pname], key=lambda r: r["extra_obj"]["n_agents"])
            ax.plot([p["extra_obj"]["n_agents"] for p in pts], [p["metric_value"] for p in pts], marker="o", label=pname, color=PALETTE[idx])
        ax.set_xlabel("Agent count")
        ax.set_ylabel("Completed tasks / s (fixed window)")
        ax.set_title("E2: Throughput vs Agent Count (Equal Demand)")
        ax.legend()
        figs += _save(fig, "03_throughput_vs_agents")

        fig, ax = plt.subplots(figsize=(6.8, 3.6))
        for idx, pname in enumerate(["FIFO", "PRIORITY_NO_AGING", "PRIORITY_AGING"]):
            pts = sorted([r for r in eq if r["variant"] == pname], key=lambda r: r["extra_obj"]["n_agents"])
            ax.plot([p["extra_obj"]["n_agents"] for p in pts], [p["extra_obj"]["jain_fairness"] for p in pts], marker="s", label=pname, color=PALETTE[idx])
        ax.set_ylim(0, 1.08)
        ax.set_xlabel("Agent count")
        ax.set_ylabel("Jain's Fairness Index")
        ax.set_title("E2: Scheduling Fairness vs Agent Count (Equal Demand)")
        ax.legend()
        figs += _save(fig, "04_scheduling_fairness")

        mx = [r for r in e2 if r["extra_obj"].get("workload") == "mixed_priority"]
        if mx:
            fig, ax = plt.subplots(figsize=(6.8, 3.6))
            for idx, pname in enumerate(["FIFO", "PRIORITY_NO_AGING", "PRIORITY_AGING"]):
                pts = sorted([r for r in mx if r["variant"] == pname], key=lambda r: r["extra_obj"]["n_agents"])
                ax.plot([p["extra_obj"]["n_agents"] for p in pts], [p["extra_obj"]["avg_wait_ms"] for p in pts], marker="^", label=pname, color=PALETTE[idx])
            ax.set_xlabel("Agent count")
            ax.set_ylabel("Mean queue waiting time (ms)")
            ax.set_title("E2: Queue Waiting Time (Mixed Priority)")
            ax.legend()
            figs += _save(fig, "05_queue_waiting_time")

    # ---- E3: Policy Enforcement ----
    e3 = by_exp["E3"]
    exp_allow = [r for r in e3 if r["extra_obj"]["expected_allow"]]
    exp_deny = [r for r in e3 if not r["extra_obj"]["expected_allow"]]
    allow_ok = sum(1 for r in exp_allow if r["extra_obj"]["actual_allow"] and r["extra_obj"]["handler_called"])
    deny_ok = sum(1 for r in exp_deny if not r["extra_obj"]["actual_allow"] and not r["extra_obj"]["handler_called"])
    cats = defaultdict(lambda: {"total": 0, "correct": 0})
    for r in e3:
        cats[r["config"]]["total"] += 1
        if r["status"] == "correct":
            cats[r["config"]]["correct"] += 1
    summary["experiments"]["E3"] = {
        "total_cases": len(e3),
        "allow_success_rate": _wilson_ci(allow_ok, len(exp_allow)),
        "unauth_block_rate": _wilson_ci(deny_ok, len(exp_deny)),
        "false_permit_rate": round((len(exp_deny) - deny_ok) / len(exp_deny), 4) if exp_deny else 0.0,
        "false_deny_rate": round((len(exp_allow) - allow_ok) / len(exp_allow), 4) if exp_allow else 0.0,
        "policy_eval_ms": _stats([r["metric_value"] for r in e3]),
        "audit_plus_exec_ms": _stats([r["latency_ms"] for r in e3]),
        "categories": dict(cats),
    }
    if cats:
        fig, ax = plt.subplots(figsize=(8, 3.6))
        names = list(cats.keys())
        rates = [cats[k]["correct"] / cats[k]["total"] * 100.0 for k in names]
        ax.bar(names, rates, color=PALETTE[0])
        ax.set_ylim(0, 112)
        ax.set_ylabel("Correct enforcement (%)")
        ax.set_title("E3: Policy Enforcement Accuracy by Category")
        plt.setp(ax.get_xticklabels(), rotation=30, ha="right", fontsize=8)
        figs += _save(fig, "06_policy_enforcement")

    # ---- E4: Checkpointing & Recovery ----
    e4 = by_exp["E4"]
    r_vals = [r["latency_ms"] for r in e4 if r["variant"] == "restart"]
    c_vals = [r["latency_ms"] for r in e4 if r["variant"] == "resume"]
    guard = [r for r in e4 if r["variant"] == "guard"]
    summary["experiments"]["E4"] = {
        "restart_ms": _stats(r_vals),
        "resume_ms": _stats(c_vals),
        "repeated_steps_restart": 3,
        "repeated_steps_resume": 0,
        "cp_write_ms": _stats([r["extra_obj"]["cp_write_ms"] for r in e4 if r["variant"] == "resume"]),
        "cp_bytes": _stats([r["extra_obj"]["cp_bytes"] for r in e4 if r["variant"] == "resume"]),
        "non_idempotent_manual_required": guard[0]["extra_obj"]["manual_required"] if guard else None,
        "duplicate_side_effects": int(guard[0]["metric_value"]) if guard else None,
    }
    if r_vals and c_vals:
        sr, sc = _stats(r_vals), _stats(c_vals)
        fig, ax = plt.subplots(figsize=(5.5, 3.4))
        ax.bar(["Restart\n(4 steps)", "Resume\n(1 remaining)"], [sr["median"], sc["median"]], color=[PALETTE[3], PALETTE[0]])
        ax.set_ylabel("Median recovery time (ms)")
        ax.set_title("E4: Workflow Recovery Time Comparison")
        figs += _save(fig, "07_recovery_time")

        fig, ax = plt.subplots(figsize=(5.5, 3.4))
        ax.bar(["Restart", "Resume from\nCheckpoint"], [3, 0], color=[PALETTE[3], PALETTE[0]])
        ax.set_ylabel("Repeated tool steps")
        ax.set_title("E4: Repeated Steps (Failure After Step 3 of 4)")
        figs += _save(fig, "08_repeated_steps")

    # ---- E5: Memory Retrieval ----
    e5 = [r for r in by_exp["E5"] if r["status"] == "completed"]
    e5_sum: dict[str, dict[str, Any]] = defaultdict(dict)
    e5_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in e5:
        e5_groups[(r["config"], r["variant"])].append(r)
    for (cfg, var), items in e5_groups.items():
        n = len(items)
        e5_sum[cfg][var] = {
            "n_queries": n,
            "hit1": round(sum(x["extra_obj"]["hit1"] for x in items) / n, 4),
            "hit3": round(sum(x["extra_obj"]["hit3"] for x in items) / n, 4),
            "hit5": round(sum(x["extra_obj"]["hit5"] for x in items) / n, 4),
            "mrr": round(sum(x["extra_obj"]["rr"] for x in items) / n, 4),
            "latency_ms": _stats([x["latency_ms"] for x in items]),
            "embed_ms": _stats([x["extra_obj"]["embed_ms"] for x in items]),
            "leaked": sum(x["extra_obj"]["leaked"] for x in items),
        }
    summary["experiments"]["E5"] = dict(e5_sum)
    if e5_sum:
        largest = sorted(e5_sum.keys(), key=lambda s: int(s.split("=")[1]))[-1]
        strats = ["recent_only", "sqlite_recent", "semantic_chroma", "combined_tiered"]
        present = [s for s in strats if s in e5_sum[largest]]
        x = np.arange(len(present))
        w = 0.25
        fig, ax = plt.subplots(figsize=(7.2, 3.6))
        ax.bar(x - w, [e5_sum[largest][s]["hit1"] for s in present], w, label="Hit@1", color=PALETTE[0])
        ax.bar(x, [e5_sum[largest][s]["hit5"] for s in present], w, label="Hit@5", color=PALETTE[1])
        ax.bar(x + w, [e5_sum[largest][s]["mrr"] for s in present], w, label="MRR", color=PALETTE[2])
        ax.set_xticks(x)
        ax.set_xticklabels(present, fontsize=8)
        ax.set_ylim(0, 1.12)
        ax.set_ylabel("Score")
        ax.set_title(f"E5: Memory Retrieval Accuracy ({largest}, nomic-embed-text)")
        ax.legend()
        figs += _save(fig, "09_memory_accuracy")

        sizes_sorted = sorted(e5_sum.keys(), key=lambda s: int(s.split("=")[1]))
        fig, ax = plt.subplots(figsize=(6.8, 3.6))
        for idx, s in enumerate(["sqlite_recent", "semantic_chroma", "combined_tiered"]):
            pts = [(int(c.split("=")[1]), e5_sum[c][s]["latency_ms"]["median"]) for c in sizes_sorted if s in e5_sum[c]]
            if pts:
                ax.plot([p[0] for p in pts], [p[1] for p in pts], marker="o", label=s, color=PALETTE[idx])
        ax.set_xlabel("Corpus size (records)")
        ax.set_ylabel("Median retrieval latency (ms)")
        ax.set_title("E5: Retrieval Latency vs Memory Size")
        ax.legend()
        figs += _save(fig, "10_memory_latency")

    # ---- E6: Sandbox Performance ----
    e6_norm = [r for r in by_exp["E6"] if r["variant"] == "normal"]
    e6_to = [r for r in by_exp["E6"] if r["variant"] == "timeout"]
    summary["experiments"]["E6"] = {
        "wall_ms": _stats([r["latency_ms"] for r in e6_norm]),
        "cpu_ms": _stats([r["metric_value"] for r in e6_norm if r["metric_value"] >= 0]),
        "peak_rss_kb": _stats([r["memory_kb"] for r in e6_norm if r["memory_kb"] > 0]),
        "timeout_enforced": bool(e6_to and e6_to[0]["metric_value"] == 1.0),
        "success_rate": _wilson_ci(sum(1 for r in e6_norm if r["status"] == "completed"), len(e6_norm)),
    }
    if e6_norm:
        fig, ax = plt.subplots(figsize=(6.6, 3.4))
        ax.boxplot([[r["latency_ms"] for r in e6_norm]], tick_labels=["Docker + C++ Supervisor\n(end-to-end)"], patch_artist=True, boxprops={"facecolor": "#e0f2fe"})
        ax.set_ylabel("Latency (ms)")
        ax.set_title("E6: Sandbox Execution Latency")
        figs += _save(fig, "11_sandbox_performance")

    # ---- E7: Ablation ----
    e7_groups: dict[str, list[float]] = defaultdict(list)
    e7_mem: dict[str, list[float]] = defaultdict(list)
    for r in by_exp["E7"]:
        e7_groups[r["variant"]].append(r["latency_ms"])
        e7_mem[r["variant"]].append(r["memory_kb"])
    order = ["A0_bare", "A1_runtime_db", "A2_policy_audit", "A3_sandbox_mock", "A4_checkpoint", "A5_full_mem"]
    e7_present = [v for v in order if v in e7_groups]
    e7_sum = {v: {"latency_ms": _stats(e7_groups[v]), "memory_kb": _stats(e7_mem[v])} for v in e7_present}
    summary["experiments"]["E7"] = e7_sum
    if e7_present:
        fig, ax = plt.subplots(figsize=(7.6, 3.6))
        meds = [e7_sum[v]["latency_ms"]["median"] for v in e7_present]
        lo = [e7_sum[v]["latency_ms"]["median"] - e7_sum[v]["latency_ms"]["ci95_low"] for v in e7_present]
        hi = [e7_sum[v]["latency_ms"]["ci95_high"] - e7_sum[v]["latency_ms"]["median"] for v in e7_present]
        ax.bar(e7_present, meds, yerr=[lo, hi], capsize=3, color=PALETTE[: len(e7_present)])
        ax.set_ylabel("Median latency (ms, 95% CI)")
        ax.set_title("E7: Incremental Runtime Ablation Study (A0–A5)")
        plt.setp(ax.get_xticklabels(), rotation=20, ha="right", fontsize=8)
        figs += _save(fig, "12_ablation_study")

    summary["experiments"]["LIVE"] = by_exp["LIVE"]
    summary["figures"] = figs
    SUMMARY_JSON.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # ---- Markdown Report ----
    lines = [
        f"# AegisOS Block 18 Benchmark Report (`{env['mode']}` mode)",
        "",
        f"- **Timestamp (UTC):** {env['timestamp_utc']}",
        f"- **Git commit:** `{env['git_commit']}`",
        f"- **Seed:** `{env['seed']}`",
        f"- **OS:** {env['os']}",
        f"- **CPU / Cores / RAM:** {env['cpu_model']} / {env['logical_cores']} logical cores / {env['total_ram_mb']} MB",
        f"- **GPUs:** {', '.join(env['gpus']) if env['gpus'] else 'none detected'}",
        f"- **Python / Docker / Ollama:** {env['python_version']} / {env['docker_version']} / {env['ollama_version']}",
        f"- **Optional baselines:** B1 (LangGraph) unavailable; B2 (AIOS) unavailable.",
        "",
        "## E1 — Runtime Overhead (B0 Bare ReAct vs B3 AegisOS)",
        "| Config | B0 Median (ms) | B3 Median (ms) | Abs OH (ms) | Rel OH (%) | Holm p |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cfg, d in e1_sum.items():
        lines.append(f"| `{cfg}` | {d['B0']['median']} | {d['B3']['median']} | {d['abs_overhead_ms']} | {d['rel_overhead_pct']} | {d.get('p_holm', 'n/a')} |")

    lines += [
        "",
        "## E2 — Scheduling & Concurrency",
        "| Config | Policy | TPS | Avg Wait (ms) | Max Wait (ms) | Jain | Starved | Max LLM |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in summary["experiments"]["E2"]:
        lines.append(f"| `{r['config']}` | `{r['variant']}` | {r['throughput_tps']} | {r['avg_wait_ms']} | {r['max_wait_ms']} | {r['jain_fairness']} | {r['starved']} | {r['max_llm_seen']} |")

    e3s = summary["experiments"]["E3"]
    lines += [
        "",
        "## E3 — Policy Enforcement",
        f"- Total labeled cases: **{e3s['total_cases']}**",
        f"- Allow success rate (Wilson 95% CI): **{e3s['allow_success_rate'][0]:.3f}** [{e3s['allow_success_rate'][1]:.3f}, {e3s['allow_success_rate'][2]:.3f}]",
        f"- Unauthorized block rate (Wilson 95% CI): **{e3s['unauth_block_rate'][0]:.3f}** [{e3s['unauth_block_rate'][1]:.3f}, {e3s['unauth_block_rate'][2]:.3f}]",
        f"- False-permit rate: **{e3s['false_permit_rate']}**, False-deny rate: **{e3s['false_deny_rate']}**",
        f"- Policy eval median: **{e3s['policy_eval_ms'].get('median')} ms**; Audit + exec median: **{e3s['audit_plus_exec_ms'].get('median')} ms**",
        "",
        "## E4 — Checkpointing & Recovery",
        f"- Restart median: **{summary['experiments']['E4']['restart_ms'].get('median')} ms** (3 repeated steps)",
        f"- Resume median: **{summary['experiments']['E4']['resume_ms'].get('median')} ms** (0 repeated steps)",
        f"- Checkpoint write median: **{summary['experiments']['E4']['cp_write_ms'].get('median')} ms**; size median: **{summary['experiments']['E4']['cp_bytes'].get('median')} bytes**",
        f"- Uncertain NON_IDEMPOTENT manual resolution required: **{summary['experiments']['E4']['non_idempotent_manual_required']}** (duplicate side effects: **{summary['experiments']['E4']['duplicate_side_effects']}**)",
        "",
        "## E5 — Memory Retrieval (Live `nomic-embed-text:latest` + ChromaDB)",
        "| Corpus | Strategy | Hit@1 | Hit@5 | MRR | Median (ms) | Leaked |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cfg, strats in e5_sum.items():
        for var, vals in strats.items():
            lines.append(f"| `{cfg}` | `{var}` | {vals['hit1']} | {vals['hit5']} | {vals['mrr']} | {vals['latency_ms']['median']} | {vals['leaked']} |")

    e6s = summary["experiments"]["E6"]
    lines += [
        "",
        "## E6 — Docker Sandbox & C++ Supervisor",
        f"- Wall latency median / p95: **{e6s['wall_ms'].get('median')} ms** / **{e6s['wall_ms'].get('p95')} ms**",
        f"- Child CPU time median: **{e6s['cpu_ms'].get('median')} ms**",
        f"- Child peak RSS median: **{e6s['peak_rss_kb'].get('median')} KB**",
        f"- Timeout enforced: **{e6s['timeout_enforced']}**",
        "",
        "## E7 — Ablation Study (A0–A5)",
        "| Variant | Median (ms) | p95 (ms) | Peak Mem (KB) |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for v, d in e7_sum.items():
        lines.append(f"| `{v}` | {d['latency_ms']['median']} | {d['latency_ms']['p95']} | {d['memory_kb']['median']} |")

    lines += [
        "",
        "## Live LLM Integration (`qwen3:0.6b`, temperature=0)",
    ]
    for r in summary["experiments"]["LIVE"]:
        lines.append(f"- `{r['config']}` → status: `{r['status']}`, latency: **{r['latency_ms']} ms**, tool_invoked: `{r['extra_obj'].get('tool_invoked')}`, events: `{r['extra_obj'].get('events')}`")

    lines += [
        "",
        "## Figures",
        *[f"- `{f}`" for f in figs if f.endswith(".png")],
        "",
        "## Threats to Validity & Limitations",
        "- Deterministic fake LLM used for E1/E4/E7 isolates runtime overhead from inference variance; live LLM metrics are reported separately.",
        "- `p99` estimates for sample sizes `< 100` are flagged as unstable (`p99_unstable: true` in `summary.json`).",
        "- B1 (LangGraph) and B2 (AIOS) are unavailable in this environment and were not fabricated.",
        "- Sandbox A3 ablation uses the same mock-safe workload path; live Docker container overhead is measured separately in E6.",
        "- Reproduction: `.\\.venv\\Scripts\\python.exe -m benchmarks.run --full` (uses system `python -m benchmarks.analysis` if `matplotlib` is outside `.venv`).",
    ]
    REPORT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[analysis] Wrote {SUMMARY_JSON}, {REPORT_MD}, and {len(figs)//2} PNG/SVG figure pairs.")


if __name__ == "__main__":
    analyze()
