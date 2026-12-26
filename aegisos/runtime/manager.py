import asyncio
from dataclasses import dataclass

from aegisos.config import settings


@dataclass
class AgentRuntime:
    agent_id: int
    status: str = "idle"


class AgentRuntimeManager:
    def __init__(self, max_runtimes: int | None = None) -> None:
        self._runtimes: dict[int, AgentRuntime] = {}
        self._lock = asyncio.Lock()
        self.max_runtimes = settings.max_runtimes if max_runtimes is None else max_runtimes

    async def create_runtime(self, agent_id: int, status: str = "idle") -> AgentRuntime:
        async with self._lock:
            if agent_id in self._runtimes:
                raise ValueError(f"Runtime already exists for agent {agent_id}")
            if len(self._runtimes) >= self.max_runtimes:
                raise RuntimeError(
                    f"Maximum runtime capacity ({self.max_runtimes}) reached"
                )
            runtime = AgentRuntime(agent_id=agent_id, status=status)
            self._runtimes[agent_id] = runtime
            return runtime

    def get_runtime(self, agent_id: int) -> AgentRuntime | None:
        return self._runtimes.get(agent_id)

    async def remove_runtime(self, agent_id: int) -> AgentRuntime | None:
        async with self._lock:
            return self._runtimes.pop(agent_id, None)

    def active_count(self) -> int:
        return len(self._runtimes)

    def active_agent_ids(self) -> list[int]:
        return sorted(self._runtimes.keys())


runtime_manager = AgentRuntimeManager()
