"""Async CRUD database operations for agents and executions."""

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from aegisos.database.models import Agent, AgentPermission, AuditLog, Checkpoint, Execution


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


async def delete_agent(session: AsyncSession, agent_id: int) -> bool:
    """Delete an agent and its dependent executions and checkpoints."""
    agent = await get_agent(session, agent_id)
    if agent is None:
        return False

    exec_ids_stmt = select(Execution.id).where(Execution.agent_id == agent_id)
    await session.execute(
        delete(Checkpoint).where(Checkpoint.execution_id.in_(exec_ids_stmt))
    )
    await session.execute(delete(Execution).where(Execution.agent_id == agent_id))
    await session.delete(agent)
    await session.commit()
    return True


async def create_execution(
    session: AsyncSession,
    agent_id: int,
    task_input: str,
    task_output: str | None = None,
    memory_eligible: bool = False,
) -> Execution:
    execution = Execution(
        agent_id=agent_id,
        task_input=task_input,
        task_output=task_output,
        memory_eligible=memory_eligible,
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


async def list_executions_paginated(
    session: AsyncSession,
    limit: int = 50,
    offset: int = 0,
    agent_id: int | None = None,
    status: str | None = None,
) -> tuple[list[Execution], int]:
    from sqlalchemy import func

    filters = []
    if agent_id is not None:
        filters.append(Execution.agent_id == agent_id)
    if status is not None:
        filters.append(Execution.status == status)

    count_stmt = select(func.count(Execution.id))
    stmt = select(Execution).order_by(Execution.id.desc()).limit(limit).offset(offset)
    if filters:
        count_stmt = count_stmt.where(*filters)
        stmt = stmt.where(*filters)

    total = int((await session.execute(count_stmt)).scalar_one())
    items = list((await session.execute(stmt)).scalars().all())
    return items, total


async def list_audit_logs_paginated(
    session: AsyncSession,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AuditLog], int]:
    from sqlalchemy import func

    total = int((await session.execute(select(func.count(AuditLog.id)))).scalar_one())
    result = await session.execute(
        select(AuditLog).order_by(AuditLog.id.desc()).limit(limit).offset(offset)
    )
    return list(result.scalars().all()), total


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


async def upsert_agent_permissions(
    session: AsyncSession,
    agent_id: int,
    permissions: dict[str, str],
) -> None:
    existing_rows = (
        await session.execute(
            select(AgentPermission).where(AgentPermission.agent_id == agent_id)
        )
    ).scalars().all()
    by_tool = {row.tool_name: row for row in existing_rows}
    for tool_name, decision in permissions.items():
        if tool_name in by_tool:
            by_tool[tool_name].decision = decision
        else:
            session.add(
                AgentPermission(agent_id=agent_id, tool_name=tool_name, decision=decision)
            )
    await session.commit()


async def list_all_agent_permissions(session: AsyncSession) -> list[AgentPermission]:
    result = await session.execute(select(AgentPermission))
    return list(result.scalars().all())
