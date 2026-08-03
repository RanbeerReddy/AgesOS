"""
Priority Scheduling Algorithm.

Tasks with higher priority values are executed before tasks with
lower priority values. Tasks with equal priority are ordered by
arrival time (FIFO tie-breaking).

Priority values follow the TaskPriority enum scale:
    LOW=1, NORMAL=5, HIGH=10, CRITICAL=20
"""

from __future__ import annotations

import uuid
from typing import Optional

from aegisos.scheduler.domain.models import Task
from aegisos.scheduler.infrastructure.algorithms.base import BaseSchedulingAlgorithm


class PriorityScheduler(BaseSchedulingAlgorithm):
    """
    Priority-based scheduling algorithm backed by a sorted list.

    Higher priority tasks are always selected first. Within the same
    priority tier, tasks are served in FIFO (arrival) order.
    """

    def __init__(self) -> None:
        # List of (negative_priority, sequence_number, Task)
        # We negate priority so that the highest priority sorts to index 0.
        self._heap: list[tuple[int, int, Task]] = []
        self._counter: int = 0

    @property
    def name(self) -> str:
        return "PRIORITY"

    async def enqueue(self, task: Task) -> None:
        """
        Insert a task into the priority-ordered list.
        Negate priority for max-priority semantics on a min-heap simulation.
        """
        entry = (-task.priority, self._counter, task)
        self._counter += 1

        # Simple insertion sort to keep sorted; swap to heapq for large queues
        self._heap.append(entry)
        self._heap.sort(key=lambda e: (e[0], e[1]))

    async def dequeue(self) -> Optional[Task]:
        """Remove and return the highest-priority task."""
        if not self._heap:
            return None
        _, _, task = self._heap.pop(0)
        return task

    async def remove(self, task_id: uuid.UUID) -> bool:
        """Remove a specific task from the priority queue by ID."""
        original_length = len(self._heap)
        self._heap = [entry for entry in self._heap if entry[2].id != task_id]
        return len(self._heap) < original_length

    async def size(self) -> int:
        """Return the number of tasks in the priority queue."""
        return len(self._heap)
