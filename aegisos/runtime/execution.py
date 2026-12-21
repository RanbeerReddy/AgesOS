"""Minimal asynchronous execution handler for running agents."""

import asyncio
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from aegisos.database.models import Execution, ExecutionStatus
from aegisos.database.operations import create_execution, get_agent
from aegisos.database.session import async_session_factory
from aegisos.llm.provider import OllamaProvider
from aegisos.runtime.lifecycle import AgentNotFoundError, AgentStatus
from aegisos.runtime.react import ReActExecutor
from aegisos.tools.builtin import default_tool_registry


class Executor(Protocol):
    async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str: ...


class AgentNotRunningError(Exception):
    pass


class ExecutorNotConfiguredError(Exception):
    pass


class ExecutionHandler:
    def __init__(self, executor: Executor | None = None) -> None:
        self._executor = executor

    async def execute(
        self,
        session: AsyncSession,
        agent_id: int,
        task_input: str,
    ) -> Execution:
        agent = await get_agent(session, agent_id)
        if agent is None:
            raise AgentNotFoundError(f"Agent {agent_id} not found")

        if AgentStatus(agent.status) != AgentStatus.RUNNING:
            raise AgentNotRunningError(
                f"Agent {agent_id} is not running (current status: '{agent.status}')"
            )

        execution = await create_execution(
            session,
            agent_id=agent_id,
            task_input=task_input,
        )

        execution.status = ExecutionStatus.RUNNING.value
        await session.commit()

        try:
            if self._executor is None:
                raise ExecutorNotConfiguredError("No executor configured")
            output = await self._executor.execute(agent_id, task_input, execution.id)
        except asyncio.CancelledError:
            await session.rollback()
            execution.status = ExecutionStatus.CANCELLED.value
            execution.completed_at = datetime.now(UTC)
            await asyncio.shield(session.commit())
            raise
        except ExecutorNotConfiguredError as exc:
            await session.rollback()
            execution.status = ExecutionStatus.FAILED.value
            execution.task_output = str(exc)
            execution.completed_at = datetime.now(UTC)
            await session.commit()
            raise
        except Exception as exc:
            await session.rollback()
            execution.status = ExecutionStatus.FAILED.value
            execution.task_output = str(exc)
            execution.completed_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(execution)
            return execution

        execution.task_output = output
        execution.status = ExecutionStatus.COMPLETED.value
        execution.completed_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(execution)
        return execution


execution_handler = ExecutionHandler(
    ReActExecutor(
        provider=OllamaProvider(),
        tool_executor=default_tool_registry,
        checkpoint_session_factory=async_session_factory,
    )
)


def get_execution_handler() -> ExecutionHandler:
    return execution_handler
