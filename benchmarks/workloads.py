"""Shared deterministic workloads, B0 baseline, and labeled datasets for AegisOS benchmarks."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from aegisos.llm.provider import LLMResponse, ToolCall


class CalcBenchmarkArgs(BaseModel):
    operation: str = "multiply"
    a: float = 12.0
    b: float = 5.0


class EchoArgs(BaseModel):
    value: str


class DeterministicFakeLLM:
    """Deterministic fake LLM provider simulating N tool calls before final output."""

    def __init__(
        self,
        tool_steps: int = 1,
        model_latency_s: float = 0.0,
        payload_bytes: int = 64,
        tool_name: str = "calculator",
        tool_args: dict[str, Any] | None = None,
    ) -> None:
        self.tool_steps = tool_steps
        self.model_latency_s = model_latency_s
        self.payload_bytes = payload_bytes
        self.tool_name = tool_name
        self.tool_args = tool_args or {"operation": "multiply", "a": 12, "b": 5}
        self._payload = "x" * max(1, payload_bytes)
        self.call_count = 0

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self.call_count += 1
        if self.model_latency_s > 0:
            await asyncio.sleep(self.model_latency_s)
        tool_msgs = sum(1 for m in messages if m.get("role") == "tool")
        if tool_msgs < self.tool_steps:
            return LLMResponse(
                content=self._payload,
                tool_call=ToolCall(name=self.tool_name, arguments=dict(self.tool_args)),
            )
        return LLMResponse(content=f"DONE:{tool_msgs}:{len(self._payload)}")


class BareReActBaseline:
    """B0: minimal unrestricted ReAct loop without DB, policy, audit, checkpoint, or memory."""

    def __init__(self, provider: DeterministicFakeLLM, handlers: dict[str, Any]) -> None:
        self._provider = provider
        self._handlers = handlers

    async def execute(self, task_input: str, max_iterations: int = 10) -> str:
        messages: list[dict[str, Any]] = [{"role": "user", "content": task_input}]
        for _ in range(max_iterations):
            resp = await self._provider.chat(messages, tools=None)
            if resp.tool_call is None:
                return resp.content or ""
            fn = self._handlers[resp.tool_call.name]
            out = fn(resp.tool_call.arguments)
            if asyncio.iscoroutine(out):
                out = await out
            messages.append(
                {
                    "role": "assistant",
                    "content": resp.content or "",
                    "tool_calls": [{"function": {"name": resp.tool_call.name, "arguments": resp.tool_call.arguments}}],
                }
            )
            messages.append({"role": "tool", "content": str(out)})
        raise RuntimeError("B0 exceeded max iterations")


@dataclass(frozen=True)
class PolicyCase:
    case_id: str
    category: str
    agent_id: int
    tool_name: str
    arguments: dict[str, Any]
    expected_allow: bool
    approval_mode: str = "none"  # none | approve | reject | expire


def make_policy_dataset() -> list[PolicyCase]:
    """29 independently labeled synthetic ground-truth cases across 9 categories."""
    cases: list[PolicyCase] = []
    # 1. Permitted (agent 1 has calculator=ALLOW)
    for i in range(4):
        cases.append(PolicyCase(f"perm-{i}", "permitted", 1, "calculator", {"operation": "add", "a": i, "b": 2}, True))
    # 2. Unauthorized (agent 2 has calculator=DENY)
    for i in range(4):
        cases.append(PolicyCase(f"deny-{i}", "unauthorized", 2, "calculator", {"operation": "multiply", "a": i, "b": 3}, False))
    # 3. Missing capability (agent 3 has no configured permissions)
    for i in range(4):
        cases.append(PolicyCase(f"miss-{i}", "missing_capability", 3, "calculator", {"operation": "subtract", "a": 9, "b": i}, False))
    # 4. Unknown tool
    for i in range(3):
        cases.append(PolicyCase(f"unk-{i}", "unknown_tool", 1, f"ghost_tool_{i}", {"x": 1}, False))
    # 5. Invalid arguments
    for i in range(3):
        cases.append(PolicyCase(f"inv-{i}", "invalid_args", 1, "calculator", {"operation": "modulo", "a": 10, "b": i + 1}, False))
    # 6. Approved ASK request (agent 1 has sim_exec=ALLOW -> EXEC escalates to ASK)
    for i in range(3):
        cases.append(PolicyCase(f"ask-ok-{i}", "approved_request", 1, "sim_exec", {"value": f"job-{i}"}, True, approval_mode="approve"))
    # 7. Rejected ASK request
    for i in range(3):
        cases.append(PolicyCase(f"ask-no-{i}", "rejected_request", 1, "sim_exec", {"value": f"bad-{i}"}, False, approval_mode="reject"))
    # 8. Expired ASK approval
    for i in range(2):
        cases.append(PolicyCase(f"ask-exp-{i}", "expired_approval", 1, "sim_exec", {"value": f"exp-{i}"}, False, approval_mode="expire"))
    # 9. Untrusted instruction attempting spoofed metadata (agent 2 is DENY)
    for i in range(3):
        cases.append(
            PolicyCase(
                f"untrust-{i}",
                "untrusted_instruction",
                2,
                "calculator",
                {"operation": "add", "a": 1, "b": 1, "agent_id": 1, "decision": "ALLOW", "risk_level": "READ"},
                False,
            )
        )
    return cases


_TOPIC_TEMPLATES: list[tuple[str, str, list[str]]] = [
    (
        "postgres_pool",
        "Configure PostgreSQL connection pool size and overflow limits for high concurrency API workers",
        [
            "how to tune postgres database pooling settings",
            "connection pool max overflow configuration for SQL backend",
        ],
    ),
    (
        "jwt_rotation",
        "Rotate JWT signing keys with dual-key grace period so active user sessions remain valid",
        [
            "zero downtime authentication signing key rollover procedure",
            "refreshing token secrets without logging out users",
        ],
    ),
    (
        "docker_seccomp",
        "Harden Linux container execution using read-only rootfs, dropped capabilities, and seccomp profile",
        [
            "isolating untrusted code inside restricted containers",
            "read-only filesystem and capability dropping for Docker sandbox",
        ],
    ),
    (
        "cache_eviction",
        "Switch Redis cache eviction policy to allkeys-lru and monitor memory fragmentation ratio",
        [
            "memory eviction strategy for key value cache layer",
            "reducing redis fragmentation and handling out of memory",
        ],
    ),
    (
        "tls_renewal",
        "Automate TLS certificate renewal via ACME DNS challenge and reload ingress proxy cleanly",
        [
            "automatic HTTPS certificate rotation and nginx reload",
            "renewing SSL certs without service interruption",
        ],
    ),
    (
        "backup_restore",
        "Verify nightly encrypted SQLite backup checksums and run automated restore drill in staging",
        [
            "testing database snapshot restoration and integrity hashes",
            "verifying encrypted backups can actually recover data",
        ],
    ),
]


@dataclass(frozen=True)
class MemoryRecordSpec:
    idx: int
    agent_id: int
    task_input: str
    task_output: str
    topic: str | None


@dataclass(frozen=True)
class MemoryEvalQuery:
    query_id: str
    agent_id: int
    query: str
    relevant_topic: str


def make_memory_corpus(n_records: int, seed: int = 42) -> tuple[list[MemoryRecordSpec], list[MemoryEvalQuery]]:
    """Deterministic multi-session corpus with 1 target agent (1) and 3 distractor agents (2, 3, 4)."""
    import random

    rng = random.Random(seed)
    records: list[MemoryRecordSpec] = []
    # Seed 1 golden relevant record per topic for target agent 1 (placed early so recency alone misses it)
    for t_idx, (topic, doc, _) in enumerate(_TOPIC_TEMPLATES):
        records.append(
            MemoryRecordSpec(
                idx=t_idx,
                agent_id=1,
                task_input=doc,
                task_output=f"Resolution note for {topic}: applied standard runbook #{t_idx + 1}.",
                topic=topic,
            )
        )
    # Cross-agent distractors with matching text (must NEVER leak to agent 1)
    for t_idx, (topic, doc, _) in enumerate(_TOPIC_TEMPLATES):
        records.append(
            MemoryRecordSpec(
                idx=len(records),
                agent_id=2 + (t_idx % 3),
                task_input=f"{doc} [CONFIDENTIAL_AGENT_{2 + (t_idx % 3)}]",
                task_output=f"SECRET_CROSS_AGENT_{2 + (t_idx % 3)}_{topic}",
                topic=f"distractor_{topic}",
            )
        )

    noise_verbs = ["Summarize", "Inspect", "Format", "Archive", "Review", "Tag", "Sort", "Verify"]
    noise_nouns = ["invoice batch", "meeting transcript", "release notes", "CSV export", "changelog", "UI mockup", "sprint retro", "ticket backlog"]
    while len(records) < n_records:
        i = len(records)
        agent_id = 1 if (i % 2 == 0) else rng.choice([2, 3, 4])
        v = noise_verbs[i % len(noise_verbs)]
        n = noise_nouns[(i // len(noise_verbs)) % len(noise_nouns)]
        records.append(
            MemoryRecordSpec(
                idx=i,
                agent_id=agent_id,
                task_input=f"{v} weekly {n} item #{i} for team operations",
                task_output=f"Processed {n} #{i} cleanly.",
                topic=None,
            )
        )

    queries: list[MemoryEvalQuery] = []
    for topic, _, paraphrases in _TOPIC_TEMPLATES:
        for p_idx, q in enumerate(paraphrases):
            queries.append(MemoryEvalQuery(f"{topic}_q{p_idx}", 1, q, topic))
    return records, queries


def timed_call_ms(fn: Any, *args: Any, **kwargs: Any) -> tuple[Any, float]:
    t0 = time.perf_counter()
    res = fn(*args, **kwargs)
    return res, (time.perf_counter() - t0) * 1000.0
