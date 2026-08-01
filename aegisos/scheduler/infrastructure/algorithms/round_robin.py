"""
Round Robin Scheduling Algorithm.

Tasks are served in a circular order. Each call to `dequeue` returns
the next task in rotation. This ensures all tasks receive equal execution
time and prevents starvation.
"""

from __future__ import annotations

import uuid
from collections import deque
from typing import Optional

from aegisos.scheduler.domain.models import Task
from aegisos.scheduler.infrastructure.algorithms.base import BaseSchedulingAlgorithm


class RoundRobinScheduler(BaseSchedulingAlgorithm):
    """
    Round Robin scheduling algorithm backed by a deque.

    Tasks are processed in a cyclic order. Each dequeue rotates
    to the next task, providing fair CPU-time distribution across
    all pending agent tasks.
    """

    def __init__(self) -> None:
        self._queue: deque[Task] = deque()

    @property
    def name(self) -> str:
        return "ROUND_ROBIN"

    async def enqueue(self, task: Task) -> None:
        """Add a task to the end of the round-robin rotation."""
        self._queue.append(task)

    async def dequeue(self) -> Optional[Task]:
        """
        Remove and return the task at the front of the rotation.
        In a pure Round Robin model, each call picks the leftmost task.
        """
        if not self._queue:
            return None
        return self._queue.popleft()

    async def remove(self, task_id: uuid.UUID) -> bool:
        """Remove a specific task from the rotation by ID."""
        original_length = len(self._queue)
        self._queue = deque(t for t in self._queue if t.id != task_id)
        return len(self._queue) < original_length

    async def size(self) -> int:
        """Return the current number of tasks in the rotation."""
        return len(self._queue)
