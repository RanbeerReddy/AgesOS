"""Minimal structured execution event persistence."""

import logging
from enum import Enum
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.database.models import ExecutionEvent

logger = logging.getLogger(__name__)

_REDACTED_KEYS = {
    "api_key",
    "secret",
    "password",
    "token",
    "prompt",
    "messages",
    "reasoning",
    "arguments",
    "memory_content",
    "content",
    "task_input",
    "task_output",
}


class EventType(str, Enum):
    EXECUTION_QUEUED = "EXECUTION_QUEUED"
    EXECUTION_STARTED = "EXECUTION_STARTED"
    MODEL_CALLED = "MODEL_CALLED"
    TOOL_REQUESTED = "TOOL_REQUESTED"
    POLICY_ALLOWED = "POLICY_ALLOWED"
    POLICY_DENIED = "POLICY_DENIED"
    TOOL_COMPLETED = "TOOL_COMPLETED"
    MEMORY_RETRIEVED = "MEMORY_RETRIEVED"
    CHECKPOINT_CREATED = "CHECKPOINT_CREATED"
    RECOVERY_STARTED = "RECOVERY_STARTED"
    EXECUTION_COMPLETED = "EXECUTION_COMPLETED"
    EXECUTION_FAILED = "EXECUTION_FAILED"
    EXECUTION_CANCELLED = "EXECUTION_CANCELLED"


def sanitize_details(details: dict[str, Any] | None) -> dict[str, Any]:
    if not details:
        return {}
    return {
        k: v for k, v in details.items() if k.lower() not in _REDACTED_KEYS
    }


async def record_event(
    session_factory: async_sessionmaker[AsyncSession],
    agent_id: int,
    execution_id: int,
    event_type: EventType,
    details: dict[str, Any] | None = None,
) -> None:
    try:
        async with session_factory() as session:
            session.add(
                ExecutionEvent(
                    agent_id=agent_id,
                    execution_id=execution_id,
                    event_type=event_type.value,
                    details=sanitize_details(details),
                )
            )
            await session.commit()
    except Exception as exc:
        logger.warning(
            "Failed to record event %s for execution %s: %s",
            event_type.value,
            execution_id,
            exc,
        )


async def list_execution_events(
    session: AsyncSession, execution_id: int
) -> list[ExecutionEvent]:
    result = await session.execute(
        select(ExecutionEvent)
        .where(ExecutionEvent.execution_id == execution_id)
        .order_by(ExecutionEvent.timestamp.asc(), ExecutionEvent.id.asc())
    )
    return list(result.scalars().all())
