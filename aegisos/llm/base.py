"""Unified LLM provider data models, capabilities, and protocol."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class LLMResponse:
    content: str | None = None
    tool_call: ToolCall | None = None
    usage: TokenUsage | None = field(default=None, compare=False)
    model: str | None = field(default=None, compare=False)
    provider: str | None = field(default=None, compare=False)


@dataclass
class StreamChunk:
    delta: str = ""
    done: bool = False
    tool_call: ToolCall | None = None
    usage: TokenUsage | None = None


@dataclass(frozen=True)
class ModelCapabilities:
    supports_streaming: bool = True
    supports_tools: bool = False
    context_window: int = 8192
    local_only: bool = False


@dataclass(frozen=True)
class ModelInfo:
    id: str
    provider: str
    capabilities: ModelCapabilities = field(default_factory=ModelCapabilities)
    size_bytes: int | None = None
    parameter_size: str | None = None
    recommended_ram_gb: float | None = None


@dataclass
class ProviderHealth:
    provider: str
    healthy: bool
    configured: bool
    message: str
    endpoint: str
    active_model: str | None = None
    latency_ms: float | None = None


class LLMProviderError(Exception):
    pass


class LLMProvider(Protocol):
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse: ...


class UnifiedLLMProvider(Protocol):
    provider_name: str

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
    ) -> LLMResponse: ...

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
    ) -> AsyncIterator[StreamChunk]: ...

    async def list_models(self) -> list[ModelInfo]: ...
    async def health_check(self) -> ProviderHealth: ...
    def get_capabilities(self, model: str | None = None) -> ModelCapabilities: ...
