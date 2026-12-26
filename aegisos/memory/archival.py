"""Ollama embedding client and local persistent ChromaDB retrieval index."""

import asyncio
import re
from typing import Any, Protocol

import httpx

from aegisos.config import settings
from aegisos.runtime.limits import ResourceLimiter, resource_limiter


class EmbeddingError(Exception):
    pass


class ArchivalMemoryError(Exception):
    pass


class EmbeddingClient(Protocol):
    model: str
    async def embed(self, text: str) -> list[float]: ...


def _collection_name(embed_model: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_-]", "_", embed_model)
    return f"aegisos_memory_{safe}"[:63]


class OllamaEmbeddingClient:
    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        limiter: ResourceLimiter | None = None,
    ) -> None:
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.model = model or settings.ollama_embed_model
        self.timeout = settings.ollama_timeout_seconds if timeout is None else timeout
        self._transport = transport
        self._limiter = limiter or resource_limiter

    async def embed(self, text: str) -> list[float]:
        url = f"{self.base_url}/api/embed"
        payload = {"model": self.model, "input": text}
        try:
            async with self._limiter.acquire_llm():
                async with httpx.AsyncClient(
                    timeout=self.timeout, transport=self._transport
                ) as client:
                    response = await client.post(url, json=payload)
                    response.raise_for_status()
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"Ollama embedding request failed: {exc}") from exc

        try:
            data = response.json()
        except ValueError as exc:
            raise EmbeddingError("Invalid Ollama embedding response: invalid JSON") from exc

        embeddings = data.get("embeddings") if isinstance(data, dict) else None
        if (
            not isinstance(embeddings, list)
            or not embeddings
            or not isinstance(embeddings[0], list)
            or not embeddings[0]
            or not all(isinstance(v, (int, float)) for v in embeddings[0])
        ):
            raise EmbeddingError("Invalid Ollama embedding response: missing vector")
        return [float(v) for v in embeddings[0]]


class ChromaArchivalStore:
    def __init__(self, persist_dir: str | None = None) -> None:
        self.persist_dir = persist_dir or settings.chroma_persist_dir
        self._client: Any = None

    def _get_collection(self, embed_model: str) -> Any:
        if self._client is None:
            import chromadb

            self._client = chromadb.PersistentClient(path=self.persist_dir)
        return self._client.get_or_create_collection(name=_collection_name(embed_model))

    def close(self) -> None:
        client = self._client
        self._client = None
        if client is None:
            return
        system = getattr(client, "_system", None)
        if system is not None:
            stop = getattr(system, "stop", None)
            if callable(stop):
                try:
                    stop()
                except Exception:
                    pass
        clear_cache = getattr(client, "clear_system_cache", None)
        if callable(clear_cache):
            try:
                clear_cache()
            except Exception:
                pass

    def _upsert_sync(
        self,
        agent_id: int,
        execution_id: int,
        embedding: list[float],
        timestamp: str,
        embed_model: str,
    ) -> None:
        collection = self._get_collection(embed_model)
        collection.upsert(
            ids=[f"exec:{execution_id}"],
            embeddings=[embedding],
            metadatas=[
                {
                    "agent_id": agent_id,
                    "execution_id": execution_id,
                    "timestamp": timestamp,
                    "embed_model": embed_model,
                }
            ],
        )

    async def upsert_memory(
        self,
        agent_id: int,
        execution_id: int,
        embedding: list[float],
        timestamp: str,
        embed_model: str,
        document: str | None = None,
    ) -> None:
        try:
            await asyncio.to_thread(
                self._upsert_sync,
                agent_id,
                execution_id,
                embedding,
                timestamp,
                embed_model,
            )
        except Exception as exc:
            raise ArchivalMemoryError(f"ChromaDB upsert failed: {exc}") from exc

    def _query_sync(
        self,
        agent_id: int,
        embedding: list[float],
        top_k: int,
        embed_model: str,
    ) -> list[int]:
        collection = self._get_collection(embed_model)
        if collection.count() == 0:
            return []
        result = collection.query(
            query_embeddings=[embedding],
            n_results=min(top_k, collection.count()),
            where={"$and": [{"agent_id": agent_id}, {"embed_model": embed_model}]},
        )
        metadatas = (result.get("metadatas") or [[]])[0]
        ids: list[int] = []
        for meta in metadatas:
            if (
                isinstance(meta, dict)
                and meta.get("agent_id") == agent_id
                and meta.get("embed_model") == embed_model
                and isinstance(meta.get("execution_id"), int)
            ):
                ids.append(meta["execution_id"])
        return ids

    async def query_similar(
        self,
        agent_id: int,
        embedding: list[float],
        top_k: int,
        embed_model: str,
    ) -> list[int]:
        try:
            return await asyncio.to_thread(
                self._query_sync, agent_id, embedding, top_k, embed_model
            )
        except Exception as exc:
            raise ArchivalMemoryError(f"ChromaDB query failed: {exc}") from exc
