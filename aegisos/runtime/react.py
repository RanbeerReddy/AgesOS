"""Minimal ReAct reasoning loop executor with checkpointing."""

import asyncio
import copy
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.checkpoint.manager import CHECKPOINT_SCHEMA_VERSION, save_checkpoint
from aegisos.config import settings
from aegisos.llm.provider import LLMProvider
from aegisos.memory.context import assemble_context
from aegisos.memory.manager import MemoryManager
from aegisos.observability.events import EventType, record_event
from aegisos.security.policy import ExecutionContext, PermissionDeniedError
from aegisos.tools.registry import EffectClass


class ToolExecutor(Protocol):
    def list_tools(self, agent_id: int | None = None) -> list[dict[str, Any]]: ...
    async def execute_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        context: ExecutionContext,
        before_execute: Callable[[EffectClass], Awaitable[None]] | None = None,
    ) -> str: ...


class ReActExecutor:
    def __init__(
        self,
        provider: LLMProvider,
        tool_executor: ToolExecutor | None = None,
        max_iterations: int | None = None,
        max_duration: float | None = None,
        checkpoint_session_factory: async_sessionmaker[AsyncSession] | None = None,
        memory_manager: MemoryManager | None = None,
        memory_session_factory: async_sessionmaker[AsyncSession] | None = None,
    ) -> None:
        self._provider = provider
        self._tool_executor = tool_executor
        self.max_iterations = (
            settings.max_reasoning_iterations
            if max_iterations is None
            else max_iterations
        )
        self.max_duration = (
            settings.max_execution_seconds if max_duration is None else max_duration
        )
        self._checkpoint_session_factory = checkpoint_session_factory
        self._memory_manager = memory_manager
        self._memory_session_factory = (
            memory_session_factory or checkpoint_session_factory
        )

    async def execute(self, agent_id: int, task_input: str, execution_id: int) -> str:
        context = ExecutionContext(agent_id=agent_id, execution_id=execution_id)
        try:
            return await asyncio.wait_for(
                self._run(task_input, context), timeout=self.max_duration
            )
        except TimeoutError as exc:
            raise RuntimeError(
                f"Execution timed out after {self.max_duration}s"
            ) from exc

    async def resume(
        self,
        agent_id: int,
        task_input: str,
        execution_id: int,
        state: dict[str, Any],
        start_step: int = 0,
    ) -> str:
        remaining = float(state["deadline_epoch"]) - time.time()
        if remaining <= 0:
            raise RuntimeError(f"Execution timed out after {self.max_duration}s")
        context = ExecutionContext(agent_id=agent_id, execution_id=execution_id)
        try:
            return await asyncio.wait_for(
                self._run(task_input, context, initial_state=state, start_step=start_step),
                timeout=remaining,
            )
        except TimeoutError as exc:
            raise RuntimeError(
                f"Execution timed out after {self.max_duration}s"
            ) from exc

    async def _save(
        self,
        agent_id: int,
        execution_id: int,
        step_number: int,
        messages: list[dict[str, Any]],
        iterations_completed: int,
        last_step: str,
        deadline_epoch: float,
        last_tool_call: dict[str, Any] | None = None,
        pending_operation: dict[str, Any] | None = None,
    ) -> None:
        if self._checkpoint_session_factory is None:
            return
        state: dict[str, Any] = {
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "messages": messages,
            "iterations_completed": iterations_completed,
            "last_step": last_step,
            "deadline_epoch": deadline_epoch,
            "last_tool_call": last_tool_call,
            "pending_operation": pending_operation,
        }
        await save_checkpoint(
            self._checkpoint_session_factory,
            execution_id=execution_id,
            step_number=step_number,
            state=state,
        )
        await record_event(
            self._checkpoint_session_factory,
            agent_id,
            execution_id,
            EventType.CHECKPOINT_CREATED,
            {"step_number": step_number, "last_step": last_step},
        )

    async def _run(
        self,
        task_input: str,
        context: ExecutionContext,
        initial_state: dict[str, Any] | None = None,
        start_step: int = 0,
    ) -> str:
        if initial_state is None:
            memories: list[str] = []
            if (
                self._memory_manager is not None
                and self._memory_session_factory is not None
            ):
                memories = await self._memory_manager.retrieve_memories(
                    self._memory_session_factory,
                    context.agent_id,
                    task_input,
                )
                if self._checkpoint_session_factory is not None:
                    await record_event(
                        self._checkpoint_session_factory,
                        context.agent_id,
                        context.execution_id,
                        EventType.MEMORY_RETRIEVED,
                        {"count": len(memories)},
                    )
            messages: list[dict[str, Any]] = assemble_context(
                [{"role": "user", "content": task_input}],
                memories=memories,
            )
            iterations_completed = 0
            deadline_epoch = time.time() + self.max_duration
            step = 0
            await self._save(
                context.agent_id,
                context.execution_id,
                step,
                messages,
                iterations_completed,
                "initialized",
                deadline_epoch,
            )
        else:
            messages = copy.deepcopy(initial_state["messages"])
            iterations_completed = initial_state["iterations_completed"]
            deadline_epoch = float(initial_state["deadline_epoch"])
            step = start_step

        tools = (
            self._tool_executor.list_tools(agent_id=context.agent_id)
            if self._tool_executor is not None
            else None
        )
        if tools and (not messages or messages[0].get("role") != "system"):
            messages.insert(
                0,
                {
                    "role": "system",
                    "content": (
                        "You are an AgesOS autonomous agent on Windows 11. "
                        "Use the provided tools directly to search, list, create, copy, move, "
                        "or delete files and run approved commands instead of replying with manual instructions."
                    ),
                },
            )

        while iterations_completed < self.max_iterations:
            bounded_messages = assemble_context(messages)
            response = await self._provider.chat(bounded_messages, tools=tools)
            if self._checkpoint_session_factory is not None:
                await record_event(
                    self._checkpoint_session_factory,
                    context.agent_id,
                    context.execution_id,
                    EventType.MODEL_CALLED,
                    {
                        "iteration": iterations_completed + 1,
                        "has_tool_call": response.tool_call is not None,
                    },
                )
            if response.tool_call is None:
                return response.content or ""

            if self._tool_executor is None:
                raise RuntimeError(
                    f"Tool '{response.tool_call.name}' requested, but no tool executor is configured"
                )

            if self._checkpoint_session_factory is not None:
                await record_event(
                    self._checkpoint_session_factory,
                    context.agent_id,
                    context.execution_id,
                    EventType.TOOL_REQUESTED,
                    {"tool_name": response.tool_call.name},
                )

            call_info = {
                "name": response.tool_call.name,
                "arguments": response.tool_call.arguments,
            }
            messages.append(
                {
                    "role": "assistant",
                    "content": response.content or "",
                    "tool_calls": [{"function": call_info}],
                }
            )

            async def _before_execute(effect: EffectClass) -> None:
                nonlocal step
                if effect == EffectClass.NON_IDEMPOTENT:
                    step += 1
                    await self._save(
                        context.agent_id,
                        context.execution_id,
                        step,
                        messages,
                        iterations_completed,
                        "pending_operation",
                        deadline_epoch,
                        last_tool_call=call_info,
                        pending_operation={
                            "operation_id": uuid.uuid4().hex,
                            "tool_name": call_info["name"],
                            "effect_class": effect.value,
                        },
                    )

            try:
                observation = await self._tool_executor.execute_tool(
                    response.tool_call.name,
                    response.tool_call.arguments,
                    context,
                    before_execute=_before_execute,
                )
                tool_ok = True
            except PermissionDeniedError:
                observation = f"Permission denied for tool '{response.tool_call.name}'."
                tool_ok = False

            if self._checkpoint_session_factory is not None:
                await record_event(
                    self._checkpoint_session_factory,
                    context.agent_id,
                    context.execution_id,
                    EventType.TOOL_COMPLETED,
                    {"tool_name": response.tool_call.name, "allowed": tool_ok},
                )

            messages.append({"role": "tool", "content": observation})
            iterations_completed += 1
            step += 1
            await self._save(
                context.agent_id,
                context.execution_id,
                step,
                messages,
                iterations_completed,
                "tool_completed",
                deadline_epoch,
                last_tool_call=call_info,
                pending_operation=None,
            )

        raise RuntimeError(
            f"Exceeded maximum reasoning iterations ({self.max_iterations})"
        )
