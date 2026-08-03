"""
Scheduler application layer interfaces (Ports).

These abstract base classes define the contracts that the Application
layer depends on. Concrete implementations live in the Infrastructure
layer. This inversion of control decouples business logic from
specific database or messaging technologies.
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from typing import Dict, List, Optional

from aegisos.scheduler.domain.models import Task, TaskStatus


class ITaskRepository(ABC):
    """
    Port defining the contract for task persistence.

    Any storage backend (in-memory, PostgreSQL, Redis) must implement
    this interface to be usable by the scheduler use cases.
    """

    @abstractmethod
    async def add(self, task: Task) -> None:
        """Persist a new task."""
        ...

    @abstractmethod
    async def get(self, task_id: uuid.UUID) -> Optional[Task]:
        """Retrieve a task by its ID, or None if not found."""
        ...

    @abstractmethod
    async def update(self, task: Task) -> None:
        """Persist changes to an existing task."""
        ...

    @abstractmethod
    async def list_by_status(self, status: TaskStatus) -> List[Task]:
        """Return all tasks matching a given status."""
        ...

    @abstractmethod
    async def list_all(self) -> List[Task]:
        """Return all tasks across all statuses."""
        ...

    @abstractmethod
    async def count_by_status(self) -> Dict[str, int]:
        """Return a count of tasks grouped by their status."""
        ...


class ISchedulerEngine(ABC):
    """
    Port defining the contract for a pluggable scheduling engine.

    The engine is responsible for selecting the next task to run
    based on its internal algorithm strategy.
    """

    @abstractmethod
    async def enqueue(self, task: Task) -> None:
        """Add a task to the scheduling queue."""
        ...

    @abstractmethod
    async def next_task(self) -> Optional[Task]:
        """
        Select and dequeue the next task to execute according to
        the active scheduling algorithm.
        """
        ...

    @abstractmethod
    async def cancel(self, task_id: uuid.UUID) -> bool:
        """
        Remove a pending task from the queue.
        Returns True if found and removed, False otherwise.
        """
        ...

    @abstractmethod
    async def pending_count(self) -> int:
        """Return the number of tasks currently waiting in the queue."""
        ...

    @abstractmethod
    async def health(self) -> Dict[str, object]:
        """Return a health/status snapshot of the engine."""
        ...


class IEventPublisher(ABC):
    """
    Port defining the contract for publishing domain events.

    Implementations may publish to Redis Pub/Sub, an in-process
    event bus, or any other messaging backend.
    """

    @abstractmethod
    async def publish(self, event: object) -> None:
        """Publish a domain event to all registered subscribers."""
        ...


class IMetricsRecorder(ABC):
    """
    Port defining the contract for recording scheduler telemetry.

    Implementations may push metrics to Prometheus, StatsD, or any
    other metrics backend.
    """

    @abstractmethod
    def record_task_queued(self, algorithm: str) -> None:
        """Increment the counter for tasks added to the queue."""
        ...

    @abstractmethod
    def record_task_completed(self, algorithm: str, duration_ms: float) -> None:
        """Record a successful task completion and its duration."""
        ...

    @abstractmethod
    def record_task_failed(self, algorithm: str) -> None:
        """Increment the counter for failed tasks."""
        ...

    @abstractmethod
    def set_queue_size(self, size: int) -> None:
        """Update the gauge tracking the current queue depth."""
        ...
