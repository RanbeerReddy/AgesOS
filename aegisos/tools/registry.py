import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.database.operations import create_audit_log
from aegisos.database.session import async_session_factory
from aegisos.observability.events import EventType, record_event
from aegisos.observability.metrics import runtime_metrics
from aegisos.runtime.limits import ResourceLimiter, resource_limiter
from aegisos.runtime.sandbox import current_execution_id
from aegisos.security.policy import (
    ApprovalCallback,
    ApprovalRequest,
    AuditPersistenceError,
    ExecutionContext,
    PermissionDeniedError,
    PolicyDecision,
    PolicyEngine,
)


class RiskLevel(str, Enum):
    READ = "READ"
    WRITE = "WRITE"
    EXEC = "EXEC"
    NETWORK = "NETWORK"


class EffectClass(str, Enum):
    PURE = "PURE"
    IDEMPOTENT = "IDEMPOTENT"
    NON_IDEMPOTENT = "NON_IDEMPOTENT"


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    args_schema: type[BaseModel]
    handler: Callable[[Any], Any]
    risk_level: RiskLevel
    effect_class: EffectClass


class ToolRegistry:
    def __init__(
        self,
        policy_engine: PolicyEngine | None = None,
        approval_callback: ApprovalCallback | None = None,
        audit_session_factory: async_sessionmaker[AsyncSession] | None = None,
        limiter: ResourceLimiter | None = None,
    ) -> None:
        self._tools: dict[str, ToolDefinition] = {}
        self._policy_engine = policy_engine or PolicyEngine()
        self._approval_callback = approval_callback
        self._audit_session_factory = audit_session_factory or async_session_factory
        self._limiter = limiter or resource_limiter

    def register(self, tool: ToolDefinition) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool '{tool.name}' is already registered")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition:
        if name not in self._tools:
            raise KeyError(f"Unknown tool '{name}'")
        return self._tools[name]

    def list_tools(self, agent_id: int | None = None) -> list[dict[str, Any]]:
        tools = self._tools.values()
        if agent_id is not None:
            tools = [
                tool
                for tool in tools
                if self._policy_engine.evaluate(
                    agent_id, tool.name, tool.risk_level.value, {}
                ).decision
                != PolicyDecision.DENY
            ]
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.args_schema.model_json_schema(),
                },
            }
            for tool in tools
        ]

    async def _record_audit(
        self,
        context: ExecutionContext,
        tool_name: str,
        decision: PolicyDecision,
        reason: str,
    ) -> None:
        try:
            async with self._audit_session_factory() as session:
                await create_audit_log(
                    session,
                    agent_id=context.agent_id,
                    execution_id=context.execution_id,
                    tool_name=tool_name,
                    decision=decision.value,
                    reason=reason,
                )
        except Exception as exc:
            raise AuditPersistenceError("Failed to persist authorization audit log") from exc

    async def execute_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        context: ExecutionContext,
        before_execute: Callable[[EffectClass], Awaitable[None]] | None = None,
    ) -> str:
        try:
            tool = self.get(name)
        except KeyError:
            await self._record_audit(context, name, PolicyDecision.DENY, "Unknown tool")
            raise

        try:
            validated = tool.args_schema.model_validate(arguments)
        except Exception:
            await self._record_audit(
                context, tool.name, PolicyDecision.DENY, "Invalid tool arguments"
            )
            raise

        validated_args = validated.model_dump()

        result = self._policy_engine.evaluate(
            context.agent_id,
            tool.name,
            tool.risk_level.value,
            validated_args,
        )
        decision, reason = result.decision, result.reason

        if decision == PolicyDecision.ASK:
            if self._approval_callback is None:
                decision = PolicyDecision.DENY
                reason = "Approval required but no approval callback configured"
            else:
                try:
                    approved = await self._approval_callback(
                        ApprovalRequest(
                            agent_id=context.agent_id,
                            execution_id=context.execution_id,
                            tool_name=tool.name,
                            risk_level=tool.risk_level.value,
                            arguments=validated_args,
                        )
                    )
                except asyncio.CancelledError:
                    raise
                except TimeoutError:
                    decision = PolicyDecision.DENY
                    reason = "Approval timed out"
                except Exception:
                    decision = PolicyDecision.DENY
                    reason = "Approval failed"
                else:
                    if approved is True:
                        decision = PolicyDecision.ALLOW
                        reason = "Approval granted"
                    else:
                        decision = PolicyDecision.DENY
                        reason = "Approval rejected"

        await self._record_audit(context, tool.name, decision, reason)
        await record_event(
            self._audit_session_factory,
            context.agent_id,
            context.execution_id,
            EventType.POLICY_ALLOWED
            if decision == PolicyDecision.ALLOW
            else EventType.POLICY_DENIED,
            {"tool_name": tool.name, "decision": decision.value, "risk_level": tool.risk_level.value},
        )

        if decision != PolicyDecision.ALLOW:
            raise PermissionDeniedError(reason)

        if before_execute is not None:
            await before_execute(tool.effect_class)

        started = time.monotonic()
        exec_tok = current_execution_id.set(context.execution_id)
        try:
            async with self._limiter.acquire_tool():
                output = tool.handler(validated)
                if inspect.isawaitable(output):
                    output = await output
        finally:
            current_execution_id.reset(exec_tok)
            runtime_metrics.record_duration("tool_execution", time.monotonic() - started)
        return str(output)
