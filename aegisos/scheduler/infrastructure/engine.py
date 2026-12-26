"""
SchedulerEngine: the core infrastructure adapter implementing ISchedulerEngine.

The engine wraps a pluggable BaseSchedulingAlgorithm and exposes a unified
interface for enqueueing tasks, selecting the next task, cancellation, and
health reporting. The active algorithm is chosen at construction time.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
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

    def __init__(
        self,
        algorithm: SchedulerAlgorithm = SchedulerAlgorithm.FIFO,
        aging_interval: float | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        algo_class = _ALGORITHM_REGISTRY.get(algorithm)
        if algo_class is None:
            raise UnsupportedAlgorithmError(algorithm.value)

        self._algorithm_enum = algorithm
        if algorithm == SchedulerAlgorithm.PRIORITY:
            self._algo: BaseSchedulingAlgorithm = PriorityScheduler(
                aging_interval=aging_interval, clock=clock
            )
        else:
            self._algo = algo_class()
        self._running_tasks: set[asyncio.Task[object]] = set()
        self._wakeup: asyncio.Event | None = None
        self._wakeup_loop: asyncio.AbstractEventLoop | None = None
        logger.info("SchedulerEngine started with algorithm: %s", algorithm.value)

    def get_wakeup(self) -> asyncio.Event:
        loop = asyncio.get_running_loop()
        if self._wakeup is None or self._wakeup_loop is not loop:
            self._wakeup = asyncio.Event()
            self._wakeup_loop = loop
        return self._wakeup

    def _notify_wakeup(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._wakeup is not None and self._wakeup_loop is loop:
            self._wakeup.set()

    @property
    def running_count(self) -> int:
        return len(self._running_tasks)

    @property
    def algorithm_name(self) -> str:
        """Return the name of the currently active scheduling algorithm."""
        return self._algo.name

    async def enqueue(self, task: Task) -> None:
        """Add a task to the scheduling queue."""
        await self._algo.enqueue(task)
        self._notify_wakeup()
        logger.debug("Task enqueued: %s (algo=%s)", task.id, self._algo.name)

    async def next_eligible_task(
        self, predicate: Callable[[Task], bool] | None = None
    ) -> Optional[Task]:
        if isinstance(self._algo, (PriorityScheduler, FIFOScheduler)):
            return await self._algo.dequeue_matching(predicate)
        return await self._algo.dequeue()

    async def dispatch_next(
        self,
        get_agent_status: Callable[[int], Awaitable[str | None]],
        runner: Callable[[Task], Awaitable[object]],
        on_cancelled: Callable[[Task], Awaitable[None]] | None = None,
    ) -> Optional[asyncio.Task[object]]:
        statuses: dict[int, str | None] = {}

        if isinstance(self._algo, PriorityScheduler):
            pending = [t for q in self._algo._queues.values() for _, _, t in list(q)]
        elif isinstance(self._algo, FIFOScheduler):
            pending = await self._algo.snapshot()
        else:
            pending = []

        to_cancel: list[Task] = []
        for t in pending:
            if t.agent_id not in statuses:
                statuses[t.agent_id] = await get_agent_status(t.agent_id)
            if statuses[t.agent_id] in (None, "stopped"):
                to_cancel.append(t)
        for t in to_cancel:
            await self._algo.remove(t.id)
            t.mark_cancelled()
            if on_cancelled is not None:
                await on_cancelled(t)

        task = await self.next_eligible_task(
            lambda t: statuses.get(t.agent_id) == "running"
            if isinstance(self._algo, (PriorityScheduler, FIFOScheduler))
            else None
        )
        if task is None:
            return None

        task.mark_running()
        bg = asyncio.create_task(runner(task))  # type: ignore[arg-type]
        self._running_tasks.add(bg)
        bg.add_done_callback(self._running_tasks.discard)
        return bg

    async def shutdown(self) -> None:
        running = list(self._running_tasks)
        for bg in running:
            bg.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)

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
