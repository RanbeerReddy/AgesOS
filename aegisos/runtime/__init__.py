"""AegisOS runtime core."""

from aegisos.runtime.execution import (
    AgentNotRunningError,
    ExecutionHandler,
    Executor,
    ExecutorNotConfiguredError,
    execution_handler,
    get_execution_handler,
)
from aegisos.runtime.lifecycle import (
    ALLOWED_TRANSITIONS,
    AgentNotFoundError,
    AgentStatus,
    InvalidTransitionError,
    pause_agent,
    resume_agent,
    start_agent,
    stop_agent,
    transition_agent,
)
from aegisos.runtime.manager import AgentRuntime, AgentRuntimeManager, runtime_manager

__all__ = [
    "ALLOWED_TRANSITIONS",
    "AgentNotFoundError",
    "AgentNotRunningError",
    "AgentRuntime",
    "AgentRuntimeManager",
    "AgentStatus",
    "ExecutionHandler",
    "Executor",
    "ExecutorNotConfiguredError",
    "InvalidTransitionError",
    "execution_handler",
    "get_execution_handler",
    "pause_agent",
    "resume_agent",
    "runtime_manager",
    "start_agent",
    "stop_agent",
    "transition_agent",
]
