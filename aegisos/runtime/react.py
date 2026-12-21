"""Minimal ReAct reasoning loop executor."""

import asyncio
from typing import Any, Protocol

from aegisos.config import settings
from aegisos.llm.provider import LLMProvider


class ToolExecutor(Protocol):
    async def execute_tool(self, name: str, arguments: dict[str, Any]) -> str: ...


class ReActExecutor:
    def __init__(
        self,
        provider: LLMProvider,
        tool_executor: ToolExecutor | None = None,
        max_iterations: int | None = None,
        max_duration: float | None = None,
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

    async def execute(self, agent_id: int, task_input: str) -> str:
        try:
            return await asyncio.wait_for(
                self._run(task_input), timeout=self.max_duration
            )
        except TimeoutError as exc:
            raise RuntimeError(
                f"Execution timed out after {self.max_duration}s"
            ) from exc

    async def _run(self, task_input: str) -> str:
        messages: list[dict[str, Any]] = [{"role": "user", "content": task_input}]

        for _ in range(self.max_iterations):
            response = await self._provider.chat(messages)
            if response.tool_call is None:
                return response.content or ""

            if self._tool_executor is None:
                raise RuntimeError(
                    f"Tool '{response.tool_call.name}' requested, but no tool executor is configured"
                )

            messages.append(
                {
                    "role": "assistant",
                    "content": response.content or "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": response.tool_call.name,
                                "arguments": response.tool_call.arguments,
                            }
                        }
                    ],
                }
            )
            observation = await self._tool_executor.execute_tool(
                response.tool_call.name,
                response.tool_call.arguments,
            )
            messages.append({"role": "tool", "content": observation})

        raise RuntimeError(
            f"Exceeded maximum reasoning iterations ({self.max_iterations})"
        )
