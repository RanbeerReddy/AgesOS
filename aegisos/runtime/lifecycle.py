from enum import Enum

from sqlalchemy.ext.asyncio import AsyncSession

from aegisos.database.models import Agent
from aegisos.database.operations import get_agent
from aegisos.runtime.manager import AgentRuntimeManager, runtime_manager


class AgentStatus(str, Enum):
    CREATED = "created"
    INITIALIZING = "initializing"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"


ALLOWED_TRANSITIONS: dict[AgentStatus, set[AgentStatus]] = {
    AgentStatus.CREATED: {AgentStatus.INITIALIZING},
    AgentStatus.INITIALIZING: {AgentStatus.RUNNING, AgentStatus.STOPPED},
    AgentStatus.RUNNING: {AgentStatus.PAUSED, AgentStatus.STOPPED},
    AgentStatus.PAUSED: {AgentStatus.RUNNING, AgentStatus.STOPPED},
    AgentStatus.STOPPED: set(),
}


class AgentNotFoundError(Exception):
    pass


class InvalidTransitionError(Exception):
    pass


async def _sync_runtime(
    manager: AgentRuntimeManager,
    agent_id: int,
    target: AgentStatus,
) -> None:
    if target == AgentStatus.STOPPED:
        removed = await manager.remove_runtime(agent_id)
        if removed is not None:
            removed.status = target.value
        return

    runtime = manager.get_runtime(agent_id)
    if runtime is not None:
        runtime.status = target.value
        return

    if target in {AgentStatus.INITIALIZING, AgentStatus.RUNNING}:
        try:
            await manager.create_runtime(agent_id, status=target.value)
        except ValueError:
            existing = manager.get_runtime(agent_id)
            if existing is not None:
                existing.status = target.value


async def transition_agent(
    session: AsyncSession,
    agent_id: int,
    target_status: AgentStatus,
    manager: AgentRuntimeManager = runtime_manager,
) -> Agent:
    agent = await get_agent(session, agent_id)
    if agent is None:
        raise AgentNotFoundError(f"Agent {agent_id} not found")

    current_status = AgentStatus(agent.status)
    if target_status not in ALLOWED_TRANSITIONS[current_status]:
        raise InvalidTransitionError(
            f"Cannot transition agent {agent_id} from '{current_status.value}' to '{target_status.value}'"
        )

    agent.status = target_status.value
    await session.commit()
    await session.refresh(agent)
    await _sync_runtime(manager, agent_id, target_status)
    return agent


async def start_agent(
    session: AsyncSession,
    agent_id: int,
    manager: AgentRuntimeManager = runtime_manager,
) -> Agent:
    agent = await get_agent(session, agent_id)
    if agent is None:
        raise AgentNotFoundError(f"Agent {agent_id} not found")

    current_status = AgentStatus(agent.status)
    if current_status == AgentStatus.CREATED:
        await transition_agent(session, agent_id, AgentStatus.INITIALIZING, manager)
    elif current_status != AgentStatus.INITIALIZING:
        raise InvalidTransitionError(
            f"Cannot start agent {agent_id} from '{current_status.value}'"
        )
    return await transition_agent(session, agent_id, AgentStatus.RUNNING, manager)


async def pause_agent(
    session: AsyncSession,
    agent_id: int,
    manager: AgentRuntimeManager = runtime_manager,
) -> Agent:
    return await transition_agent(session, agent_id, AgentStatus.PAUSED, manager)


async def resume_agent(
    session: AsyncSession,
    agent_id: int,
    manager: AgentRuntimeManager = runtime_manager,
) -> Agent:
    agent = await get_agent(session, agent_id)
    if agent is None:
        raise AgentNotFoundError(f"Agent {agent_id} not found")

    if AgentStatus(agent.status) != AgentStatus.PAUSED:
        raise InvalidTransitionError(
            f"Cannot resume agent {agent_id} from '{agent.status}'"
        )
    return await transition_agent(session, agent_id, AgentStatus.RUNNING, manager)


async def stop_agent(
    session: AsyncSession,
    agent_id: int,
    manager: AgentRuntimeManager = runtime_manager,
) -> Agent:
    return await transition_agent(session, agent_id, AgentStatus.STOPPED, manager)
