"""
Scheduler domain events.

Domain events are lightweight, immutable value objects that signal
significant state changes within the Scheduler bounded context.
They are published to the Event Bus and consumed by interested subscribers
(e.g. Observability, Recovery Engine).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass(frozen=True)
class DomainEvent:
    """Base class for all domain events."""

    event_id: uuid.UUID = field(default_factory=uuid.uuid4)
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class TaskQueued(DomainEvent):
    """Emitted when a new task is accepted into the scheduler queue."""

    task_id: uuid.UUID = field(default_factory=uuid.uuid4)
    agent_id: uuid.UUID = field(default_factory=uuid.uuid4)
    algorithm: str = ""
    priority: int = 0


@dataclass(frozen=True)
class TaskStarted(DomainEvent):
    """Emitted when the scheduler picks a task and begins execution."""

    task_id: uuid.UUID = field(default_factory=uuid.uuid4)
    agent_id: uuid.UUID = field(default_factory=uuid.uuid4)


@dataclass(frozen=True)
class TaskCompleted(DomainEvent):
    """Emitted when a task finishes successfully."""

    task_id: uuid.UUID = field(default_factory=uuid.uuid4)
    agent_id: uuid.UUID = field(default_factory=uuid.uuid4)
    duration_ms: float = 0.0


@dataclass(frozen=True)
class TaskFailed(DomainEvent):
    """Emitted when a task terminates with an error."""

    task_id: uuid.UUID = field(default_factory=uuid.uuid4)
    agent_id: uuid.UUID = field(default_factory=uuid.uuid4)
    error: str = ""


@dataclass(frozen=True)
class TaskCancelled(DomainEvent):
    """Emitted when a task is explicitly cancelled."""

    task_id: uuid.UUID = field(default_factory=uuid.uuid4)
    agent_id: uuid.UUID = field(default_factory=uuid.uuid4)
