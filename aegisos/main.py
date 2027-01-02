import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Query, Response, status

from aegisos.api.extended_routes import extended_router
from aegisos.api.routes import router
from aegisos.config import settings
from aegisos.database.models import ExecutionStatus
from aegisos.database.operations import get_agent, get_execution, list_all_agent_permissions
from aegisos.database.session import async_session_factory, engine, init_db
from aegisos.observability.events import EventType, record_event
from aegisos.recovery.engine import get_recovery_session_factory
from aegisos.runtime.execution import get_execution_handler
from aegisos.scheduler.domain.models import Task
from aegisos.scheduler.infrastructure.engine import SchedulerEngine
from aegisos.scheduler.presentation.router import get_engine, get_repository
from aegisos.scheduler.presentation.router import router as scheduler_router
from aegisos.security.policy import compute_identity_hmac, init_operator_token

logger = logging.getLogger(__name__)


def _resolve_dep(app: FastAPI, dep_fn: object) -> object:
    override = app.dependency_overrides.get(dep_fn)
    return override() if override is not None else dep_fn()  # type: ignore[operator]


async def _run_dispatcher(app: FastAPI, stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        sched_engine = _resolve_dep(app, get_engine)
        if not isinstance(sched_engine, SchedulerEngine):
            await asyncio.sleep(0.05)
            continue

        session_factory = _resolve_dep(app, get_recovery_session_factory)
        repo = _resolve_dep(app, get_repository)
        handler = _resolve_dep(app, get_execution_handler)

        async def _agent_status(agent_id: int) -> str | None:
            async with session_factory() as session:  # type: ignore[operator]
                agent = await get_agent(session, agent_id)
                return agent.status if agent is not None else None

        async def _on_cancelled(task: Task) -> None:
            await repo.update(task)  # type: ignore[attr-defined]
            if task.execution_id is not None:
                async with session_factory() as session:  # type: ignore[operator]
                    ex = await get_execution(session, task.execution_id)
                    if ex is not None:
                        ex.status = ExecutionStatus.CANCELLED.value
                        ex.completed_at = datetime.now(UTC)
                        await session.commit()
                await record_event(
                    session_factory,  # type: ignore[arg-type]
                    task.agent_id,
                    task.execution_id,
                    EventType.EXECUTION_CANCELLED,
                )

        async def _run_task(task: Task) -> None:
            try:
                async with session_factory() as session:  # type: ignore[operator]
                    ex = await handler.execute(  # type: ignore[attr-defined]
                        session,
                        task.agent_id,
                        str(task.payload.get("task_input", task.name)),
                        memory_eligible=bool(task.payload.get("memory_eligible", False)),
                        existing_execution_id=task.execution_id,
                    )
                if ex.status == ExecutionStatus.COMPLETED.value:
                    task.mark_completed()
                elif ex.status == ExecutionStatus.CANCELLED.value:
                    task.mark_cancelled()
                else:
                    task.mark_failed(ex.task_output or "Execution failed")
            except asyncio.CancelledError:
                task.mark_cancelled()
                await repo.update(task)  # type: ignore[attr-defined]
                raise
            except Exception as exc:
                logger.exception("Scheduled task %s failed: %s", task.id, exc)
                task.mark_failed(str(exc))
            await repo.update(task)  # type: ignore[attr-defined]
            sched_engine._notify_wakeup()

        dispatched = await sched_engine.dispatch_next(
            _agent_status, _run_task, on_cancelled=_on_cancelled
        )
        if dispatched is None:
            wakeup = sched_engine.get_wakeup()
            wakeup.clear()
            try:
                await asyncio.wait_for(wakeup.wait(), timeout=0.1)
            except TimeoutError:
                pass


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    await init_db()
    init_operator_token()
    from aegisos.security.policy import PolicyDecision
    from aegisos.tools.builtin import default_tool_registry

    session_factory = _resolve_dep(app, get_recovery_session_factory)
    async with session_factory() as session:  # type: ignore[operator]
        for perm in await list_all_agent_permissions(session):
            try:
                default_tool_registry._policy_engine.set_permission(
                    perm.agent_id, perm.tool_name, PolicyDecision(perm.decision.upper())
                )
            except ValueError:
                pass
    stop_event = asyncio.Event()
    dispatcher = asyncio.create_task(_run_dispatcher(app, stop_event))
    try:
        yield
    finally:
        stop_event.set()
        dispatcher.cancel()
        try:
            await dispatcher
        except asyncio.CancelledError:
            pass
        sched_engine = _resolve_dep(app, get_engine)
        if isinstance(sched_engine, SchedulerEngine):
            await sched_engine.shutdown()
        await engine.dispose()


app = FastAPI(title=settings.app_name, debug=settings.debug, lifespan=lifespan)
app.include_router(router)
app.include_router(extended_router)
app.include_router(scheduler_router)


@app.get("/health")
async def health(response: Response) -> dict[str, str]:
    response.headers["X-AegisOS-Service"] = "aegisos"
    return {"status": "ok"}


@app.get("/system/identity")
async def system_identity(
    nonce: str = Query(min_length=16, max_length=128),
) -> dict[str, str]:
    digest = compute_identity_hmac(nonce)
    if digest is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operator identity not initialized",
        )
    return {"service": "aegisos", "nonce_hmac": digest}
