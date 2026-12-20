from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from aegisos.config import settings
from aegisos.database.models import Agent, Base, Execution


def create_db_engine(database_url: str) -> AsyncEngine:
    db_engine = create_async_engine(database_url, echo=settings.debug)

    if db_engine.url.get_backend_name() == "sqlite":
        @event.listens_for(db_engine.sync_engine, "connect")
        def _set_sqlite_pragma(dbapi_connection: Any, connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return db_engine


engine = create_db_engine(settings.database_url)
async_session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def init_db(target_engine: AsyncEngine = engine) -> None:
    async with target_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        yield session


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
