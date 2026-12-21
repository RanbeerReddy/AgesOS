"""Minimal transactional checkpoint persistence and validation."""

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.database.models import Checkpoint

CHECKPOINT_SCHEMA_VERSION = 1


def validate_checkpoint_state(state: Any) -> dict[str, Any]:
    if not isinstance(state, dict):
        raise ValueError("Checkpoint state must be a JSON object")
    if state.get("schema_version") != CHECKPOINT_SCHEMA_VERSION:
        raise ValueError("Unsupported checkpoint schema version")
    messages = state.get("messages")
    if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
        raise ValueError("Checkpoint messages must be a list of objects")
    iterations = state.get("iterations_completed")
    if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 0:
        raise ValueError("Checkpoint iterations_completed must be a non-negative integer")
    if not isinstance(state.get("last_step"), str):
        raise ValueError("Checkpoint last_step must be a string")
    deadline = state.get("deadline_epoch")
    if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
        raise ValueError("Checkpoint deadline_epoch must be a number")
    pending = state.get("pending_operation")
    if pending is not None:
        if (
            not isinstance(pending, dict)
            or not isinstance(pending.get("operation_id"), str)
            or not isinstance(pending.get("tool_name"), str)
            or not isinstance(pending.get("effect_class"), str)
        ):
            raise ValueError("Checkpoint pending_operation is invalid")
    return state


async def save_checkpoint(
    session_factory: async_sessionmaker[AsyncSession],
    execution_id: int,
    step_number: int,
    state: dict[str, Any],
) -> Checkpoint:
    validated = validate_checkpoint_state(state)
    json.dumps(validated)
    async with session_factory() as session:
        checkpoint = Checkpoint(
            execution_id=execution_id,
            step_number=step_number,
            state=validated,
        )
        session.add(checkpoint)
        try:
            await session.commit()
            await session.refresh(checkpoint)
        except Exception:
            await session.rollback()
            raise
        return checkpoint


async def load_latest_checkpoint(
    session: AsyncSession,
    execution_id: int,
) -> Checkpoint | None:
    result = await session.execute(
        select(Checkpoint)
        .where(Checkpoint.execution_id == execution_id)
        .order_by(Checkpoint.step_number.desc(), Checkpoint.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()
