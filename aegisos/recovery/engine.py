"""Minimal explicit crash recovery engine for interrupted executions."""

import asyncio
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.checkpoint.manager import load_latest_checkpoint, validate_checkpoint_state
from aegisos.database.models import Execution, ExecutionStatus
from aegisos.database.operations import get_agent, get_execution
from aegisos.database.session import async_session_factory
from aegisos.llm.provider import OllamaProvider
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
        self._lock = asyncio.Lock()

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

            try:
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
                    return exec_row, restored_step

            async with session_factory() as session:
                exec_row = await get_execution(session, execution_id)
                if exec_row is None:
                    raise RecoveryNotFoundError(f"Execution {execution_id} not found")
                exec_row.task_output = output
                exec_row.status = ExecutionStatus.COMPLETED.value
                exec_row.completed_at = datetime.now(UTC)
                await session.commit()
                await session.refresh(exec_row)
                return exec_row, restored_step
        finally:
            async with self._lock:
                self._active_executions.discard(execution_id)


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
