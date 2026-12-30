from datetime import UTC, datetime
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.api.schemas import (
    AgentCreate,
    AgentResponse,
    ApprovalResponse,
    AuditLogResponse,
    ExecutionCreate,
    ExecutionEventResponse,
    ExecutionResponse,
    PaginatedAuditResponse,
    PaginatedExecutionsResponse,
    RecoveryResponse,
    ResolutionRequest,
    RuntimesResponse,
    SchedulerStatusResponse,
)
from aegisos.config import settings
from aegisos.database.models import ExecutionStatus
from aegisos.database.operations import (
    create_agent,
    create_execution,
    delete_agent,
    get_agent,
    get_execution,
    list_agents,
    list_audit_logs_paginated,
    list_executions_by_agent,
    list_executions_paginated,
)
from aegisos.database.session import get_session
from aegisos.observability.events import EventType, list_execution_events, record_event
from aegisos.observability.metrics import runtime_metrics
from aegisos.recovery.engine import (
    CheckpointNotFoundError,
    InvalidCheckpointError,
    RecoveryConflictError,
    RecoveryEngine,
    RecoveryNotFoundError,
    get_recovery_engine,
    get_recovery_executor,
    get_recovery_session_factory,
)
from aegisos.runtime.execution import (
    AgentNotRunningError,
    ExecutionHandler,
    ExecutorNotConfiguredError,
    get_execution_handler,
)
from aegisos.runtime.react import ReActExecutor
from aegisos.runtime.lifecycle import (
    AgentNotFoundError,
    InvalidTransitionError,
    pause_agent,
    resume_agent,
    start_agent,
    stop_agent,
)
from aegisos.runtime.limits import resource_limiter
from aegisos.runtime.manager import runtime_manager
from aegisos.scheduler.application.interfaces import (
    IEventPublisher,
    IMetricsRecorder,
    ISchedulerEngine,
    ITaskRepository,
)
from aegisos.scheduler.application.use_cases import SubmitTaskUseCase
from aegisos.scheduler.domain.models import Task
from aegisos.scheduler.presentation.router import (
    get_engine,
    get_metrics,
    get_publisher,
    get_repository,
)
from aegisos.security.policy import (
    ApprovalConflictError,
    ApprovalNotFoundError,
    approval_manager,
    verify_operator_token,
)

logger = logging.getLogger(__name__)
router = APIRouter()


def require_operator(
    x_operator_token: str | None = Header(default=None),
) -> None:
    if not verify_operator_token(x_operator_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Valid operator token required",
        )


@router.post("/agents", response_model=AgentResponse, status_code=status.HTTP_201_CREATED)
async def create_agent_endpoint(
    payload: AgentCreate,
    session: AsyncSession = Depends(get_session),
) -> AgentResponse:
    agent = await create_agent(session, name=payload.name, description=payload.description)
    return AgentResponse.model_validate(agent)


@router.get("/agents", response_model=list[AgentResponse])
async def list_agents_endpoint(
    session: AsyncSession = Depends(get_session),
) -> list[AgentResponse]:
    agents = await list_agents(session)
    return [AgentResponse.model_validate(agent) for agent in agents]


@router.get("/agents/{agent_id}", response_model=AgentResponse)
async def get_agent_endpoint(
    agent_id: int,
    session: AsyncSession = Depends(get_session),
) -> AgentResponse:
    agent = await get_agent(session, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    return AgentResponse.model_validate(agent)


@router.delete("/agents/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent_endpoint(
    agent_id: int,
    session: AsyncSession = Depends(get_session),
) -> Response:
    """Delete a stopped or created agent and its execution history."""
    agent = await get_agent(session, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    if agent.status in {"initializing", "running", "paused"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot delete agent in '{agent.status}' state; stop it first",
        )
    await runtime_manager.remove_runtime(agent_id)
    await delete_agent(session, agent_id)
    logger.info("Deleted agent_id=%s name=%s", agent_id, agent.name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/agents/{agent_id}/executions",
    response_model=ExecutionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_execution_endpoint(
    agent_id: int,
    payload: ExecutionCreate,
    session: AsyncSession = Depends(get_session),
    repository: ITaskRepository = Depends(get_repository),
    engine: ISchedulerEngine = Depends(get_engine),
    publisher: IEventPublisher = Depends(get_publisher),
    metrics: IMetricsRecorder = Depends(get_metrics),
    session_factory: async_sessionmaker[AsyncSession] = Depends(
        get_recovery_session_factory
    ),
) -> ExecutionResponse:
    agent = await get_agent(session, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    execution = await create_execution(
        session,
        agent_id=agent_id,
        task_input=payload.task_input,
        memory_eligible=payload.memory_eligible,
    )
    use_case = SubmitTaskUseCase(
        repository=repository,
        engine=engine,
        publisher=publisher,
        metrics=metrics,
    )
    await use_case.execute(
        Task(
            agent_id=agent_id,
            execution_id=execution.id,
            name=f"execution-{execution.id}",
            priority=payload.priority,
            payload={
                "task_input": payload.task_input,
                "memory_eligible": payload.memory_eligible,
            },
        )
    )
    await record_event(
        session_factory,
        agent_id,
        execution.id,
        EventType.EXECUTION_QUEUED,
        {"priority": payload.priority},
    )
    return ExecutionResponse.model_validate(execution)


@router.get("/executions/{execution_id}", response_model=ExecutionResponse)
async def get_execution_endpoint(
    execution_id: int,
    session: AsyncSession = Depends(get_session),
) -> ExecutionResponse:
    execution = await get_execution(session, execution_id)
    if execution is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Execution not found"
        )
    return ExecutionResponse.model_validate(execution)


@router.get("/agents/{agent_id}/executions", response_model=list[ExecutionResponse])
async def list_agent_executions_endpoint(
    agent_id: int,
    session: AsyncSession = Depends(get_session),
) -> list[ExecutionResponse]:
    agent = await get_agent(session, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    executions = await list_executions_by_agent(session, agent_id)
    return [ExecutionResponse.model_validate(execution) for execution in executions]


@router.get("/system/runtimes", response_model=RuntimesResponse)
async def get_system_runtimes() -> RuntimesResponse:
    return RuntimesResponse(
        active_count=runtime_manager.active_count(),
        active_agent_ids=runtime_manager.active_agent_ids(),
    )


@router.get("/system/scheduler", response_model=SchedulerStatusResponse)
async def get_system_scheduler(
    engine: ISchedulerEngine = Depends(get_engine),
) -> SchedulerStatusResponse:
    queued = await engine.pending_count()
    running = getattr(engine, "running_count", 0)
    return SchedulerStatusResponse(
        queued_tasks=queued,
        running_tasks=running,
        **resource_limiter.snapshot(),
    )


@router.get("/system/metrics")
async def get_system_metrics(
    session: AsyncSession = Depends(get_session),
) -> dict[str, object]:
    return await runtime_metrics.snapshot(session)


@router.get("/executions/{execution_id}/events", response_model=list[ExecutionEventResponse])
async def get_execution_events_endpoint(
    execution_id: int,
    session: AsyncSession = Depends(get_session),
) -> list[ExecutionEventResponse]:
    execution = await get_execution(session, execution_id)
    if execution is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Execution not found"
        )
    events = await list_execution_events(session, execution_id)
    return [ExecutionEventResponse.model_validate(ev) for ev in events]


@router.post("/agents/{agent_id}/start", response_model=AgentResponse)
async def start_agent_endpoint(
    agent_id: int,
    session: AsyncSession = Depends(get_session),
) -> AgentResponse:
    try:
        agent = await start_agent(session, agent_id, runtime_manager)
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return AgentResponse.model_validate(agent)


@router.post("/agents/{agent_id}/pause", response_model=AgentResponse)
async def pause_agent_endpoint(
    agent_id: int,
    session: AsyncSession = Depends(get_session),
) -> AgentResponse:
    try:
        agent = await pause_agent(session, agent_id, runtime_manager)
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return AgentResponse.model_validate(agent)


@router.post("/agents/{agent_id}/resume", response_model=AgentResponse)
async def resume_agent_endpoint(
    agent_id: int,
    session: AsyncSession = Depends(get_session),
) -> AgentResponse:
    try:
        agent = await resume_agent(session, agent_id, runtime_manager)
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return AgentResponse.model_validate(agent)


@router.post("/agents/{agent_id}/stop", response_model=AgentResponse)
async def stop_agent_endpoint(
    agent_id: int,
    session: AsyncSession = Depends(get_session),
) -> AgentResponse:
    try:
        agent = await stop_agent(session, agent_id, runtime_manager)
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return AgentResponse.model_validate(agent)


@router.post("/agents/{agent_id}/execute", response_model=ExecutionResponse)
async def execute_agent_endpoint(
    agent_id: int,
    payload: ExecutionCreate,
    session: AsyncSession = Depends(get_session),
    handler: ExecutionHandler = Depends(get_execution_handler),
) -> ExecutionResponse:
    try:
        execution = await handler.execute(
            session,
            agent_id,
            payload.task_input,
            memory_eligible=payload.memory_eligible,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AgentNotRunningError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ExecutorNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return ExecutionResponse.model_validate(execution)


@router.post("/executions/{execution_id}/recover", response_model=RecoveryResponse)
async def recover_execution_endpoint(
    execution_id: int,
    engine: RecoveryEngine = Depends(get_recovery_engine),
    session_factory: async_sessionmaker[AsyncSession] = Depends(
        get_recovery_session_factory
    ),
    executor: ReActExecutor = Depends(get_recovery_executor),
) -> RecoveryResponse:
    try:
        execution, restored_step = await engine.recover(
            session_factory, execution_id, executor
        )
    except (RecoveryNotFoundError, CheckpointNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidCheckpointError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except RecoveryConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return RecoveryResponse(
        execution_id=execution.id,
        status=execution.status,
        restored_step=restored_step,
    )


@router.get("/executions", response_model=PaginatedExecutionsResponse)
async def list_executions_endpoint(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    agent_id: int | None = Query(default=None, ge=1),
    status_filter: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_session),
) -> PaginatedExecutionsResponse:
    items, total = await list_executions_paginated(
        session, limit=limit, offset=offset, agent_id=agent_id, status=status_filter
    )
    return PaginatedExecutionsResponse(
        items=[ExecutionResponse.model_validate(x) for x in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("/executions/{execution_id}/cancel", response_model=ExecutionResponse)
async def cancel_execution_endpoint(
    execution_id: int,
    session: AsyncSession = Depends(get_session),
    handler: ExecutionHandler = Depends(get_execution_handler),
    rec_engine: RecoveryEngine = Depends(get_recovery_engine),
    repository: ITaskRepository = Depends(get_repository),
    sched_engine: ISchedulerEngine = Depends(get_engine),
    session_factory: async_sessionmaker[AsyncSession] = Depends(
        get_recovery_session_factory
    ),
) -> ExecutionResponse:
    execution = await get_execution(session, execution_id)
    if execution is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Execution not found"
        )
    if execution.status in {
        ExecutionStatus.COMPLETED.value,
        ExecutionStatus.FAILED.value,
        ExecutionStatus.CANCELLED.value,
    }:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Execution {execution_id} is already {execution.status}",
        )

    cancelled_active = handler.cancel(execution_id) or rec_engine.cancel(execution_id)

    for task in await repository.list_all():
        if task.execution_id == execution_id and task.status.value == "PENDING":
            task.mark_cancelled()
            await repository.update(task)
            await sched_engine.cancel(task.id)

    if not cancelled_active:
        execution.status = ExecutionStatus.CANCELLED.value
        execution.completed_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(execution)
        await record_event(
            session_factory,
            execution.agent_id,
            execution.id,
            EventType.EXECUTION_CANCELLED,
            {"source": "api"},
        )
    else:
        await session.refresh(execution)
        if execution.status != ExecutionStatus.CANCELLED.value:
            execution.status = ExecutionStatus.CANCELLED.value
            execution.completed_at = execution.completed_at or datetime.now(UTC)
            await session.commit()
            await session.refresh(execution)
    return ExecutionResponse.model_validate(execution)


@router.get("/system/audit", response_model=PaginatedAuditResponse)
async def get_system_audit(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> PaginatedAuditResponse:
    items, total = await list_audit_logs_paginated(session, limit=limit, offset=offset)
    return PaginatedAuditResponse(
        items=[AuditLogResponse.model_validate(x) for x in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/system/config")
async def get_system_config(
    sched_engine: ISchedulerEngine = Depends(get_engine),
) -> dict[str, object]:
    return {
        "app_name": settings.app_name,
        "max_runtimes": settings.max_runtimes,
        "max_concurrent_llm_calls": settings.max_concurrent_llm_calls,
        "max_concurrent_tool_calls": settings.max_concurrent_tool_calls,
        "max_reasoning_iterations": settings.max_reasoning_iterations,
        "max_execution_seconds": settings.max_execution_seconds,
        "aging_interval_seconds": settings.aging_interval_seconds,
        "ollama_model": settings.ollama_model,
        "ollama_embed_model": settings.ollama_embed_model,
        "sandbox_cpus": settings.sandbox_cpus,
        "sandbox_memory": settings.sandbox_memory,
        "sandbox_pids_limit": settings.sandbox_pids_limit,
        "sandbox_timeout_seconds": settings.sandbox_timeout_seconds,
        "approval_timeout_seconds": settings.approval_timeout_seconds,
        "scheduler_algorithm": getattr(sched_engine, "algorithm_name", "UNKNOWN"),
    }


@router.get(
    "/approvals",
    response_model=list[ApprovalResponse],
    dependencies=[Depends(require_operator)],
)
async def list_approvals_endpoint() -> list[ApprovalResponse]:
    return [ApprovalResponse(**item) for item in approval_manager.list_pending()]


@router.post(
    "/approvals/{request_id}/approve",
    response_model=ApprovalResponse,
    dependencies=[Depends(require_operator)],
)
async def approve_request_endpoint(request_id: str) -> ApprovalResponse:
    try:
        return ApprovalResponse(**approval_manager.resolve(request_id, True))
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post(
    "/approvals/{request_id}/reject",
    response_model=ApprovalResponse,
    dependencies=[Depends(require_operator)],
)
async def reject_request_endpoint(request_id: str) -> ApprovalResponse:
    try:
        return ApprovalResponse(**approval_manager.resolve(request_id, False))
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post(
    "/executions/{execution_id}/resolve",
    response_model=RecoveryResponse,
    dependencies=[Depends(require_operator)],
)
async def resolve_execution_endpoint(
    execution_id: int,
    payload: ResolutionRequest,
    rec_engine: RecoveryEngine = Depends(get_recovery_engine),
    session_factory: async_sessionmaker[AsyncSession] = Depends(
        get_recovery_session_factory
    ),
    executor: ReActExecutor = Depends(get_recovery_executor),
) -> RecoveryResponse:
    try:
        execution, step = await rec_engine.resolve_uncertain(
            session_factory,
            execution_id,
            action=payload.action,
            executor=executor,
            output=payload.output,
            acknowledge_uncertainty=payload.acknowledge_uncertainty,
        )
    except (RecoveryNotFoundError, CheckpointNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidCheckpointError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except RecoveryConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return RecoveryResponse(
        execution_id=execution.id,
        status=execution.status,
        restored_step=step,
    )
