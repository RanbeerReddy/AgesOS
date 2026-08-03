"""
Scheduler base algorithm interface.

All concrete scheduling algorithm implementations must inherit from
BaseSchedulingAlgorithm and implement `enqueue`, `dequeue`, `remove`,
and `size`. This ensures the SchedulerEngine can swap algorithms
transparently at runtime.
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from typing import Optional

from aegisos.scheduler.domain.models import Task


class BaseSchedulingAlgorithm(ABC):
    """
    Abstract base class for all scheduling algorithm strategies.

    Implementations are responsible only for ordering and selection
    logic. All persistence and event publishing happens above this layer.
    """

    @abstractmethod
    async def enqueue(self, task: Task) -> None:
        """Add a task to the algorithm's internal data structure."""
        ...

    @abstractmethod
    async def dequeue(self) -> Optional[Task]:
        """
        Select and remove the next task according to algorithm logic.
        Returns None if the queue is empty.
        """
        ...

    @abstractmethod
    async def remove(self, task_id: uuid.UUID) -> bool:
        """
        Remove a specific task from the queue by ID.
        Returns True if found and removed, False if not present.
        """
        ...

    @abstractmethod
    async def size(self) -> int:
        """Return the number of tasks currently in the queue."""
        ...

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable name of this algorithm."""
        ...
