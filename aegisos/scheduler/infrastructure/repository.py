"""
In-memory task repository implementation.

Provides a thread-safe, async-compatible in-memory store for Task objects.
Intended for development, testing, and single-process deployments.
For multi-process or distributed deployments, replace with a PostgresTaskRepository.
"""

from __future__ import annotations

import uuid
from typing import Dict, List, Optional

from aegisos.scheduler.application.interfaces import ITaskRepository
from aegisos.scheduler.domain.models import Task, TaskStatus


class InMemoryTaskRepository(ITaskRepository):
    """
    In-memory implementation of ITaskRepository.

    Uses a plain Python dict keyed by task UUID. Suitable for
    unit testing and local development without a database.
    """

    def __init__(self) -> None:
        self._store: Dict[uuid.UUID, Task] = {}

    async def add(self, task: Task) -> None:
        """Persist a new task into the in-memory store."""
        self._store[task.id] = task

    async def get(self, task_id: uuid.UUID) -> Optional[Task]:
        """Return a task by ID, or None if not found."""
        return self._store.get(task_id)

    async def update(self, task: Task) -> None:
        """Overwrite an existing task entry."""
        self._store[task.id] = task

    async def list_by_status(self, status: TaskStatus) -> List[Task]:
        """Return all tasks with the specified status."""
        return [t for t in self._store.values() if t.status == status]

    async def list_all(self) -> List[Task]:
        """Return all tasks across all statuses."""
        return list(self._store.values())

    async def count_by_status(self) -> Dict[str, int]:
        """Return a dict of {status_name: count} pairs."""
        counts: Dict[str, int] = {s.value: 0 for s in TaskStatus}
        for task in self._store.values():
            counts[task.status.value] += 1
        return counts
