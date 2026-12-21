"""
Scheduler domain models: Task entity, enums, and value objects.

This module is pure Python — no frameworks, no DB imports, no external
dependencies. Only stdlib and pydantic for validation.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    """Lifecycle states of a scheduled task."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class SchedulerAlgorithm(str, Enum):
    """Supported scheduling algorithms."""

    FIFO = "FIFO"
    PRIORITY = "PRIORITY"
    ROUND_ROBIN = "ROUND_ROBIN"


class TaskPriority(int, Enum):
    """Predefined priority levels for scheduled tasks (higher value = higher urgency)."""

    LOW = 1
    NORMAL = 5
    HIGH = 10
    CRITICAL = 20


class Task(BaseModel):
    """
    Represents a unit of work submitted to the AegisOS Scheduler.

    A Task encapsulates all metadata required to schedule, execute,
    track, and recover an agent's workload.
    """

    id: uuid.UUID = Field(default_factory=uuid.uuid4, description="Unique task identifier.")
    agent_id: int = Field(..., ge=1, description="ID of the agent that owns this task.")
    execution_id: Optional[int] = Field(
        default=None,
        ge=1,
        description="Optional database Execution ID linked to this scheduled task.",
    )
    name: str = Field(..., min_length=1, max_length=255, description="Human-readable task name.")
    priority: int = Field(
        default=TaskPriority.NORMAL,
        ge=1,
        le=100,
        description="Task urgency (1=lowest, 100=highest).",
    )
    algorithm: SchedulerAlgorithm = Field(
        default=SchedulerAlgorithm.FIFO,
        description="Scheduling algorithm used to select this task for execution.",
    )
    status: TaskStatus = Field(default=TaskStatus.PENDING, description="Current task lifecycle state.")
    payload: Dict[str, Any] = Field(default_factory=dict, description="Arbitrary task input data.")
    error: Optional[str] = Field(default=None, description="Error message if task has FAILED.")

    # Timestamps
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when the task was created.",
    )
    started_at: Optional[datetime] = Field(
        default=None, description="UTC timestamp when the task started execution."
    )
    completed_at: Optional[datetime] = Field(
        default=None, description="UTC timestamp when the task finished or failed."
    )

    model_config = {"use_enum_values": False}

    @property
    def duration_ms(self) -> Optional[float]:
        """Calculate task execution duration in milliseconds, if completed."""
        if self.started_at and self.completed_at:
            return (self.completed_at - self.started_at).total_seconds() * 1000
        return None

    def mark_running(self) -> None:
        """Transition task to RUNNING state."""
        self.status = TaskStatus.RUNNING
        self.started_at = datetime.now(timezone.utc)

    def mark_completed(self) -> None:
        """Transition task to COMPLETED state."""
        self.status = TaskStatus.COMPLETED
        self.completed_at = datetime.now(timezone.utc)

    def mark_failed(self, error: str) -> None:
        """Transition task to FAILED state with an error message."""
        self.status = TaskStatus.FAILED
        self.error = error
        self.completed_at = datetime.now(timezone.utc)

    def mark_cancelled(self) -> None:
        """Transition task to CANCELLED state."""
        self.status = TaskStatus.CANCELLED
        self.completed_at = datetime.now(timezone.utc)
