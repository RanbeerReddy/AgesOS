"""
Scheduler REST API router.

Exposes all Scheduler operations as HTTP endpoints under /api/v1/scheduler/.
This is the outermost layer of the Clean Architecture — it only:
  1. Parses and validates HTTP requests.
  2. Invokes the appropriate Use Case via Dependency Injection.
  3. Maps domain exceptions to HTTP responses.
  4. Returns serialized response schemas.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from aegisos.scheduler.application.interfaces import (
    IEventPublisher,
    IMetricsRecorder,
    ISchedulerEngine,
    ITaskRepository,
)
from aegisos.scheduler.application.use_cases import (
    CancelTaskUseCase,
    GetSchedulerStatsUseCase,
    GetTaskUseCase,
    ListTasksUseCase,
    SubmitTaskUseCase,
)
from aegisos.scheduler.domain.exceptions import (
    SchedulerError,
    TaskAlreadyExistsError,
    TaskNotFoundError,
)
from aegisos.scheduler.domain.models import Task, TaskStatus
from aegisos.scheduler.infrastructure.engine import SchedulerEngine
from aegisos.scheduler.infrastructure.metrics import create_metrics
from aegisos.scheduler.infrastructure.publisher import NoOpEventPublisher
from aegisos.scheduler.infrastructure.repository import InMemoryTaskRepository
from aegisos.scheduler.presentation.schemas import (
    SchedulerHealthResponse,
    SchedulerStatsResponse,
    SubmitTaskRequest,
    TaskListResponse,
    TaskResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/scheduler", tags=["Scheduler"])

# ---------------------------------------------------------------------------
# Dependency Providers
# ---------------------------------------------------------------------------
# In a full DI container these would be singletons bound at startup.
# For now they are module-level singletons wired via FastAPI Depends.

_repository: ITaskRepository = InMemoryTaskRepository()
_engine: ISchedulerEngine = SchedulerEngine()
_publisher: IEventPublisher = NoOpEventPublisher()
_metrics: IMetricsRecorder = create_metrics()


def get_repository() -> ITaskRepository:
    return _repository


def get_engine() -> ISchedulerEngine:
    return _engine


def get_publisher() -> IEventPublisher:
    return _publisher


def get_metrics() -> IMetricsRecorder:
    return _metrics


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a new task to the scheduler",
)
async def submit_task(
    body: SubmitTaskRequest,
    repository: Annotated[ITaskRepository, Depends(get_repository)],
    engine: Annotated[ISchedulerEngine, Depends(get_engine)],
    publisher: Annotated[IEventPublisher, Depends(get_publisher)],
    metrics: Annotated[IMetricsRecorder, Depends(get_metrics)],
) -> TaskResponse:
    """
    Submit a new agent task to the scheduling queue.

    The task will be queued using the algorithm specified in the request body
    (FIFO, PRIORITY, or ROUND_ROBIN). Returns the created task with its
    generated UUID and initial PENDING status.
    """
    task = Task(
        agent_id=body.agent_id,
        name=body.name,
        priority=body.priority,
        algorithm=body.algorithm,
        payload=body.payload,
    )

    use_case = SubmitTaskUseCase(
        repository=repository,
        engine=engine,
        publisher=publisher,
        metrics=metrics,
    )

    try:
        result = await use_case.execute(task)
    except TaskAlreadyExistsError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except SchedulerError as e:
        logger.exception("SchedulerError on task submit")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))

    return TaskResponse(
        id=result.id,
        agent_id=result.agent_id,
        name=result.name,
        priority=result.priority,
        algorithm=result.algorithm,
        status=result.status,
        payload=result.payload,
        error=result.error,
        created_at=result.created_at,
        started_at=result.started_at,
        completed_at=result.completed_at,
        duration_ms=result.duration_ms,
    )


@router.get(
    "/tasks/{task_id}",
    response_model=TaskResponse,
    summary="Retrieve a task by ID",
)
async def get_task(
    task_id: uuid.UUID,
    repository: Annotated[ITaskRepository, Depends(get_repository)],
) -> TaskResponse:
    """Retrieve the current state of a scheduled task by its UUID."""
    use_case = GetTaskUseCase(repository=repository)
    try:
        task = await use_case.execute(task_id)
    except TaskNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

    return TaskResponse(
        id=task.id,
        agent_id=task.agent_id,
        name=task.name,
        priority=task.priority,
        algorithm=task.algorithm,
        status=task.status,
        payload=task.payload,
        error=task.error,
        created_at=task.created_at,
        started_at=task.started_at,
        completed_at=task.completed_at,
        duration_ms=task.duration_ms,
    )


@router.get(
    "/tasks",
    response_model=TaskListResponse,
    summary="List all tasks, optionally filtered by status",
)
async def list_tasks(
    repository: Annotated[ITaskRepository, Depends(get_repository)],
    status_filter: Annotated[Optional[TaskStatus], Query(alias="status")] = None,
) -> TaskListResponse:
    """
    Return a list of all tasks in the scheduler.

    Optionally filter by task status (PENDING, RUNNING, COMPLETED, FAILED, CANCELLED).
    """
    use_case = ListTasksUseCase(repository=repository)
    tasks = await use_case.execute(status=status_filter)

    task_responses = [
        TaskResponse(
            id=t.id,
            agent_id=t.agent_id,
            name=t.name,
            priority=t.priority,
            algorithm=t.algorithm,
            status=t.status,
            payload=t.payload,
            error=t.error,
            created_at=t.created_at,
            started_at=t.started_at,
            completed_at=t.completed_at,
            duration_ms=t.duration_ms,
        )
        for t in tasks
    ]
    return TaskListResponse(tasks=task_responses, total=len(task_responses))


@router.delete(
    "/tasks/{task_id}",
    response_model=TaskResponse,
    summary="Cancel a pending task",
)
async def cancel_task(
    task_id: uuid.UUID,
    repository: Annotated[ITaskRepository, Depends(get_repository)],
    engine: Annotated[ISchedulerEngine, Depends(get_engine)],
    publisher: Annotated[IEventPublisher, Depends(get_publisher)],
    metrics: Annotated[IMetricsRecorder, Depends(get_metrics)],
) -> TaskResponse:
    """Cancel a PENDING task and remove it from the scheduling queue."""
    use_case = CancelTaskUseCase(
        repository=repository,
        engine=engine,
        publisher=publisher,
        metrics=metrics,
    )
    try:
        task = await use_case.execute(task_id)
    except TaskNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

    return TaskResponse(
        id=task.id,
        agent_id=task.agent_id,
        name=task.name,
        priority=task.priority,
        algorithm=task.algorithm,
        status=task.status,
        payload=task.payload,
        error=task.error,
        created_at=task.created_at,
        started_at=task.started_at,
        completed_at=task.completed_at,
        duration_ms=task.duration_ms,
    )


@router.get(
    "/stats",
    response_model=SchedulerStatsResponse,
    summary="Get aggregate scheduler statistics",
)
async def get_stats(
    repository: Annotated[ITaskRepository, Depends(get_repository)],
    engine: Annotated[ISchedulerEngine, Depends(get_engine)],
) -> SchedulerStatsResponse:
    """Return aggregate task counts by status, queue depth, and engine health."""
    use_case = GetSchedulerStatsUseCase(repository=repository, engine=engine)
    result = await use_case.execute()
    return SchedulerStatsResponse(
        task_counts=result["task_counts"],  # type: ignore[arg-type]
        queue_depth=result["queue_depth"],  # type: ignore[arg-type]
        engine=result["engine"],  # type: ignore[arg-type]
    )


@router.get(
    "/health",
    response_model=SchedulerHealthResponse,
    summary="Scheduler subsystem health check",
)
async def scheduler_health(
    engine: Annotated[ISchedulerEngine, Depends(get_engine)],
) -> SchedulerHealthResponse:
    """
    Readiness check for the Scheduler subsystem.

    Returns the active algorithm, current queue depth, and health status.
    Suitable for use as a readiness probe in container orchestration.
    """
    health_data = await engine.health()
    return SchedulerHealthResponse(
        status=str(health_data["status"]),
        algorithm=str(health_data["algorithm"]),
        pending_tasks=int(health_data["pending_tasks"]),  # type: ignore[arg-type]
    )
