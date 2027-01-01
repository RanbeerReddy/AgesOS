"""Minimal explicit crash recovery engine for interrupted executions."""

import asyncio
from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.checkpoint.manager import (
    load_latest_checkpoint,
    save_checkpoint,
    validate_checkpoint_state,
)
from aegisos.database.models import Execution, ExecutionStatus
from aegisos.database.operations import get_agent, get_execution
from aegisos.database.session import async_session_factory
from aegisos.llm.provider import OllamaProvider
from aegisos.observability.events import EventType, record_event
from aegisos.observability.metrics import runtime_metrics
from aegisos.runtime.lifecycle import AgentStatus
from aegisos.runtime.react import ReActExecutor
from aegisos.tools.builtin import default_tool_registry
from aegisos.tools.registry import EffectClass

_TERMINAL_STATUSES = {
    ExecutionStatus.COMPLETED.value,
    ExecutionStatus.CANCELLED.value,
    ExecutionStatus.FAILED.value,
}


class RecoveryNotFoundError(Exception):
    pass


class CheckpointNotFoundError(Exception):
    pass


class InvalidCheckpointError(Exception):
    pass


class RecoveryConflictError(Exception):
    pass


class RecoveryEngine:
    def __init__(self) -> None:
        self._active_executions: set[int] = set()
        self._active_tasks: dict[int, asyncio.Task[object]] = {}
        self._lock = asyncio.Lock()

    def cancel(self, execution_id: int) -> bool:
        task = self._active_tasks.get(execution_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    async def resolve_uncertain(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        execution_id: int,
        action: str,
        executor: ReActExecutor | None = None,
        output: str | None = None,
        acknowledge_uncertainty: bool = False,
    ) -> tuple[Execution, int]:
        if action not in {"confirm_completed", "authorize_retry", "abort"}:
            raise RecoveryConflictError(f"Unsupported resolution action '{action}'")

        async with self._lock:
            if execution_id in self._active_executions:
                raise RecoveryConflictError(f"Execution {execution_id} is already active")
            self._active_executions.add(execution_id)

        try:
            async with session_factory() as session:
                execution = await get_execution(session, execution_id)
                if execution is None:
                    raise RecoveryNotFoundError(f"Execution {execution_id} not found")
                if execution.status in _TERMINAL_STATUSES:
                    raise RecoveryConflictError(
                        f"Execution {execution_id} is already {execution.status}"
                    )
                checkpoint = await load_latest_checkpoint(session, execution_id)
                if checkpoint is None:
                    raise CheckpointNotFoundError(
                        f"No checkpoint found for execution {execution_id}"
                    )
                try:
                    state = validate_checkpoint_state(checkpoint.state)
                except ValueError as exc:
                    raise InvalidCheckpointError(str(exc)) from exc

                pending = state.get("pending_operation")
                if (
                    pending is None
                    or pending.get("effect_class") != EffectClass.NON_IDEMPOTENT.value
                ):
                    raise RecoveryConflictError(
                        f"Execution {execution_id} has no unresolved non-idempotent operation"
                    )

                next_step = checkpoint.step_number + 1
                agent_id = execution.agent_id
                op_id = pending["operation_id"]
                tool_name = pending["tool_name"]

                if action == "abort":
                    result = await session.execute(
                        update(Execution)
                        .where(
                            Execution.id == execution_id,
                            Execution.status.notin_(_TERMINAL_STATUSES),
                        )
                        .values(
                            status=ExecutionStatus.CANCELLED.value,
                            task_output="Aborted by operator resolution",
                            completed_at=datetime.now(UTC),
                        )
                    )
                    if result.rowcount != 1:
                        await session.rollback()
                        raise RecoveryConflictError(
                            f"Execution {execution_id} is already in a terminal state"
                        )
                    await session.commit()
                    updated = await get_execution(session, execution_id)
                    if updated is None:
                        raise RecoveryNotFoundError(f"Execution {execution_id} not found")
                    resolved_state = {
                        **state,
                        "last_step": "operator_aborted",
                        "pending_operation": None,
                    }
                    await save_checkpoint(
                        session_factory, execution_id, next_step, resolved_state
                    )
                    await record_event(
                        session_factory,
                        agent_id,
                        execution_id,
                        EventType.EXECUTION_CANCELLED,
                        {"resolution": "abort", "operation_id": op_id},
                    )
                    return updated, next_step

                if action == "confirm_completed":
                    final_output = (
                        output if output is not None else "Confirmed completed by operator"
                    )
                    result = await session.execute(
                        update(Execution)
                        .where(
                            Execution.id == execution_id,
                            Execution.status.notin_(_TERMINAL_STATUSES),
                        )
                        .values(
                            status=ExecutionStatus.COMPLETED.value,
                            task_output=final_output,
                            completed_at=datetime.now(UTC),
                        )
                    )
                    if result.rowcount != 1:
                        await session.rollback()
                        raise RecoveryConflictError(
                            f"Execution {execution_id} is already in a terminal state"
                        )
                    await session.commit()
                    updated = await get_execution(session, execution_id)
                    if updated is None:
                        raise RecoveryNotFoundError(f"Execution {execution_id} not found")
                    messages = list(state["messages"])
                    messages.append({"role": "tool", "content": final_output})
                    resolved_state = {
                        **state,
                        "messages": messages,
                        "iterations_completed": state["iterations_completed"] + 1,
                        "last_step": "operator_confirmed_completed",
                        "pending_operation": None,
                    }
                    await save_checkpoint(
                        session_factory, execution_id, next_step, resolved_state
                    )
                    await record_event(
                        session_factory,
                        agent_id,
                        execution_id,
                        EventType.EXECUTION_COMPLETED,
                        {"resolution": "confirm_completed", "operation_id": op_id},
                    )
                    return updated, next_step

                # authorize_retry
                if not acknowledge_uncertainty:
                    raise RecoveryConflictError(
                        "Operator must explicitly acknowledge uncertainty before authorizing retry"
                    )
                agent = await get_agent(session, agent_id)
                if agent is None or AgentStatus(agent.status) != AgentStatus.RUNNING:
                    raise RecoveryConflictError(f"Agent {agent_id} is not running")

            resolved_state = {
                **state,
                "last_step": "operator_retry_authorized",
                "pending_operation": None,
            }
            await save_checkpoint(session_factory, execution_id, next_step, resolved_state)
            await record_event(
                session_factory,
                agent_id,
                execution_id,
                EventType.RECOVERY_STARTED,
                {
                    "resolution": "authorize_retry",
                    "tool_name": tool_name,
                    "operation_id": op_id,
                },
            )
            if executor is None:
                executor = get_recovery_executor()
            return await self._recover_claimed(session_factory, execution_id, executor)
        finally:
            async with self._lock:
                self._active_executions.discard(execution_id)

    async def recover(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        execution_id: int,
        executor: ReActExecutor,
    ) -> tuple[Execution, int]:
        async with self._lock:
            if execution_id in self._active_executions:
                raise RecoveryConflictError(f"Execution {execution_id} is already active")
            self._active_executions.add(execution_id)

        try:
            return await self._recover_claimed(session_factory, execution_id, executor)
        finally:
            async with self._lock:
                self._active_executions.discard(execution_id)

    async def _recover_claimed(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        execution_id: int,
        executor: ReActExecutor,
    ) -> tuple[Execution, int]:
        async with session_factory() as session:
            execution = await get_execution(session, execution_id)
            if execution is None:
                raise RecoveryNotFoundError(f"Execution {execution_id} not found")
            if execution.status in _TERMINAL_STATUSES:
                raise RecoveryConflictError(
                    f"Execution {execution_id} cannot recover from status '{execution.status}'"
                )

            checkpoint = await load_latest_checkpoint(session, execution_id)
            if checkpoint is None:
                raise CheckpointNotFoundError(
                    f"No checkpoint found for execution {execution_id}"
                )

            try:
                state = validate_checkpoint_state(checkpoint.state)
            except ValueError as exc:
                raise InvalidCheckpointError(str(exc)) from exc

            agent = await get_agent(session, execution.agent_id)
            if agent is None or AgentStatus(agent.status) != AgentStatus.RUNNING:
                raise RecoveryConflictError(
                    f"Agent {execution.agent_id} is not running"
                )

            pending = state.get("pending_operation")
            if (
                pending is not None
                and pending.get("effect_class") == EffectClass.NON_IDEMPOTENT.value
            ):
                raise RecoveryConflictError(
                    f"Manual resolution required: unresolved non-idempotent operation "
                    f"'{pending['tool_name']}' (operation_id={pending['operation_id']})"
                )

            execution.status = ExecutionStatus.RUNNING.value
            await session.commit()
            agent_id = execution.agent_id
            task_input = execution.task_input
            restored_step = checkpoint.step_number

        runtime_metrics.recovery_attempts += 1
        await record_event(
            session_factory,
            agent_id,
            execution_id,
            EventType.RECOVERY_STARTED,
            {"restored_step": restored_step},
        )

        try:
            cur_task = asyncio.current_task()
            if cur_task is not None:
                self._active_tasks[execution_id] = cur_task
            async with runtime_metrics.track_execution("recovery"):
                output = await executor.resume(
                    agent_id=agent_id,
                    task_input=task_input,
                    execution_id=execution_id,
                    state=state,
                    start_step=restored_step,
                )
        except asyncio.CancelledError:
            async with session_factory() as session:
                exec_row = await get_execution(session, execution_id)
                if exec_row is not None:
                    exec_row.status = ExecutionStatus.CANCELLED.value
                    exec_row.completed_at = datetime.now(UTC)
                    await asyncio.shield(session.commit())
            await asyncio.shield(
                record_event(session_factory, agent_id, execution_id, EventType.EXECUTION_CANCELLED)
            )
            raise
        except Exception as exc:
            async with session_factory() as session:
                exec_row = await get_execution(session, execution_id)
                if exec_row is None:
                    raise RecoveryNotFoundError(f"Execution {execution_id} not found") from exc
                exec_row.status = ExecutionStatus.FAILED.value
                exec_row.task_output = str(exc)
                exec_row.completed_at = datetime.now(UTC)
                await session.commit()
                await session.refresh(exec_row)
            await record_event(
                session_factory,
                agent_id,
                execution_id,
                EventType.EXECUTION_FAILED,
                {"error_type": type(exc).__name__},
            )
            return exec_row, restored_step
        finally:
            self._active_tasks.pop(execution_id, None)

        async with session_factory() as session:
            exec_row = await get_execution(session, execution_id)
            if exec_row is None:
                raise RecoveryNotFoundError(f"Execution {execution_id} not found")
            exec_row.task_output = output
            exec_row.status = ExecutionStatus.COMPLETED.value
            exec_row.completed_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(exec_row)
        await record_event(
            session_factory, agent_id, execution_id, EventType.EXECUTION_COMPLETED
        )
        return exec_row, restored_step


recovery_engine = RecoveryEngine()


def get_recovery_engine() -> RecoveryEngine:
    return recovery_engine


def get_recovery_session_factory() -> async_sessionmaker[AsyncSession]:
    return async_session_factory


def get_recovery_executor() -> ReActExecutor:
    return ReActExecutor(
        provider=OllamaProvider(),
        tool_executor=default_tool_registry,
        checkpoint_session_factory=async_session_factory,
    )
