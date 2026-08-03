"""
FIFO (First-In, First-Out) Scheduling Algorithm.

Tasks are executed in strict arrival order. The first task submitted
is the first task selected for execution. This is the simplest and
most predictable scheduling strategy.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Optional

from aegisos.scheduler.domain.models import Task
from aegisos.scheduler.infrastructure.algorithms.base import BaseSchedulingAlgorithm


class FIFOScheduler(BaseSchedulingAlgorithm):
    """
    First-In-First-Out scheduling algorithm backed by an asyncio.Queue.

    All tasks are processed strictly in submission order regardless
    of their priority field.
    """

    def __init__(self, maxsize: int = 0) -> None:
        """
        Args:
            maxsize: Maximum queue capacity (0 = unlimited).
        """
        self._queue: asyncio.Queue[Task] = asyncio.Queue(maxsize=maxsize)
        self._task_ids: set[uuid.UUID] = set()

    @property
    def name(self) -> str:
        return "FIFO"

    async def enqueue(self, task: Task) -> None:
        """Add a task to the back of the FIFO queue."""
        await self._queue.put(task)
        self._task_ids.add(task.id)

    async def dequeue(self) -> Optional[Task]:
        """Remove and return the task at the front of the queue, or None."""
        if self._queue.empty():
            return None
        task = self._queue.get_nowait()
        self._task_ids.discard(task.id)
        return task

    async def remove(self, task_id: uuid.UUID) -> bool:
        """
        Remove a specific task by ID.

        Note: This rebuilds the queue without the cancelled task.
        """
        if task_id not in self._task_ids:
            return False

        remaining: list[Task] = []
        found = False

        # Drain the queue
        while not self._queue.empty():
            try:
                t = self._queue.get_nowait()
                if t.id == task_id:
                    found = True
                else:
                    remaining.append(t)
            except asyncio.QueueEmpty:
                break

        # Refill without the removed task
        for t in remaining:
            await self._queue.put(t)

        if found:
            self._task_ids.discard(task_id)

        return found

    async def size(self) -> int:
        """Return the current number of pending tasks."""
        return self._queue.qsize()
