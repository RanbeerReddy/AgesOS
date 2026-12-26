"""Lightweight single-process runtime metrics and duration tracking."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from aegisos.database.models import Execution, ExecutionStatus
from aegisos.runtime.limits import resource_limiter
from aegisos.runtime.manager import runtime_manager


@dataclass
class _DurationStat:
    count: int = 0
    total_seconds: float = 0.0
    last_seconds: float | None = None

    def record(self, seconds: float) -> None:
        if seconds < 0:
            return
        self.count += 1
        self.total_seconds += seconds
        self.last_seconds = seconds

    def to_dict(self) -> dict[str, int | float | None]:
        return {
            "count": self.count,
            "total_seconds": round(self.total_seconds, 6),
            "last_seconds": None if self.last_seconds is None else round(self.last_seconds, 6),
        }


class RuntimeMetrics:
    def __init__(self) -> None:
        self.running_scheduled_executions = 0
        self.running_direct_executions = 0
        self.running_recovery_executions = 0
        self.recovery_attempts = 0
        self.last_sandbox: dict[str, Any] | None = None
        self.sandbox_by_execution: dict[int, dict[str, Any]] = {}
        self.durations: dict[str, _DurationStat] = {
            "model_request": _DurationStat(),
            "tool_execution": _DurationStat(),
            "memory_retrieval": _DurationStat(),
            "sandbox_execution": _DurationStat(),
        }

    @asynccontextmanager
    async def track_execution(self, kind: str) -> AsyncGenerator[None, None]:
        attr = f"running_{kind}_executions"
        setattr(self, attr, getattr(self, attr) + 1)
        try:
            yield
        finally:
            setattr(self, attr, max(0, getattr(self, attr) - 1))

    def record_duration(self, name: str, seconds: float) -> None:
        if name in self.durations:
            self.durations[name].record(seconds)

    def record_sandbox(self, data: dict[str, Any]) -> None:
        self.last_sandbox = data
        exec_id = data.get("execution_id")
        if isinstance(exec_id, int):
            self.sandbox_by_execution[exec_id] = data
            if len(self.sandbox_by_execution) > 100:
                oldest = next(iter(self.sandbox_by_execution))
                self.sandbox_by_execution.pop(oldest, None)

    async def snapshot(self, session: AsyncSession) -> dict[str, Any]:
        counts_result = await session.execute(
            select(Execution.status, func.count(Execution.id)).group_by(Execution.status)
        )
        by_status = {row[0]: int(row[1]) for row in counts_result.all()}
        limiter = resource_limiter.snapshot()
        return {
            "active_runtimes": runtime_manager.active_count(),
            "queued_executions": by_status.get(ExecutionStatus.QUEUED.value, 0),
            "running_scheduled_executions": self.running_scheduled_executions,
            "running_direct_executions": self.running_direct_executions,
            "running_recovery_executions": self.running_recovery_executions,
            "completed_executions": by_status.get(ExecutionStatus.COMPLETED.value, 0),
            "failed_executions": by_status.get(ExecutionStatus.FAILED.value, 0),
            "cancelled_executions": by_status.get(ExecutionStatus.CANCELLED.value, 0),
            "active_llm_calls": limiter["active_llm_calls"],
            "active_tool_calls": limiter["active_tool_calls"],
            "recovery_attempts": self.recovery_attempts,
            "last_sandbox": self.last_sandbox,
            "sandbox_by_execution": {
                str(k): v for k, v in self.sandbox_by_execution.items()
            },
            "durations": {k: v.to_dict() for k, v in self.durations.items()},
        }


runtime_metrics = RuntimeMetrics()
