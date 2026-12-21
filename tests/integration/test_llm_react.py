import asyncio
import copy
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from aegisos.database.models import ExecutionStatus
from aegisos.database.operations import create_agent, get_execution
from aegisos.database.session import create_db_engine, init_db
from aegisos.llm.provider import (
    LLMProviderError,
    LLMResponse,
    OllamaProvider,
    ToolCall,
)
from aegisos.runtime.execution import ExecutionHandler
from aegisos.runtime.lifecycle import start_agent
from aegisos.runtime.manager import AgentRuntimeManager
from aegisos.runtime.react import ReActExecutor
from aegisos.security.policy import ExecutionContext


class FakeLLMProvider:
    def __init__(self, responses: list[LLMResponse], delay: float = 0.0) -> None:
        self._responses = list(responses)
        self._delay = delay
        self.calls: list[list[dict[str, Any]]] = []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self.calls.append(copy.deepcopy(messages))
        if self._delay:
            await asyncio.sleep(self._delay)
        return self._responses.pop(0)


class ErrorLLMProvider:
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        raise LLMProviderError("provider unavailable")


class FakeToolExecutor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def list_tools(self, agent_id: int | None = None) -> list[dict[str, Any]]:
        return []

    async def execute_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        context: ExecutionContext,
        before_execute: Any = None,
    ) -> str:
        self.calls.append((name, arguments))
        return f"result({name}:{arguments.get('x')})"


def test_ollama_text_and_tool_call_responses() -> None:
    async def run() -> None:
        captured: dict[str, Any] = {}

        def text_handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = json.loads(request.content)
            return httpx.Response(200, json={"message": {"content": "hello world"}})

        provider = OllamaProvider(
            base_url="http://ollama.local:11434/",
            model="test-model",
            timeout=5.0,
            transport=httpx.MockTransport(text_handler),
        )
        res = await provider.chat([{"role": "user", "content": "hi"}])
        assert res == LLMResponse(content="hello world", tool_call=None)
        assert captured["url"] == "http://ollama.local:11434/api/chat"
        assert captured["body"]["model"] == "test-model"
        assert captured["body"]["stream"] is False

        def tool_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {"function": {"name": "calc", "arguments": '{"x": 2}'}}
                        ],
                    }
                },
            )

        tool_provider = OllamaProvider(
            base_url="http://ollama.local:11434",
            model="test-model",
            transport=httpx.MockTransport(tool_handler),
        )
        tool_res = await tool_provider.chat([{"role": "user", "content": "compute"}])
        assert tool_res.tool_call == ToolCall(name="calc", arguments={"x": 2})

    asyncio.run(run())


def test_ollama_connection_and_invalid_responses() -> None:
    async def run() -> None:
        def fail_connect(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        p_conn = OllamaProvider(transport=httpx.MockTransport(fail_connect))
        with pytest.raises(LLMProviderError, match="Ollama request failed"):
            await p_conn.chat([{"role": "user", "content": "hi"}])

        p_http = OllamaProvider(
            transport=httpx.MockTransport(lambda r: httpx.Response(500))
        )
        with pytest.raises(LLMProviderError, match="Ollama request failed"):
            await p_http.chat([{"role": "user", "content": "hi"}])

        p_json = OllamaProvider(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"{bad"))
        )
        with pytest.raises(LLMProviderError, match="invalid JSON"):
            await p_json.chat([{"role": "user", "content": "hi"}])

        p_msg = OllamaProvider(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))
        )
        with pytest.raises(LLMProviderError, match="missing message"):
            await p_msg.chat([{"role": "user", "content": "hi"}])

        p_content = OllamaProvider(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"message": {}})
            )
        )
        with pytest.raises(LLMProviderError, match="missing text content"):
            await p_content.chat([{"role": "user", "content": "hi"}])

    asyncio.run(run())


def test_react_multi_iteration_and_final_response() -> None:
    async def run() -> None:
        provider = FakeLLMProvider(
            [
                LLMResponse(tool_call=ToolCall(name="step1", arguments={"x": 1})),
                LLMResponse(tool_call=ToolCall(name="step2", arguments={"x": 2})),
                LLMResponse(content="final answer"),
            ]
        )
        tools = FakeToolExecutor()
        executor = ReActExecutor(provider=provider, tool_executor=tools, max_iterations=5)

        output = await executor.execute(agent_id=1, task_input="do work", execution_id=1)
        assert output == "final answer"
        assert tools.calls == [("step1", {"x": 1}), ("step2", {"x": 2})]
        assert len(provider.calls) == 3
        assert provider.calls[1][-1] == {"role": "tool", "content": "result(step1:1)"}
        assert provider.calls[2][-1] == {"role": "tool", "content": "result(step2:2)"}

    asyncio.run(run())


def test_react_tool_without_executor_raises() -> None:
    async def run() -> None:
        provider = FakeLLMProvider(
            [LLMResponse(tool_call=ToolCall(name="calc", arguments={}))]
        )
        executor = ReActExecutor(provider=provider, tool_executor=None, max_iterations=3)
        with pytest.raises(RuntimeError, match="no tool executor"):
            await executor.execute(agent_id=1, task_input="use tool", execution_id=1)

    asyncio.run(run())


def test_react_max_iterations_and_timeout_recorded_as_failed(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        manager = AgentRuntimeManager()
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                agent = await create_agent(session, name="react-agent")
                await start_agent(session, agent.id, manager)

                # Max iterations
                loop_provider = FakeLLMProvider(
                    [
                        LLMResponse(tool_call=ToolCall(name="t", arguments={"x": 1})),
                        LLMResponse(tool_call=ToolCall(name="t", arguments={"x": 2})),
                    ]
                )
                iter_handler = ExecutionHandler(
                    ReActExecutor(
                        provider=loop_provider,
                        tool_executor=FakeToolExecutor(),
                        max_iterations=2,
                    )
                )
                iter_exec = await iter_handler.execute(session, agent.id, "loop")
                assert iter_exec.status == ExecutionStatus.FAILED.value
                assert "maximum reasoning iterations" in (iter_exec.task_output or "")
                assert iter_exec.completed_at is not None

                # Timeout
                slow_provider = FakeLLMProvider(
                    [LLMResponse(content="too late")], delay=0.2
                )
                timeout_handler = ExecutionHandler(
                    ReActExecutor(provider=slow_provider, max_duration=0.05)
                )
                timeout_exec = await timeout_handler.execute(session, agent.id, "slow")
                assert timeout_exec.status == ExecutionStatus.FAILED.value
                assert "timed out" in (timeout_exec.task_output or "")
                assert timeout_exec.completed_at is not None

                # Provider error
                err_handler = ExecutionHandler(ReActExecutor(provider=ErrorLLMProvider()))
                err_exec = await err_handler.execute(session, agent.id, "broken")
                assert err_exec.status == ExecutionStatus.FAILED.value
                assert err_exec.task_output == "provider unavailable"
                assert err_exec.completed_at is not None

                # Successful full integration
                ok_provider = FakeLLMProvider(
                    [
                        LLMResponse(tool_call=ToolCall(name="lookup", arguments={"x": 9})),
                        LLMResponse(content="done: result(lookup:9)"),
                    ]
                )
                ok_handler = ExecutionHandler(
                    ReActExecutor(
                        provider=ok_provider, tool_executor=FakeToolExecutor()
                    )
                )
                ok_exec = await ok_handler.execute(session, agent.id, "solve")
                persisted = await get_execution(session, ok_exec.id)
                assert persisted is not None
                assert persisted.status == ExecutionStatus.COMPLETED.value
                assert persisted.task_output == "done: result(lookup:9)"
                assert persisted.completed_at is not None
        finally:
            await test_engine.dispose()

    asyncio.run(run())
