import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from aegisos import main
from aegisos.database import session as db_session
from aegisos.database.operations import (
    create_agent,
    create_execution,
    get_agent,
    get_execution,
)
from aegisos.database.session import create_db_engine, init_db


def _temp_db_url(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"


def test_init_db_creates_tables(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        try:
            await init_db(test_engine)
            async with test_engine.connect() as conn:
                tables = await conn.run_sync(
                    lambda sync_conn: set(inspect(sync_conn).get_table_names())
                )
            assert {"agents", "executions"} <= tables
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_app_startup_initializes_db_and_health(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_engine = create_db_engine(_temp_db_url(tmp_path))
    monkeypatch.setattr(main, "engine", test_engine)

    async def init_test_db() -> None:
        await init_db(test_engine)

    monkeypatch.setattr(main, "init_db", init_test_db)
    monkeypatch.setattr(db_session, "engine", test_engine)

    with TestClient(main.app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    assert (tmp_path / "test.db").exists()


def test_create_and_get_agent(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                created = await create_agent(
                    session, name="planner", description="Plans tasks"
                )
                fetched = await get_agent(session, created.id)

            assert fetched is not None
            assert fetched.id == created.id
            assert fetched.name == "planner"
            assert fetched.description == "Plans tasks"
            assert fetched.status == "created"
            assert fetched.created_at is not None
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_create_and_get_execution(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                agent = await create_agent(session, name="worker")
                created = await create_execution(
                    session, agent_id=agent.id, task_input="hello"
                )
                fetched = await get_execution(session, created.id)

            assert fetched is not None
            assert fetched.id == created.id
            assert fetched.agent_id == agent.id
            assert fetched.task_input == "hello"
            assert fetched.task_output is None
            assert fetched.status == "queued"
            assert fetched.created_at is not None
            assert fetched.completed_at is None
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_execution_requires_valid_agent(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(_temp_db_url(tmp_path))
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                with pytest.raises(IntegrityError):
                    await create_execution(
                        session, agent_id=999, task_input="orphan task"
                    )
        finally:
            await test_engine.dispose()

    asyncio.run(run())
