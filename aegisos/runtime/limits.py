"""Shared asyncio concurrency limits for model and tool execution."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from aegisos.config import settings


class ResourceLimiter:
    def __init__(
        self,
        max_llm_calls: int | None = None,
        max_tool_calls: int | None = None,
    ) -> None:
        self.max_llm_calls = (
            settings.max_concurrent_llm_calls if max_llm_calls is None else max_llm_calls
        )
        self.max_tool_calls = (
            settings.max_concurrent_tool_calls if max_tool_calls is None else max_tool_calls
        )
        self._llm_sem = asyncio.Semaphore(self.max_llm_calls)
        self._tool_sem = asyncio.Semaphore(self.max_tool_calls)
        self.active_llm_calls = 0
        self.active_tool_calls = 0

    @asynccontextmanager
    async def acquire_llm(self) -> AsyncGenerator[None, None]:
        async with self._llm_sem:
            self.active_llm_calls += 1
            try:
                yield
            finally:
                self.active_llm_calls -= 1

    @asynccontextmanager
    async def acquire_tool(self) -> AsyncGenerator[None, None]:
        async with self._tool_sem:
            self.active_tool_calls += 1
            try:
                yield
            finally:
                self.active_tool_calls -= 1

    def snapshot(self) -> dict[str, int]:
        return {
            "active_llm_calls": self.active_llm_calls,
            "active_tool_calls": self.active_tool_calls,
            "max_concurrent_llm_calls": self.max_llm_calls,
            "max_concurrent_tool_calls": self.max_tool_calls,
        }


resource_limiter = ResourceLimiter()
