"""
Unit tests for FIFO, Priority, and Round Robin scheduling algorithms.

These tests verify algorithm-level correctness in complete isolation
without hitting any database, API, or external service.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from aegisos.scheduler.domain.models import Task, SchedulerAlgorithm, TaskPriority
from aegisos.scheduler.infrastructure.algorithms.fifo import FIFOScheduler
from aegisos.scheduler.infrastructure.algorithms.priority import PriorityScheduler
from aegisos.scheduler.infrastructure.algorithms.round_robin import RoundRobinScheduler


def make_task(name: str = "task", priority: int = TaskPriority.NORMAL) -> Task:
    """Helper to build a Task domain object with minimal required fields."""
    return Task(
        agent_id=uuid.uuid4(),
        name=name,
        priority=priority,
        algorithm=SchedulerAlgorithm.FIFO,
    )


# ---------------------------------------------------------------------------
# FIFO Tests
# ---------------------------------------------------------------------------


class TestFIFOScheduler:

    @pytest.mark.asyncio
    async def test_fifo_ordering(self) -> None:
        """Tasks should be dequeued in strict insertion order."""
        sched = FIFOScheduler()
        t1, t2, t3 = make_task("first"), make_task("second"), make_task("third")

        await sched.enqueue(t1)
        await sched.enqueue(t2)
        await sched.enqueue(t3)

        assert (await sched.dequeue()) == t1
        assert (await sched.dequeue()) == t2
        assert (await sched.dequeue()) == t3

    @pytest.mark.asyncio
    async def test_fifo_empty_returns_none(self) -> None:
        """Dequeuing from an empty FIFO queue should return None."""
        sched = FIFOScheduler()
        assert await sched.dequeue() is None

    @pytest.mark.asyncio
    async def test_fifo_size(self) -> None:
        """Size should accurately reflect the number of enqueued tasks."""
        sched = FIFOScheduler()
        assert await sched.size() == 0
        await sched.enqueue(make_task())
        await sched.enqueue(make_task())
        assert await sched.size() == 2

    @pytest.mark.asyncio
    async def test_fifo_remove_existing(self) -> None:
        """Removing an existing task by ID should return True and shrink the queue."""
        sched = FIFOScheduler()
        t1, t2 = make_task("a"), make_task("b")
        await sched.enqueue(t1)
        await sched.enqueue(t2)

        removed = await sched.remove(t1.id)
        assert removed is True
        assert await sched.size() == 1
        assert (await sched.dequeue()) == t2

    @pytest.mark.asyncio
    async def test_fifo_remove_nonexistent(self) -> None:
        """Removing a non-existent task ID should return False."""
        sched = FIFOScheduler()
        removed = await sched.remove(uuid.uuid4())
        assert removed is False

    def test_fifo_name(self) -> None:
        assert FIFOScheduler().name == "FIFO"


# ---------------------------------------------------------------------------
# Priority Tests
# ---------------------------------------------------------------------------


class TestPriorityScheduler:

    @pytest.mark.asyncio
    async def test_priority_high_before_low(self) -> None:
        """A HIGH priority task should be dequeued before a LOW priority task."""
        sched = PriorityScheduler()
        low = make_task("low", priority=TaskPriority.LOW)
        high = make_task("high", priority=TaskPriority.HIGH)

        await sched.enqueue(low)
        await sched.enqueue(high)

        first = await sched.dequeue()
        assert first is not None
        assert first.name == "high"

    @pytest.mark.asyncio
    async def test_priority_tie_broken_by_fifo(self) -> None:
        """Tasks with equal priority should respect insertion order."""
        sched = PriorityScheduler()
        t1 = make_task("first", priority=5)
        t2 = make_task("second", priority=5)

        await sched.enqueue(t1)
        await sched.enqueue(t2)

        assert (await sched.dequeue()) == t1
        assert (await sched.dequeue()) == t2

    @pytest.mark.asyncio
    async def test_priority_empty_returns_none(self) -> None:
        sched = PriorityScheduler()
        assert await sched.dequeue() is None

    @pytest.mark.asyncio
    async def test_priority_remove(self) -> None:
        sched = PriorityScheduler()
        t = make_task()
        await sched.enqueue(t)
        assert await sched.remove(t.id) is True
        assert await sched.size() == 0

    def test_priority_name(self) -> None:
        assert PriorityScheduler().name == "PRIORITY"


# ---------------------------------------------------------------------------
# Round Robin Tests
# ---------------------------------------------------------------------------


class TestRoundRobinScheduler:

    @pytest.mark.asyncio
    async def test_round_robin_ordering(self) -> None:
        """Tasks should rotate in submission order."""
        sched = RoundRobinScheduler()
        t1, t2, t3 = make_task("a"), make_task("b"), make_task("c")

        await sched.enqueue(t1)
        await sched.enqueue(t2)
        await sched.enqueue(t3)

        assert (await sched.dequeue()) == t1
        assert (await sched.dequeue()) == t2
        assert (await sched.dequeue()) == t3

    @pytest.mark.asyncio
    async def test_round_robin_empty_returns_none(self) -> None:
        sched = RoundRobinScheduler()
        assert await sched.dequeue() is None

    @pytest.mark.asyncio
    async def test_round_robin_remove(self) -> None:
        sched = RoundRobinScheduler()
        t1, t2 = make_task("a"), make_task("b")
        await sched.enqueue(t1)
        await sched.enqueue(t2)

        assert await sched.remove(t1.id) is True
        assert await sched.size() == 1
        assert (await sched.dequeue()) == t2

    def test_round_robin_name(self) -> None:
        assert RoundRobinScheduler().name == "ROUND_ROBIN"
