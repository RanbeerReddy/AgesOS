"""
SchedulerEngine: the core infrastructure adapter implementing ISchedulerEngine.

The engine wraps a pluggable BaseSchedulingAlgorithm and exposes a unified
interface for enqueueing tasks, selecting the next task, cancellation, and
health reporting. The active algorithm is chosen at construction time.
"""

from __future__ import annotations

import logging
import uuid
from typing import Dict, Optional

from aegisos.scheduler.application.interfaces import ISchedulerEngine
from aegisos.scheduler.domain.models import SchedulerAlgorithm, Task
from aegisos.scheduler.domain.exceptions import UnsupportedAlgorithmError
from aegisos.scheduler.infrastructure.algorithms.base import BaseSchedulingAlgorithm
from aegisos.scheduler.infrastructure.algorithms.fifo import FIFOScheduler
from aegisos.scheduler.infrastructure.algorithms.priority import PriorityScheduler
from aegisos.scheduler.infrastructure.algorithms.round_robin import RoundRobinScheduler

logger = logging.getLogger(__name__)

# Registry mapping algorithm enum values to their concrete implementations.
_ALGORITHM_REGISTRY: Dict[SchedulerAlgorithm, type[BaseSchedulingAlgorithm]] = {
    SchedulerAlgorithm.FIFO: FIFOScheduler,
    SchedulerAlgorithm.PRIORITY: PriorityScheduler,
    SchedulerAlgorithm.ROUND_ROBIN: RoundRobinScheduler,
}


class SchedulerEngine(ISchedulerEngine):
    """
    Concrete implementation of ISchedulerEngine.

    Wraps a selected BaseSchedulingAlgorithm to provide FIFO, Priority,
    or Round Robin task selection. The active algorithm can be inspected
    via the `algorithm_name` property.
    """

    def __init__(self, algorithm: SchedulerAlgorithm = SchedulerAlgorithm.FIFO) -> None:
        """
        Args:
            algorithm: The scheduling algorithm to activate. Defaults to FIFO.

        Raises:
            UnsupportedAlgorithmError: If the requested algorithm has no registered
                implementation.
        """
        algo_class = _ALGORITHM_REGISTRY.get(algorithm)
        if algo_class is None:
            raise UnsupportedAlgorithmError(algorithm.value)

        self._algorithm_enum = algorithm
        self._algo: BaseSchedulingAlgorithm = algo_class()
        logger.info("SchedulerEngine started with algorithm: %s", algorithm.value)

    @property
    def algorithm_name(self) -> str:
        """Return the name of the currently active scheduling algorithm."""
        return self._algo.name

    async def enqueue(self, task: Task) -> None:
        """Add a task to the scheduling queue."""
        await self._algo.enqueue(task)
        logger.debug("Task enqueued: %s (algo=%s)", task.id, self._algo.name)

    async def next_task(self) -> Optional[Task]:
        """
        Select and return the next task to execute.
        Returns None if the queue is empty.
        """
        task = await self._algo.dequeue()
        if task:
            logger.debug("Task dequeued for execution: %s", task.id)
        return task

    async def cancel(self, task_id: uuid.UUID) -> bool:
        """Remove a pending task by ID. Returns True if it was found."""
        removed = await self._algo.remove(task_id)
        if removed:
            logger.info("Task removed from queue: %s", task_id)
        return removed

    async def pending_count(self) -> int:
        """Return the number of tasks waiting in the queue."""
        return await self._algo.size()

    async def health(self) -> Dict[str, object]:
        """Return a health snapshot of the engine."""
        pending = await self._algo.size()
        return {
            "status": "healthy",
            "algorithm": self._algo.name,
            "pending_tasks": pending,
        }
