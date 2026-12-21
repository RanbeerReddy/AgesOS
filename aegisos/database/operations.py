"""Async CRUD database operations for agents and executions."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aegisos.database.models import Agent, AuditLog, Execution


async def create_agent(
    session: AsyncSession,
    name: str,
    description: str | None = None,
) -> Agent:
    agent = Agent(name=name, description=description)
    session.add(agent)
    await session.commit()
    await session.refresh(agent)
    return agent


async def get_agent(session: AsyncSession, agent_id: int) -> Agent | None:
    result = await session.execute(select(Agent).where(Agent.id == agent_id))
    return result.scalar_one_or_none()


async def list_agents(session: AsyncSession) -> list[Agent]:
    result = await session.execute(select(Agent).order_by(Agent.id))
    return list(result.scalars().all())


async def create_execution(
    session: AsyncSession,
    agent_id: int,
    task_input: str,
    task_output: str | None = None,
) -> Execution:
    execution = Execution(
        agent_id=agent_id,
        task_input=task_input,
        task_output=task_output,
    )
    session.add(execution)
    await session.commit()
    await session.refresh(execution)
    return execution


async def get_execution(session: AsyncSession, execution_id: int) -> Execution | None:
    result = await session.execute(
        select(Execution).where(Execution.id == execution_id)
    )
    return result.scalar_one_or_none()


async def list_executions_by_agent(
    session: AsyncSession, agent_id: int
) -> list[Execution]:
    result = await session.execute(
        select(Execution)
        .where(Execution.agent_id == agent_id)
        .order_by(Execution.id)
    )
    return list(result.scalars().all())


async def create_audit_log(
    session: AsyncSession,
    agent_id: int,
    execution_id: int,
    tool_name: str,
    decision: str,
    reason: str,
) -> AuditLog:
    entry = AuditLog(
        agent_id=agent_id,
        execution_id=execution_id,
        tool_name=tool_name,
        decision=decision,
        reason=reason,
    )
    session.add(entry)
    await session.commit()
    await session.refresh(entry)
    return entry
