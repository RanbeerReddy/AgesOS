"""Priority scheduling with aging across 4 fixed priority queues (0=CRITICAL..3=LOW)."""

from __future__ import annotations

import math
import time
import uuid
from collections import deque
from collections.abc import Callable
from typing import Optional

from aegisos.config import settings
from aegisos.scheduler.domain.models import Task
from aegisos.scheduler.infrastructure.algorithms.base import BaseSchedulingAlgorithm

_PRIORITIES = (0, 1, 2, 3)


class PriorityScheduler(BaseSchedulingAlgorithm):
    def __init__(
        self,
        aging_interval: float | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._queues: dict[int, deque[tuple[int, float, Task]]] = {
            p: deque() for p in _PRIORITIES
        }
        self._counter: int = 0
        self.aging_interval = (
            settings.aging_interval_seconds if aging_interval is None else aging_interval
        )
        self._clock = time.monotonic if clock is None else clock

    @property
    def name(self) -> str:
        return "PRIORITY"

    async def enqueue(self, task: Task) -> None:
        if task.priority not in self._queues:
            raise ValueError(f"Invalid priority {task.priority}; expected 0..3")
        self._queues[task.priority].append((self._counter, self._clock(), task))
        self._counter += 1

    def _effective_priority(self, base_priority: int, enqueued_at: float, now: float) -> int:
        if self.aging_interval <= 0:
            return base_priority
        waited = max(0.0, now - enqueued_at)
        return max(0, base_priority - math.floor(waited / self.aging_interval))

    async def dequeue(self) -> Optional[Task]:
        return await self.dequeue_matching(None)

    async def dequeue_matching(
        self, predicate: Callable[[Task], bool] | None = None
    ) -> Optional[Task]:
        now = self._clock()
        best_key: tuple[int, int] | None = None
        best_priority: int | None = None
        best_idx: int | None = None

        for priority in _PRIORITIES:
            queue = self._queues[priority]
            for idx, (seq, enqueued_at, task) in enumerate(queue):
                if predicate is not None and not predicate(task):
                    continue
                eff = self._effective_priority(priority, enqueued_at, now)
                key = (eff, seq)
                if best_key is None or key < best_key:
                    best_key = key
                    best_priority = priority
                    best_idx = idx
                break  # Older entries in this queue always have smaller seq and >= aging.

        if best_priority is None or best_idx is None:
            return None
        queue = self._queues[best_priority]
        if best_idx == 0:
            return queue.popleft()[2]
        entry = queue[best_idx]
        del queue[best_idx]
        return entry[2]

    async def remove(self, task_id: uuid.UUID) -> bool:
        removed = False
        for priority in _PRIORITIES:
            queue = self._queues[priority]
            new_q = deque(entry for entry in queue if entry[2].id != task_id)
            if len(new_q) < len(queue):
                removed = True
                self._queues[priority] = new_q
        return removed

    async def size(self) -> int:
        return sum(len(q) for q in self._queues.values())
