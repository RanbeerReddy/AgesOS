"""FIFO (First-In, First-Out) Scheduling Algorithm backed by collections.deque."""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Callable
from typing import Optional

from aegisos.scheduler.domain.models import Task
from aegisos.scheduler.infrastructure.algorithms.base import BaseSchedulingAlgorithm


class FIFOScheduler(BaseSchedulingAlgorithm):
    def __init__(self, maxsize: int = 0) -> None:
        self._maxsize = maxsize
        self._queue: deque[Task] = deque()
        self._task_ids: set[uuid.UUID] = set()

    @property
    def name(self) -> str:
        return "FIFO"

    async def enqueue(self, task: Task) -> None:
        if self._maxsize > 0 and len(self._queue) >= self._maxsize:
            raise RuntimeError("FIFO queue is full")
        self._queue.append(task)
        self._task_ids.add(task.id)

    async def dequeue(self) -> Optional[Task]:
        return await self.dequeue_matching(None)

    async def dequeue_matching(
        self, predicate: Callable[[Task], bool] | None = None
    ) -> Optional[Task]:
        for idx, task in enumerate(self._queue):
            if predicate is None or predicate(task):
                if idx == 0:
                    self._queue.popleft()
                else:
                    del self._queue[idx]
                self._task_ids.discard(task.id)
                return task
        return None

    async def snapshot(self) -> list[Task]:
        return list(self._queue)

    async def remove(self, task_id: uuid.UUID) -> bool:
        if task_id not in self._task_ids:
            return False
        for idx, task in enumerate(self._queue):
            if task.id == task_id:
                if idx == 0:
                    self._queue.popleft()
                else:
                    del self._queue[idx]
                self._task_ids.discard(task_id)
                return True
        return False

    async def size(self) -> int:
        return len(self._queue)
