"""
Scheduler API request and response schemas (Pydantic v2).

All HTTP serialization / deserialization happens here. The domain
models are never exposed directly to the Presentation layer; instead,
schemas translate between API wire format and domain objects.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from aegisos.scheduler.domain.models import SchedulerAlgorithm, TaskPriority, TaskStatus


class SubmitTaskRequest(BaseModel):
    """Request body for submitting a new task to the scheduler."""

    agent_id: int = Field(..., ge=1, description="ID of the agent submitting the task.")
    execution_id: Optional[int] = Field(
        default=None,
        ge=1,
        description="Optional database Execution ID linked to this scheduled task.",
    )
    name: str = Field(..., min_length=1, max_length=255, description="Human-readable task name.")
    priority: int = Field(
        default=TaskPriority.NORMAL,
        ge=0,
        le=3,
        description="Task priority (0=CRITICAL, 1=HIGH, 2=NORMAL, 3=LOW).",
    )
    algorithm: SchedulerAlgorithm = Field(
        default=SchedulerAlgorithm.FIFO,
        description="Scheduling algorithm to use for this task.",
    )
    payload: Dict[str, Any] = Field(default_factory=dict, description="Arbitrary task input data.")


class TaskResponse(BaseModel):
    """Response body representing a single task."""

    id: uuid.UUID
    agent_id: int
    execution_id: Optional[int]
    name: str
    priority: int
    algorithm: SchedulerAlgorithm
    status: TaskStatus
    payload: Dict[str, Any]
    error: Optional[str]
    created_at: datetime
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    duration_ms: Optional[float]

    model_config = {"from_attributes": True}


class TaskListResponse(BaseModel):
    """Response body for a paginated list of tasks."""

    tasks: List[TaskResponse]
    total: int


class SchedulerStatsResponse(BaseModel):
    """Response body for scheduler aggregate statistics and health."""

    task_counts: Dict[str, int]
    queue_depth: int
    engine: Dict[str, Any]


class SchedulerHealthResponse(BaseModel):
    """Response body for the scheduler health check endpoint."""

    status: str
    algorithm: str
    pending_tasks: int
