"""AegisOS runtime core with lazy exports to avoid circular imports."""

from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    "ALLOWED_TRANSITIONS": ("aegisos.runtime.lifecycle", "ALLOWED_TRANSITIONS"),
    "AgentNotFoundError": ("aegisos.runtime.lifecycle", "AgentNotFoundError"),
    "AgentNotRunningError": ("aegisos.runtime.execution", "AgentNotRunningError"),
    "AgentRuntime": ("aegisos.runtime.manager", "AgentRuntime"),
    "AgentRuntimeManager": ("aegisos.runtime.manager", "AgentRuntimeManager"),
    "AgentStatus": ("aegisos.runtime.lifecycle", "AgentStatus"),
    "ExecutionHandler": ("aegisos.runtime.execution", "ExecutionHandler"),
    "Executor": ("aegisos.runtime.execution", "Executor"),
    "ExecutorNotConfiguredError": ("aegisos.runtime.execution", "ExecutorNotConfiguredError"),
    "InvalidTransitionError": ("aegisos.runtime.lifecycle", "InvalidTransitionError"),
    "execution_handler": ("aegisos.runtime.execution", "execution_handler"),
    "get_execution_handler": ("aegisos.runtime.execution", "get_execution_handler"),
    "pause_agent": ("aegisos.runtime.lifecycle", "pause_agent"),
    "resume_agent": ("aegisos.runtime.lifecycle", "resume_agent"),
    "runtime_manager": ("aegisos.runtime.manager", "runtime_manager"),
    "start_agent": ("aegisos.runtime.lifecycle", "start_agent"),
    "stop_agent": ("aegisos.runtime.lifecycle", "stop_agent"),
    "transition_agent": ("aegisos.runtime.lifecycle", "transition_agent"),
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = _EXPORTS[name]
    module = __import__(module_name, fromlist=[attr_name])
    return getattr(module, attr_name)
