from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.api.schemas import (
    AgentCreate,
    AgentResponse,
    ExecutionCreate,
    ExecutionResponse,
    RecoveryResponse,
    RuntimesResponse,
)
from aegisos.database.operations import (
    create_agent,
    create_execution,
    get_agent,
    get_execution,
    list_agents,
    list_executions_by_agent,
)
from aegisos.database.session import get_session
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

router = APIRouter()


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
) -> ExecutionResponse:
    agent = await get_agent(session, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    execution = await create_execution(
        session, agent_id=agent_id, task_input=payload.task_input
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
            payload={"task_input": payload.task_input},
        )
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
        execution = await handler.execute(session, agent_id, payload.task_input)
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
