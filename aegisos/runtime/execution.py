"""Minimal asynchronous execution handler with scoped database sessions."""

import asyncio
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.database.models import Execution, ExecutionStatus
from aegisos.database.operations import create_execution, get_agent, get_execution
from aegisos.database.session import async_session_factory
from aegisos.llm.provider import OllamaProvider
from aegisos.memory.manager import MemoryManager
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
    def __init__(
        self,
        executor: Executor | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        memory_manager: MemoryManager | None = None,
    ) -> None:
        self._executor = executor
        self._session_factory = session_factory
        self._memory_manager = memory_manager

    async def execute(
        self,
        session: AsyncSession,
        agent_id: int,
        task_input: str,
        memory_eligible: bool = False,
    ) -> Execution:
        sf = self._session_factory or async_sessionmaker(
            bind=session.bind, expire_on_commit=False
        )

        # Phase 1: validate and persist RUNNING, then close session before any I/O.
        agent = await get_agent(session, agent_id)
        if agent is None:
            await session.close()
            raise AgentNotFoundError(f"Agent {agent_id} not found")

        if AgentStatus(agent.status) != AgentStatus.RUNNING:
            await session.close()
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
        exec_id = execution.id
        await session.close()

        # Phase 2: execute with no database transaction held open.
        try:
            if self._executor is None:
                raise ExecutorNotConfiguredError("No executor configured")
            output = await self._executor.execute(agent_id, task_input, exec_id)
        except asyncio.CancelledError:
            async with sf() as fin:
                row = await get_execution(fin, exec_id)
                if row is not None:
                    row.status = ExecutionStatus.CANCELLED.value
                    row.completed_at = datetime.now(UTC)
                    await asyncio.shield(fin.commit())
            raise
        except ExecutorNotConfiguredError as exc:
            async with sf() as fin:
                row = await get_execution(fin, exec_id)
                if row is not None:
                    row.status = ExecutionStatus.FAILED.value
                    row.task_output = str(exc)
                    row.completed_at = datetime.now(UTC)
                    await fin.commit()
            raise
        except Exception as exc:
            async with sf() as fin:
                row = await get_execution(fin, exec_id)
                if row is None:
                    raise
                row.status = ExecutionStatus.FAILED.value
                row.task_output = str(exc)
                row.completed_at = datetime.now(UTC)
                await fin.commit()
                await fin.refresh(row)
                return row

        # Phase 3: persist final COMPLETED result in a fresh session and close it.
        async with sf() as fin:
            row = await get_execution(fin, exec_id)
            if row is None:
                raise RuntimeError(f"Execution {exec_id} not found during finalization")
            row.task_output = output
            row.status = ExecutionStatus.COMPLETED.value
            row.completed_at = datetime.now(UTC)
            await fin.commit()
            await fin.refresh(row)

        if memory_eligible and self._memory_manager is not None:
            await self._memory_manager.index_execution(row)

        return row


execution_handler = ExecutionHandler(
    ReActExecutor(
        provider=OllamaProvider(),
        tool_executor=default_tool_registry,
        checkpoint_session_factory=async_session_factory,
    ),
    session_factory=async_session_factory,
)


def get_execution_handler() -> ExecutionHandler:
    return execution_handler
