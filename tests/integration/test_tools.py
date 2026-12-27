import asyncio
import copy
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker

from aegisos.database.models import ExecutionStatus
from aegisos.database.operations import create_agent, get_execution
from aegisos.database.session import create_db_engine, init_db
from aegisos.llm.provider import LLMResponse, ToolCall
from aegisos.runtime.execution import ExecutionHandler
from aegisos.runtime.lifecycle import start_agent
from aegisos.runtime.manager import AgentRuntimeManager
from aegisos.runtime.react import ReActExecutor
from aegisos.security.policy import ExecutionContext, PolicyEngine
from aegisos.tools.builtin import calculator_tool, create_default_registry
from aegisos.tools.registry import EffectClass, RiskLevel, ToolRegistry


class FakeLLMProvider:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[list[dict[str, Any]], list[dict[str, Any]] | None]] = []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self.calls.append((copy.deepcopy(messages), copy.deepcopy(tools)))
        return self._responses.pop(0)


def test_registry_register_get_duplicate_and_unknown(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        try:
            await init_db(test_engine)
            registry = ToolRegistry(audit_session_factory=session_factory)
            registry.register(calculator_tool)

            tool = registry.get("calculator")
            assert tool.risk_level == RiskLevel.READ
            assert tool.effect_class == EffectClass.PURE

            with pytest.raises(ValueError, match="already registered"):
                registry.register(calculator_tool)

            with pytest.raises(KeyError, match="Unknown tool"):
                registry.get("missing")

            with pytest.raises(KeyError, match="Unknown tool"):
                await registry.execute_tool(
                    "missing", {}, ExecutionContext(agent_id=1, execution_id=1)
                )
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_tool_schema_and_argument_validation(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        try:
            await init_db(test_engine)
            registry = create_default_registry(audit_session_factory=session_factory)
            schemas = registry.list_tools()
            names = [s["function"]["name"] for s in schemas]
            assert names == ["calculator", "execute_python"]
            params = schemas[0]["function"]["parameters"]
            assert set(params["required"]) == {"operation", "a", "b"}

            ctx = ExecutionContext(agent_id=1, execution_id=1)
            with pytest.raises(ValidationError):
                await registry.execute_tool(
                    "calculator", {"operation": "power", "a": 2, "b": 3}, ctx
                )
            with pytest.raises(ValidationError):
                await registry.execute_tool(
                    "calculator", {"operation": "add", "a": 1}, ctx
                )
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_calculator_operations_and_division_by_zero(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        try:
            await init_db(test_engine)
            registry = create_default_registry(
                policy_engine=PolicyEngine({"1": {"calculator": "ALLOW"}}),
                audit_session_factory=session_factory,
            )
            ctx = ExecutionContext(agent_id=1, execution_id=1)
            assert (
                await registry.execute_tool(
                    "calculator", {"operation": "add", "a": 2, "b": 3}, ctx
                )
                == "5"
            )
            assert (
                await registry.execute_tool(
                    "calculator", {"operation": "subtract", "a": 10, "b": 4}, ctx
                )
                == "6"
            )
            assert (
                await registry.execute_tool(
                    "calculator", {"operation": "multiply", "a": 12, "b": 5}, ctx
                )
                == "60"
            )
            assert (
                await registry.execute_tool(
                    "calculator", {"operation": "divide", "a": 5, "b": 2}, ctx
                )
                == "2.5"
            )
            with pytest.raises(ValueError, match="Division by zero"):
                await registry.execute_tool(
                    "calculator", {"operation": "divide", "a": 10, "b": 0}, ctx
                )
            with pytest.raises(ValidationError, match="finite"):
                await registry.execute_tool(
                    "calculator",
                    {"operation": "add", "a": float("inf"), "b": 1},
                    ctx,
                )
            with pytest.raises(ValueError, match="result must be finite"):
                await registry.execute_tool(
                    "calculator",
                    {"operation": "multiply", "a": 1e308, "b": 1e308},
                    ctx,
                )
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_react_calculator_end_to_end_persistence(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        manager = AgentRuntimeManager()
        provider = FakeLLMProvider(
            [
                LLMResponse(
                    tool_call=ToolCall(
                        name="calculator",
                        arguments={"operation": "multiply", "a": 12, "b": 5},
                    )
                ),
                LLMResponse(content="The result is 60."),
            ]
        )

        try:
            await init_db(test_engine)
            async with session_factory() as session:
                agent = await create_agent(session, name="math-agent")
                await start_agent(session, agent.id, manager)

                registry = create_default_registry(
                    policy_engine=PolicyEngine({str(agent.id): {"calculator": "ALLOW"}}),
                    audit_session_factory=session_factory,
                )
                handler = ExecutionHandler(
                    ReActExecutor(provider=provider, tool_executor=registry)
                )
                execution = await handler.execute(
                    session, agent.id, "Calculate 12 multiplied by 5."
                )
                persisted = await get_execution(session, execution.id)

            assert persisted is not None
            assert persisted.status == ExecutionStatus.COMPLETED.value
            assert persisted.task_output == "The result is 60."
            assert persisted.completed_at is not None

            assert len(provider.calls) == 2
            first_tools = provider.calls[0][1]
            assert first_tools is not None
            assert first_tools[0]["function"]["name"] == "calculator"
            assert provider.calls[1][0][-1] == {"role": "tool", "content": "60"}
        finally:
            await test_engine.dispose()

    asyncio.run(run())
