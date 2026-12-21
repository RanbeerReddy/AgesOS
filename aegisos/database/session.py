"""Async database engine, session factory, and schema initialization."""

from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from aegisos.config import settings
from aegisos.database.models import Base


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
