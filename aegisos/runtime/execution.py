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
from aegisos.observability.events import EventType, record_event
from aegisos.observability.metrics import runtime_metrics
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
        self._active_tasks: dict[int, asyncio.Task[object]] = {}

    def cancel(self, execution_id: int) -> bool:
        task = self._active_tasks.get(execution_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    async def execute(
        self,
        session: AsyncSession,
        agent_id: int,
        task_input: str,
        memory_eligible: bool = False,
        existing_execution_id: int | None = None,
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

        if existing_execution_id is not None:
            existing = await get_execution(session, existing_execution_id)
            if existing is None:
                await session.close()
                raise RuntimeError(f"Execution {existing_execution_id} not found")
            execution = existing
        else:
            execution = await create_execution(
                session,
                agent_id=agent_id,
                task_input=task_input,
                memory_eligible=memory_eligible,
            )

        execution.status = ExecutionStatus.RUNNING.value
        await session.commit()
        exec_id = execution.id
        await session.close()

        exec_kind = "scheduled" if existing_execution_id is not None else "direct"
        await record_event(
            sf, agent_id, exec_id, EventType.EXECUTION_STARTED, {"mode": exec_kind}
        )

        # Phase 2: execute with no database transaction held open.
        current_task = asyncio.current_task()
        if current_task is not None:
            self._active_tasks[exec_id] = current_task
        try:
            async with runtime_metrics.track_execution(exec_kind):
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
            await asyncio.shield(
                record_event(sf, agent_id, exec_id, EventType.EXECUTION_CANCELLED)
            )
            raise
        except ExecutorNotConfiguredError as exc:
            async with sf() as fin:
                row = await get_execution(fin, exec_id)
                if row is not None:
                    row.status = ExecutionStatus.FAILED.value
                    row.task_output = str(exc)
                    row.completed_at = datetime.now(UTC)
                    await fin.commit()
            await record_event(
                sf, agent_id, exec_id, EventType.EXECUTION_FAILED, {"error_type": type(exc).__name__}
            )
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
            await record_event(
                sf, agent_id, exec_id, EventType.EXECUTION_FAILED, {"error_type": type(exc).__name__}
            )
            return row
        finally:
            self._active_tasks.pop(exec_id, None)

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

        await record_event(sf, agent_id, exec_id, EventType.EXECUTION_COMPLETED)

        if row.memory_eligible and self._memory_manager is not None:
            await self._memory_manager.index_execution(row)

        return row


default_memory_manager = MemoryManager()
execution_handler = ExecutionHandler(
    ReActExecutor(
        provider=OllamaProvider(),
        tool_executor=default_tool_registry,
        checkpoint_session_factory=async_session_factory,
        memory_manager=default_memory_manager,
    ),
    session_factory=async_session_factory,
    memory_manager=default_memory_manager,
)


def get_execution_handler() -> ExecutionHandler:
    return execution_handler
