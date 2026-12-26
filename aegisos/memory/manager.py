"""Minimal tiered memory coordinator (SQLite recall + ChromaDB archival)."""

import logging
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.config import settings
from aegisos.database.models import Execution, ExecutionStatus
from aegisos.memory.archival import ChromaArchivalStore, EmbeddingClient, OllamaEmbeddingClient

logger = logging.getLogger(__name__)


def _format_execution_memory(execution: Execution) -> str:
    return f"Task: {execution.task_input}\nResult: {execution.task_output}"


class MemoryManager:
    def __init__(
        self,
        embedding_client: EmbeddingClient | None = None,
        archival_store: ChromaArchivalStore | None = None,
        recent_limit: int | None = None,
        semantic_top_k: int | None = None,
        max_combined: int | None = None,
    ) -> None:
        self._embedding_client = embedding_client or OllamaEmbeddingClient()
        self._archival_store = archival_store or ChromaArchivalStore()
        self.recent_limit = (
            settings.memory_recent_limit if recent_limit is None else recent_limit
        )
        self.semantic_top_k = (
            settings.memory_semantic_top_k if semantic_top_k is None else semantic_top_k
        )
        self.max_combined = (
            settings.memory_max_combined if max_combined is None else max_combined
        )

    async def retrieve_memories(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        agent_id: int,
        query: str,
    ) -> list[str]:
        from aegisos.observability.metrics import runtime_metrics

        started = time.monotonic()
        try:
            async with session_factory() as session:
                recent_result = await session.execute(
                    select(Execution)
                    .where(
                        Execution.agent_id == agent_id,
                        Execution.status == ExecutionStatus.COMPLETED.value,
                        Execution.memory_eligible.is_(True),
                        Execution.task_output.is_not(None),
                    )
                    .order_by(Execution.id.desc())
                    .limit(self.recent_limit)
                )
                recent_rows = list(recent_result.scalars().all())

            semantic_ids: list[int] = []
            try:
                vector = await self._embedding_client.embed(query)
                semantic_ids = await self._archival_store.query_similar(
                    agent_id=agent_id,
                    embedding=vector,
                    top_k=self.semantic_top_k,
                    embed_model=self._embedding_client.model,
                )
            except Exception as exc:
                logger.warning("Archival memory unavailable; falling back to SQLite recall: %s", exc)

            semantic_rows: list[Execution] = []
            if semantic_ids:
                async with session_factory() as session:
                    sem_result = await session.execute(
                        select(Execution).where(
                            Execution.id.in_(semantic_ids),
                            Execution.agent_id == agent_id,
                            Execution.status == ExecutionStatus.COMPLETED.value,
                            Execution.memory_eligible.is_(True),
                            Execution.task_output.is_not(None),
                        )
                    )
                    by_id = {row.id: row for row in sem_result.scalars().all()}
                semantic_rows = [by_id[eid] for eid in semantic_ids if eid in by_id]

            seen: set[int] = set()
            combined: list[str] = []
            for row in [*semantic_rows, *recent_rows]:
                if row.id in seen:
                    continue
                seen.add(row.id)
                combined.append(_format_execution_memory(row))
                if len(combined) >= self.max_combined:
                    break
            return combined
        finally:
            runtime_metrics.record_duration("memory_retrieval", time.monotonic() - started)

    async def index_execution(self, execution: Execution) -> bool:
        if (
            execution.status != ExecutionStatus.COMPLETED.value
            or not execution.memory_eligible
            or not execution.task_output
        ):
            return False
        text = _format_execution_memory(execution)
        timestamp = (
            execution.completed_at.isoformat()
            if execution.completed_at is not None
            else execution.created_at.isoformat()
        )
        try:
            vector = await self._embedding_client.embed(text)
            await self._archival_store.upsert_memory(
                agent_id=execution.agent_id,
                execution_id=execution.id,
                embedding=vector,
                timestamp=timestamp,
                embed_model=self._embedding_client.model,
            )
            return True
        except Exception as exc:
            logger.warning(
                "Archival indexing failed for execution %s: %s", execution.id, exc
            )
            return False

    def close(self) -> None:
        close_fn = getattr(self._archival_store, "close", None)
        if callable(close_fn):
            close_fn()
