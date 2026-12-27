import math
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aegisos.config import settings
from aegisos.runtime.sandbox import default_sandbox_runner
from aegisos.security.policy import ApprovalCallback, PolicyEngine, approval_manager
from aegisos.tools.registry import EffectClass, RiskLevel, ToolDefinition, ToolRegistry


class CalculatorArgs(BaseModel):
    operation: Literal["add", "subtract", "multiply", "divide"]
    a: float
    b: float

    @field_validator("a", "b")
    @classmethod
    def require_finite_values(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Calculator operands must be finite")
        return value


def _calculate(args: CalculatorArgs) -> str:
    if args.operation == "add":
        result = args.a + args.b
    elif args.operation == "subtract":
        result = args.a - args.b
    elif args.operation == "multiply":
        result = args.a * args.b
    elif args.operation == "divide":
        if args.b == 0:
            raise ValueError("Division by zero")
        result = args.a / args.b
    else:
        raise ValueError(f"Unsupported operation: {args.operation}")

    if not math.isfinite(result):
        raise ValueError("Calculator result must be finite")
    return str(int(result)) if result.is_integer() else str(result)


class ExecutePythonArgs(BaseModel):
    code: str = Field(min_length=1, max_length=settings.sandbox_max_source_bytes)


async def _execute_python(args: ExecutePythonArgs) -> str:
    result = await default_sandbox_runner.run(args.code)
    parts = [f"exit_code={result.exit_code}"]
    if result.timed_out:
        parts.append("timed_out=true")
    if result.output_truncated:
        parts.append("output_truncated=true")
    if result.stdout:
        parts.append(f"stdout:\n{result.stdout.rstrip()}")
    if result.stderr:
        parts.append(f"stderr:\n{result.stderr.rstrip()}")
    return "\n".join(parts)


calculator_tool = ToolDefinition(
    name="calculator",
    description="Perform basic arithmetic: add, subtract, multiply, divide.",
    args_schema=CalculatorArgs,
    handler=_calculate,
    risk_level=RiskLevel.READ,
    effect_class=EffectClass.PURE,
)

execute_python_tool = ToolDefinition(
    name="execute_python",
    description="Execute Python source code inside an isolated sandbox container.",
    args_schema=ExecutePythonArgs,
    handler=_execute_python,
    risk_level=RiskLevel.EXEC,
    effect_class=EffectClass.NON_IDEMPOTENT,
)


def create_default_registry(
    policy_engine: PolicyEngine | None = None,
    approval_callback: ApprovalCallback | None = None,
    audit_session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> ToolRegistry:
    registry = ToolRegistry(
        policy_engine=policy_engine,
        approval_callback=approval_callback,
        audit_session_factory=audit_session_factory,
    )
    registry.register(calculator_tool)
    registry.register(execute_python_tool)
    return registry


default_tool_registry = create_default_registry(
    approval_callback=approval_manager.request_approval
)
