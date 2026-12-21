import asyncio
import copy
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from aegisos.database.models import AuditLog, ExecutionStatus
from aegisos.database.operations import create_agent, get_execution
from aegisos.database.session import create_db_engine, init_db
from aegisos.llm.provider import LLMResponse, ToolCall
from aegisos.runtime.execution import ExecutionHandler
from aegisos.runtime.lifecycle import start_agent
from aegisos.runtime.manager import AgentRuntimeManager
from aegisos.runtime.react import ReActExecutor
from aegisos.security.policy import (
    ApprovalRequest,
    AuditPersistenceError,
    ExecutionContext,
    PermissionDeniedError,
    PolicyEngine,
)
from aegisos.tools.registry import EffectClass, RiskLevel, ToolDefinition, ToolRegistry


class SpyArgs(BaseModel):
    x: int = 1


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


def _make_spy_tool(events: list[str], name: str = "calculator") -> ToolDefinition:
    def handler(args: SpyArgs) -> str:
        events.append("handler")
        return str(args.x * 2)

    return ToolDefinition(
        name=name,
        description="Spy tool",
        args_schema=SpyArgs,
        handler=handler,
        risk_level=RiskLevel.READ,
        effect_class=EffectClass.PURE,
    )


def test_policy_allow_deny_default_and_per_agent(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        events: list[str] = []
        policy = PolicyEngine(
            {
                "1": {"calculator": "ALLOW"},
                "2": {"calculator": "DENY"},
                "3": {"calculator": "INVALID"},
            }
        )
        registry = ToolRegistry(policy_engine=policy, audit_session_factory=session_factory)
        registry.register(_make_spy_tool(events))
        try:
            await init_db(test_engine)

            assert (
                await registry.execute_tool(
                    "calculator", {"x": 5}, ExecutionContext(agent_id=1, execution_id=10)
                )
                == "10"
            )
            assert events == ["handler"]

            events.clear()
            with pytest.raises(PermissionDeniedError):
                await registry.execute_tool(
                    "calculator", {"x": 5}, ExecutionContext(agent_id=2, execution_id=11)
                )
            with pytest.raises(PermissionDeniedError):
                await registry.execute_tool(
                    "calculator", {"x": 5}, ExecutionContext(agent_id=3, execution_id=12)
                )
            with pytest.raises(PermissionDeniedError):
                await registry.execute_tool(
                    "calculator", {"x": 5}, ExecutionContext(agent_id=99, execution_id=13)
                )
            with pytest.raises(KeyError):
                await registry.execute_tool(
                    "unknown", {}, ExecutionContext(agent_id=1, execution_id=14)
                )
            assert events == []

            async with session_factory() as session:
                logs = list(
                    (await session.execute(select(AuditLog).order_by(AuditLog.id)))
                    .scalars()
                    .all()
                )
            assert [(log.agent_id, log.decision) for log in logs] == [
                (1, "ALLOW"),
                (2, "DENY"),
                (3, "DENY"),
                (99, "DENY"),
                (1, "DENY"),
            ]
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_ask_approval_rejection_and_missing_callback(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        events: list[str] = []
        policy = PolicyEngine({"3": {"calculator": "ASK"}})
        ctx = ExecutionContext(agent_id=3, execution_id=20)
        try:
            await init_db(test_engine)

            # Missing callback -> DENY
            no_cb = ToolRegistry(policy_engine=policy, audit_session_factory=session_factory)
            no_cb.register(_make_spy_tool(events))
            with pytest.raises(PermissionDeniedError):
                await no_cb.execute_tool("calculator", {"x": 4}, ctx)
            assert events == []

            # Rejected -> DENY
            async def reject(req: ApprovalRequest) -> bool:
                return False

            rej = ToolRegistry(
                policy_engine=policy,
                approval_callback=reject,
                audit_session_factory=session_factory,
            )
            rej.register(_make_spy_tool(events))
            with pytest.raises(PermissionDeniedError):
                await rej.execute_tool("calculator", {"x": 4}, ctx)
            assert events == []

            # Approved -> ALLOW
            seen: list[ApprovalRequest] = []

            async def approve(req: ApprovalRequest) -> bool:
                seen.append(req)
                return True

            app = ToolRegistry(
                policy_engine=policy,
                approval_callback=approve,
                audit_session_factory=session_factory,
            )
            app.register(_make_spy_tool(events))
            assert await app.execute_tool("calculator", {"x": 4}, ctx) == "8"
            assert events == ["handler"]
            assert len(seen) == 1 and seen[0].tool_name == "calculator"

            async with session_factory() as session:
                logs = list(
                    (await session.execute(select(AuditLog).order_by(AuditLog.id)))
                    .scalars()
                    .all()
                )
            assert [log.decision for log in logs] == ["DENY", "DENY", "ALLOW"]
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_audit_committed_before_handler_and_failure_blocks_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        events: list[str] = []
        policy = PolicyEngine({"1": {"calculator": "ALLOW"}})
        ctx = ExecutionContext(agent_id=1, execution_id=30)
        try:
            await init_db(test_engine)

            from aegisos.tools import registry as reg_module

            orig_create = reg_module.create_audit_log

            async def tracked_create(*args: Any, **kwargs: Any) -> AuditLog:
                entry = await orig_create(*args, **kwargs)
                events.append("audit_committed")
                return entry

            monkeypatch.setattr(reg_module, "create_audit_log", tracked_create)
            registry = ToolRegistry(
                policy_engine=policy, audit_session_factory=session_factory
            )
            registry.register(_make_spy_tool(events))
            await registry.execute_tool("calculator", {"x": 3}, ctx)
            assert events == ["audit_committed", "handler"]

            # Audit failure prevents handler execution
            events.clear()

            async def broken_audit(*args: Any, **kwargs: Any) -> AuditLog:
                raise RuntimeError("db down")

            monkeypatch.setattr(reg_module, "create_audit_log", broken_audit)
            with pytest.raises(AuditPersistenceError):
                await registry.execute_tool("calculator", {"x": 3}, ctx)
            assert events == []
        finally:
            await test_engine.dispose()

    asyncio.run(run())


def test_react_integration_allowed_and_denied(tmp_path: Path) -> None:
    async def run() -> None:
        test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
        session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
        manager = AgentRuntimeManager()
        events: list[str] = []
        try:
            await init_db(test_engine)
            async with session_factory() as session:
                allowed_agent = await create_agent(session, name="allowed")
                denied_agent = await create_agent(session, name="denied")
                await start_agent(session, allowed_agent.id, manager)
                await start_agent(session, denied_agent.id, manager)

                policy = PolicyEngine(
                    {
                        str(allowed_agent.id): {"calculator": "ALLOW"},
                        str(denied_agent.id): {"calculator": "DENY"},
                    }
                )
                registry = ToolRegistry(
                    policy_engine=policy, audit_session_factory=session_factory
                )
                registry.register(_make_spy_tool(events))

                allow_provider = FakeLLMProvider(
                    [
                        LLMResponse(tool_call=ToolCall(name="calculator", arguments={"x": 6})),
                        LLMResponse(content="answer 12"),
                    ]
                )
                allow_exec = await ExecutionHandler(
                    ReActExecutor(provider=allow_provider, tool_executor=registry)
                ).execute(session, allowed_agent.id, "double 6")
                assert (await get_execution(session, allow_exec.id)).task_output == "answer 12"  # type: ignore[union-attr]
                assert allow_provider.calls[1][-1] == {"role": "tool", "content": "12"}
                assert events == ["handler"]

                events.clear()
                deny_provider = FakeLLMProvider(
                    [
                        LLMResponse(tool_call=ToolCall(name="calculator", arguments={"x": 6})),
                        LLMResponse(content="cannot run calculator"),
                    ]
                )
                deny_exec = await ExecutionHandler(
                    ReActExecutor(provider=deny_provider, tool_executor=registry)
                ).execute(session, denied_agent.id, "double 6")
                persisted = await get_execution(session, deny_exec.id)
                assert persisted is not None
                assert persisted.status == ExecutionStatus.COMPLETED.value
                assert persisted.task_output == "cannot run calculator"
                assert "Permission denied" in deny_provider.calls[1][-1]["content"]
                assert events == []
        finally:
            await test_engine.dispose()

    asyncio.run(run())
