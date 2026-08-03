"""
Scheduler application use cases.

Each class represents a single, well-scoped operation. Use cases
orchestrate domain objects and infrastructure ports without
knowing about HTTP, databases, or any specific framework.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Dict, List, Optional

from aegisos.scheduler.application.interfaces import (
    IEventPublisher,
    IMetricsRecorder,
    ISchedulerEngine,
    ITaskRepository,
)
from aegisos.scheduler.domain.events import (
    TaskCancelled,
    TaskQueued,
)
from aegisos.scheduler.domain.exceptions import (
    TaskAlreadyExistsError,
    TaskNotFoundError,
)
from aegisos.scheduler.domain.models import Task, TaskStatus

logger = logging.getLogger(__name__)


@dataclass
class SubmitTaskUseCase:
    """
    Submit a new task to the scheduler queue.

    Validates that the task does not already exist, persists it to the
    repository, enqueues it in the scheduling engine, emits a domain
    event, and records telemetry.
    """

    repository: ITaskRepository
    engine: ISchedulerEngine
    publisher: IEventPublisher
    metrics: IMetricsRecorder

    async def execute(self, task: Task) -> Task:
        """
        Args:
            task: Fully constructed Task domain object to be scheduled.

        Returns:
            The persisted Task with its generated ID.

        Raises:
            TaskAlreadyExistsError: If a task with the same ID already exists.
        """
        existing = await self.repository.get(task.id)
        if existing is not None:
            raise TaskAlreadyExistsError(str(task.id))

        await self.repository.add(task)
        await self.engine.enqueue(task)

        logger.info(
            "Task submitted",
            extra={
                "task_id": str(task.id),
                "agent_id": str(task.agent_id),
                "algorithm": task.algorithm.value,
                "priority": task.priority,
            },
        )

        await self.publisher.publish(
            TaskQueued(
                task_id=task.id,
                agent_id=task.agent_id,
                algorithm=task.algorithm.value,
                priority=task.priority,
            )
        )

        self.metrics.record_task_queued(task.algorithm.value)
        queue_size = await self.engine.pending_count()
        self.metrics.set_queue_size(queue_size)

        return task


@dataclass
class GetTaskUseCase:
    """Retrieve a single task by its ID."""

    repository: ITaskRepository

    async def execute(self, task_id: uuid.UUID) -> Task:
        """
        Args:
            task_id: UUID of the task to retrieve.

        Returns:
            The Task domain object.

        Raises:
            TaskNotFoundError: If no task with the given ID exists.
        """
        task = await self.repository.get(task_id)
        if task is None:
            raise TaskNotFoundError(str(task_id))
        return task


@dataclass
class ListTasksUseCase:
    """Return all tasks, optionally filtered by status."""

    repository: ITaskRepository

    async def execute(self, status: Optional[TaskStatus] = None) -> List[Task]:
        """
        Args:
            status: Optional filter. If provided, returns only matching tasks.

        Returns:
            List of Task domain objects.
        """
        if status is not None:
            return await self.repository.list_by_status(status)
        return await self.repository.list_all()


@dataclass
class CancelTaskUseCase:
    """Cancel a pending task and emit a domain event."""

    repository: ITaskRepository
    engine: ISchedulerEngine
    publisher: IEventPublisher
    metrics: IMetricsRecorder

    async def execute(self, task_id: uuid.UUID) -> Task:
        """
        Args:
            task_id: UUID of the task to cancel.

        Returns:
            The updated Task in CANCELLED state.

        Raises:
            TaskNotFoundError: If no task with the given ID exists.
        """
        task = await self.repository.get(task_id)
        if task is None:
            raise TaskNotFoundError(str(task_id))

        task.mark_cancelled()
        await self.repository.update(task)
        await self.engine.cancel(task_id)

        logger.info("Task cancelled", extra={"task_id": str(task_id)})

        await self.publisher.publish(
            TaskCancelled(task_id=task.id, agent_id=task.agent_id)
        )

        queue_size = await self.engine.pending_count()
        self.metrics.set_queue_size(queue_size)

        return task


@dataclass
class GetSchedulerStatsUseCase:
    """Return aggregate statistics and health for the scheduler."""

    repository: ITaskRepository
    engine: ISchedulerEngine

    async def execute(self) -> Dict[str, object]:
        """
        Returns:
            A dictionary containing task counts by status, queue depth,
            and engine health information.
        """
        counts = await self.repository.count_by_status()
        engine_health = await self.engine.health()
        pending = await self.engine.pending_count()

        return {
            "task_counts": counts,
            "queue_depth": pending,
            "engine": engine_health,
        }
