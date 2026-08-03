"""
Unit tests for Scheduler use cases.

These tests verify application layer business logic using
in-memory fakes (test doubles) for all infrastructure ports.
No databases, HTTP clients, or real metrics backends are used.
"""

from __future__ import annotations

import uuid
from typing import Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest

from aegisos.scheduler.application.interfaces import (
    IEventPublisher,
    IMetricsRecorder,
    ISchedulerEngine,
    ITaskRepository,
)
from aegisos.scheduler.application.use_cases import (
    CancelTaskUseCase,
    GetSchedulerStatsUseCase,
    GetTaskUseCase,
    ListTasksUseCase,
    SubmitTaskUseCase,
)
from aegisos.scheduler.domain.exceptions import (
    TaskAlreadyExistsError,
    TaskNotFoundError,
)
from aegisos.scheduler.domain.models import (
    SchedulerAlgorithm,
    Task,
    TaskStatus,
)
from aegisos.scheduler.infrastructure.repository import InMemoryTaskRepository
from aegisos.scheduler.infrastructure.engine import SchedulerEngine


def make_task(name: str = "test-task", priority: int = 5) -> Task:
    return Task(agent_id=uuid.uuid4(), name=name, priority=priority)


def make_mocks() -> tuple[ITaskRepository, ISchedulerEngine, IEventPublisher, IMetricsRecorder]:
    repo = InMemoryTaskRepository()
    engine = SchedulerEngine(algorithm=SchedulerAlgorithm.FIFO)
    publisher = AsyncMock(spec=IEventPublisher)
    metrics = MagicMock(spec=IMetricsRecorder)
    return repo, engine, publisher, metrics


# ---------------------------------------------------------------------------
# SubmitTaskUseCase
# ---------------------------------------------------------------------------


class TestSubmitTaskUseCase:

    @pytest.mark.asyncio
    async def test_submit_new_task(self) -> None:
        """Submitting a new task should persist it and return it in PENDING state."""
        repo, engine, publisher, metrics = make_mocks()
        use_case = SubmitTaskUseCase(
            repository=repo, engine=engine, publisher=publisher, metrics=metrics
        )
        task = make_task("my-task")
        result = await use_case.execute(task)

        assert result.id == task.id
        assert result.status == TaskStatus.PENDING

        stored = await repo.get(task.id)
        assert stored is not None
        assert stored.name == "my-task"

    @pytest.mark.asyncio
    async def test_submit_duplicate_task_raises(self) -> None:
        """Submitting a task with an already-used ID should raise TaskAlreadyExistsError."""
        repo, engine, publisher, metrics = make_mocks()
        use_case = SubmitTaskUseCase(
            repository=repo, engine=engine, publisher=publisher, metrics=metrics
        )
        task = make_task()
        await use_case.execute(task)

        with pytest.raises(TaskAlreadyExistsError):
            await use_case.execute(task)

    @pytest.mark.asyncio
    async def test_submit_publishes_event(self) -> None:
        """Submitting a task should emit a TaskQueued domain event."""
        repo, engine, publisher, metrics = make_mocks()
        use_case = SubmitTaskUseCase(
            repository=repo, engine=engine, publisher=publisher, metrics=metrics
        )
        await use_case.execute(make_task())
        publisher.publish.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_submit_records_metrics(self) -> None:
        """Submitting a task should call the metrics recorder."""
        repo, engine, publisher, metrics = make_mocks()
        use_case = SubmitTaskUseCase(
            repository=repo, engine=engine, publisher=publisher, metrics=metrics
        )
        await use_case.execute(make_task())
        metrics.record_task_queued.assert_called_once()
        metrics.set_queue_size.assert_called_once()


# ---------------------------------------------------------------------------
# GetTaskUseCase
# ---------------------------------------------------------------------------


class TestGetTaskUseCase:

    @pytest.mark.asyncio
    async def test_get_existing_task(self) -> None:
        """Getting an existing task by ID should return it."""
        repo, _, _, _ = make_mocks()
        task = make_task()
        await repo.add(task)

        use_case = GetTaskUseCase(repository=repo)
        result = await use_case.execute(task.id)
        assert result.id == task.id

    @pytest.mark.asyncio
    async def test_get_nonexistent_task_raises(self) -> None:
        """Getting a task that doesn't exist should raise TaskNotFoundError."""
        repo = InMemoryTaskRepository()
        use_case = GetTaskUseCase(repository=repo)
        with pytest.raises(TaskNotFoundError):
            await use_case.execute(uuid.uuid4())


# ---------------------------------------------------------------------------
# ListTasksUseCase
# ---------------------------------------------------------------------------


class TestListTasksUseCase:

    @pytest.mark.asyncio
    async def test_list_all(self) -> None:
        """Listing without a filter should return all tasks."""
        repo = InMemoryTaskRepository()
        t1, t2 = make_task("a"), make_task("b")
        await repo.add(t1)
        await repo.add(t2)

        use_case = ListTasksUseCase(repository=repo)
        results = await use_case.execute()
        assert len(results) == 2

    @pytest.mark.asyncio
    async def test_list_by_status(self) -> None:
        """Listing with a status filter should return only matching tasks."""
        repo = InMemoryTaskRepository()
        t1 = make_task("pending")
        t2 = make_task("completed")
        t2.mark_completed()
        await repo.add(t1)
        await repo.add(t2)

        use_case = ListTasksUseCase(repository=repo)
        pending = await use_case.execute(status=TaskStatus.PENDING)
        assert len(pending) == 1
        assert pending[0].name == "pending"


# ---------------------------------------------------------------------------
# CancelTaskUseCase
# ---------------------------------------------------------------------------


class TestCancelTaskUseCase:

    @pytest.mark.asyncio
    async def test_cancel_existing_task(self) -> None:
        """Cancelling an existing task should set its status to CANCELLED."""
        repo, engine, publisher, metrics = make_mocks()
        task = make_task()
        await repo.add(task)
        await engine.enqueue(task)

        use_case = CancelTaskUseCase(
            repository=repo, engine=engine, publisher=publisher, metrics=metrics
        )
        result = await use_case.execute(task.id)
        assert result.status == TaskStatus.CANCELLED

    @pytest.mark.asyncio
    async def test_cancel_nonexistent_task_raises(self) -> None:
        """Cancelling a non-existent task should raise TaskNotFoundError."""
        repo, engine, publisher, metrics = make_mocks()
        use_case = CancelTaskUseCase(
            repository=repo, engine=engine, publisher=publisher, metrics=metrics
        )
        with pytest.raises(TaskNotFoundError):
            await use_case.execute(uuid.uuid4())


# ---------------------------------------------------------------------------
# GetSchedulerStatsUseCase
# ---------------------------------------------------------------------------


class TestGetSchedulerStatsUseCase:

    @pytest.mark.asyncio
    async def test_stats_structure(self) -> None:
        """Stats response should contain task_counts, queue_depth, and engine keys."""
        repo, engine, _, _ = make_mocks()
        use_case = GetSchedulerStatsUseCase(repository=repo, engine=engine)
        stats = await use_case.execute()

        assert "task_counts" in stats
        assert "queue_depth" in stats
        assert "engine" in stats
