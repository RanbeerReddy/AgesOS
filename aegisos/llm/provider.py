"""Minimal LLM provider abstraction and Ollama HTTP implementation."""

import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from aegisos.config import settings
from aegisos.runtime.limits import ResourceLimiter, resource_limiter


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    content: str | None = None
    tool_call: ToolCall | None = None


class LLMProviderError(Exception):
    pass


class LLMProvider(Protocol):
    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse: ...


class OllamaProvider:
    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        limiter: ResourceLimiter | None = None,
    ) -> None:
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.model = model or settings.ollama_model
        self.timeout = settings.ollama_timeout_seconds if timeout is None else timeout
        self._transport = transport
        self._limiter = limiter or resource_limiter

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        from aegisos.observability.metrics import runtime_metrics

        url = f"{self.base_url}/api/chat"
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
        started = time.monotonic()
        try:
            async with self._limiter.acquire_llm():
                async with httpx.AsyncClient(
                    timeout=self.timeout, transport=self._transport
                ) as client:
                    response = await client.post(url, json=payload)
                    response.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"Ollama request failed: {exc}") from exc
        finally:
            runtime_metrics.record_duration("model_request", time.monotonic() - started)

        try:
            data = response.json()
        except ValueError as exc:
            raise LLMProviderError("Invalid Ollama response: invalid JSON") from exc

        if not isinstance(data, dict) or not isinstance(data.get("message"), dict):
            raise LLMProviderError("Invalid Ollama response: missing message object")

        message = data["message"]
        content = message.get("content")
        tool_calls = message.get("tool_calls")

        if tool_calls:
            if not isinstance(tool_calls, list) or not isinstance(tool_calls[0], dict):
                raise LLMProviderError("Invalid Ollama response: malformed tool_calls")
            function = tool_calls[0].get("function")
            if not isinstance(function, dict):
                raise LLMProviderError("Invalid Ollama response: missing tool function")
            name = function.get("name")
            if not isinstance(name, str) or not name:
                raise LLMProviderError("Invalid Ollama response: missing tool name")
            raw_args = function.get("arguments", {})
            if isinstance(raw_args, str):
                try:
                    raw_args = json.loads(raw_args)
                except ValueError as exc:
                    raise LLMProviderError(
                        "Invalid Ollama response: malformed tool arguments"
                    ) from exc
            if not isinstance(raw_args, dict):
                raise LLMProviderError(
                    "Invalid Ollama response: tool arguments must be an object"
                )
            return LLMResponse(
                content=content if isinstance(content, str) else None,
                tool_call=ToolCall(name=name, arguments=raw_args),
            )

        if not isinstance(content, str):
            raise LLMProviderError("Invalid Ollama response: missing text content")
        return LLMResponse(content=content)
