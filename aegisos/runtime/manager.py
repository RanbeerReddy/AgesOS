import asyncio
from dataclasses import dataclass


@dataclass
class AgentRuntime:
    agent_id: int
    status: str = "idle"


class AgentRuntimeManager:
    def __init__(self) -> None:
        self._runtimes: dict[int, AgentRuntime] = {}
        self._lock = asyncio.Lock()

    async def create_runtime(self, agent_id: int, status: str = "idle") -> AgentRuntime:
        async with self._lock:
            if agent_id in self._runtimes:
                raise ValueError(f"Runtime already exists for agent {agent_id}")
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
