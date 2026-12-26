import asyncio
import copy
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from aegisos.checkpoint.manager import load_latest_checkpoint, save_checkpoint
from aegisos.database.models import ExecutionStatus
from aegisos.database.operations import create_agent, create_execution
from aegisos.database.session import create_db_engine, init_db
from aegisos.llm.provider import LLMResponse, ToolCall
from aegisos.memory.archival import (
    ChromaArchivalStore,
    EmbeddingError,
    OllamaEmbeddingClient,
)
from aegisos.memory.context import ContextBudgetError, assemble_context
from aegisos.memory.manager import MemoryManager
from aegisos.recovery.engine import RecoveryEngine
from aegisos.runtime.execution import ExecutionHandler
from aegisos.runtime.lifecycle import start_agent
from aegisos.runtime.manager import AgentRuntimeManager
from aegisos.runtime.react import ReActExecutor


class FakeEmbedder:
    model = "fake-embed-v1"

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[str] = []

    async def embed(self, text: str) -> list[float]:
        self.calls.append(text)
        if self.fail:
            raise EmbeddingError("embed down")
        lower = text.lower()
        return [
            1.0 if "database" in lower or "sqlite" in lower else 0.0,
            1.0 if "weather" in lower else 0.0,
            0.1,
        ]


class FakeLLMProvider:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, Any]]] = []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self.calls.append(copy.deepcopy(messages))
        return self._responses.pop(0)


class BrokenArchivalStore:
    async def upsert_memory(self, **kwargs: Any) -> None:
        raise RuntimeError("chroma down")

    async def query_similar(self, **kwargs: Any) -> list[int]:
        raise RuntimeError("chroma down")


def test_ollama_embedding_client_success_and_errors() -> None:
    async def run() -> None:
        captured: dict[str, Any] = {}

        def ok_handler(req: httpx.Request) -> httpx.Response:
            captured["url"] = str(req.url)
            captured["body"] = json.loads(req.content)
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2, 0.3]]})

        client = OllamaEmbeddingClient(
            base_url="http://ollama.local:11434/",
            model="nomic-embed-text",
            transport=httpx.MockTransport(ok_handler),
        )
        vec = await client.embed("hello")
        assert vec == [0.1, 0.2, 0.3]
        assert captured["url"] == "http://ollama.local:11434/api/embed"
        assert captured["body"] == {"model": "nomic-embed-text", "input": "hello"}

        bad_client = OllamaEmbeddingClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))
        )
        with pytest.raises(EmbeddingError):
            await bad_client.embed("hello")

    asyncio.run(run())


def test_context_budget_preserves_system_task_and_tool_pairs() -> None:
    sys_msg = {"role": "system", "content": "You are concise."}
    task_msg = {"role": "user", "content": "Do the task."}
    old_turn = {"role": "user", "content": "old " * 100}
    tool_call_msg = {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "calc", "arguments": {"x": 1}}}],
    }
    tool_obs_msg = {"role": "tool", "content": "42"}

    assembled = assemble_context(
        [sys_msg, task_msg, old_turn, tool_call_msg, tool_obs_msg],
        memories=["mem1 " * 40, "mem2 " * 40],
        max_tokens=180,
        reserved_output_tokens=20,
        memory_budget_tokens=100,
    )
    assert assembled[0] == sys_msg
    assert task_msg in assembled
    assert old_turn not in assembled
    assert tool_call_msg in assembled and tool_obs_msg in assembled
    assert assembled.index(tool_call_msg) + 1 == assembled.index(tool_obs_msg)
    # Memories never inserted as system role
    assert all(m["role"] != "system" for m in assembled[1:])

    with pytest.raises(ContextBudgetError):
        assemble_context(
            [sys_msg, {"role": "user", "content": "x" * 1000}],
            max_tokens=50,
            reserved_output_tokens=10,
        )


def test_cross_session_recall_and_agent_isolation(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'mem.db'}"
    chroma_dir = str(tmp_path / "chroma")

    async def run() -> None:
        # Session 1: Agent A learns project database is SQLite
        eng1 = create_db_engine(db_url)
        sf1 = async_sessionmaker(eng1, expire_on_commit=False)
        mgr1 = AgentRuntimeManager()
        mem1 = MemoryManager(
            embedding_client=FakeEmbedder(),
            archival_store=ChromaArchivalStore(chroma_dir),
        )
        try:
            await init_db(eng1)
            async with sf1() as session:
                agent_a = await create_agent(session, name="agent-a")
                agent_b = await create_agent(session, name="agent-b")
                await start_agent(session, agent_a.id, mgr1)
                await start_agent(session, agent_b.id, mgr1)
                agent_a_id, agent_b_id = agent_a.id, agent_b.id

                # Non-completed executions must be excluded from recall
                failed_ex = await create_execution(session, agent_a_id, "secret fail")
                failed_ex.status = ExecutionStatus.FAILED.value
                failed_ex.task_output = "do not recall"
                await session.commit()

                provider1 = FakeLLMProvider(
                    [LLMResponse(content="Noted: the project database is SQLite.")]
                )
                handler1 = ExecutionHandler(
                    ReActExecutor(
                        provider=provider1,
                        checkpoint_session_factory=sf1,
                        memory_manager=mem1,
                    ),
                    session_factory=sf1,
                    memory_manager=mem1,
                )
                ex1 = await handler1.execute(
                    session,
                    agent_a_id,
                    "Remember that the project database is SQLite.",
                    memory_eligible=True,
                )
                assert ex1.status == ExecutionStatus.COMPLETED.value
                # Re-indexing same execution is idempotent (upsert)
                assert await mem1.index_execution(ex1) is True
                assert await mem1.index_execution(ex1) is True
        finally:
            await eng1.dispose()

        # Session 2: Recreate runtime against same SQLite + ChromaDB storage
        eng2 = create_db_engine(db_url)
        sf2 = async_sessionmaker(eng2, expire_on_commit=False)
        mem2 = MemoryManager(
            embedding_client=FakeEmbedder(),
            archival_store=ChromaArchivalStore(chroma_dir),
        )
        try:
            # Agent A retrieves its own historical memory
            provider_a = FakeLLMProvider([LLMResponse(content="SQLite")])
            async with sf2() as session:
                await ExecutionHandler(
                    ReActExecutor(
                        provider=provider_a,
                        checkpoint_session_factory=sf2,
                        memory_manager=mem2,
                    ),
                    session_factory=sf2,
                    memory_manager=mem2,
                ).execute(session, agent_a_id, "Which database does the project use?")
            a_messages = provider_a.calls[0]
            assert any(
                m["role"] == "user" and "SQLite" in m["content"] and "untrusted" in m["content"]
                for m in a_messages
            )
            assert all("do not recall" not in m["content"] for m in a_messages)
            assert all(m["role"] != "system" for m in a_messages)

            # Agent B does NOT see Agent A's private memory
            provider_b = FakeLLMProvider([LLMResponse(content="unknown")])
            async with sf2() as session:
                await ExecutionHandler(
                    ReActExecutor(
                        provider=provider_b,
                        checkpoint_session_factory=sf2,
                        memory_manager=mem2,
                    ),
                    session_factory=sf2,
                    memory_manager=mem2,
                ).execute(session, agent_b_id, "Which database does the project use?")
            b_messages = provider_b.calls[0]
            assert all("SQLite" not in m["content"] for m in b_messages)
        finally:
            await eng2.dispose()

    asyncio.run(run())


def test_fallbacks_session_lifetime_and_recovery_compatibility(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'fallback.db'}"

    async def run() -> None:
        eng = create_db_engine(db_url)
        sf = async_sessionmaker(eng, expire_on_commit=False)
        mgr = AgentRuntimeManager()
        try:
            await init_db(eng)
            async with sf() as session:
                agent = await create_agent(session, name="fb-agent")
                await start_agent(session, agent.id, mgr)
                ex_prev = await create_execution(
                    session, agent.id, "prev fact", memory_eligible=True
                )
                ex_prev.status = ExecutionStatus.COMPLETED.value
                ex_prev.task_output = "alpha"
                await session.commit()
                agent_id = agent.id

            # Embedding failure -> falls back to SQLite recall
            embed_fail_mem = MemoryManager(
                embedding_client=FakeEmbedder(fail=True),
                archival_store=ChromaArchivalStore(str(tmp_path / "c1")),
            )
            recalled = await embed_fail_mem.retrieve_memories(sf, agent_id, "alpha")
            assert len(recalled) == 1 and "alpha" in recalled[0]

            # ChromaDB failure -> falls back to SQLite recall and indexing never fails execution
            chroma_fail_mem = MemoryManager(
                embedding_client=FakeEmbedder(),
                archival_store=BrokenArchivalStore(),  # type: ignore[arg-type]
            )
            assert len(await chroma_fail_mem.retrieve_memories(sf, agent_id, "alpha")) == 1

            # Verify no DB transaction is held open during executor.execute()
            in_tx_during_exec: list[bool] = []
            async with sf() as outer_session:

                class _CheckSessionExecutor:
                    async def execute(
                        self, agent_id: int, task_input: str, execution_id: int
                    ) -> str:
                        in_tx_during_exec.append(outer_session.in_transaction())
                        return "ok"

                res = await ExecutionHandler(
                    _CheckSessionExecutor(),
                    session_factory=sf,
                    memory_manager=chroma_fail_mem,
                ).execute(outer_session, agent_id, "check tx", memory_eligible=True)
            assert in_tx_during_exec == [False]
            assert res.status == ExecutionStatus.COMPLETED.value

            # Recovery does NOT inject newly retrieved memories into checkpointed conversation
            async with sf() as session:
                rec_ex = await create_execution(session, agent_id, "resume me")
                rec_ex.status = ExecutionStatus.RUNNING.value
                await session.commit()
                rec_ex_id = rec_ex.id
            await save_checkpoint(
                sf,
                rec_ex_id,
                0,
                {
                    "schema_version": 1,
                    "messages": [{"role": "user", "content": "original task"}],
                    "iterations_completed": 0,
                    "last_step": "initialized",
                    "deadline_epoch": 9999999999.0,
                    "last_tool_call": None,
                    "pending_operation": None,
                },
            )
            rec_provider = FakeLLMProvider([LLMResponse(content="done")])
            rec_res, _ = await RecoveryEngine().recover(
                sf,
                rec_ex_id,
                ReActExecutor(
                    provider=rec_provider,
                    checkpoint_session_factory=sf,
                    memory_manager=embed_fail_mem,
                ),
            )
            assert rec_res.status == ExecutionStatus.COMPLETED.value
            assert rec_provider.calls[0] == [{"role": "user", "content": "original task"}]
            async with sf() as session:
                assert await load_latest_checkpoint(session, rec_ex_id) is not None
        finally:
            await eng.dispose()

    asyncio.run(run())
