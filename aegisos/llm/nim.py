"""NVIDIA NIM OpenAI-compatible AI provider with secure key handling."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from aegisos.config import settings
from aegisos.llm.base import (
    LLMProviderError,
    LLMResponse,
    ModelCapabilities,
    ModelInfo,
    ProviderHealth,
    StreamChunk,
    TokenUsage,
    ToolCall,
)
from aegisos.runtime.limits import ResourceLimiter, resource_limiter
from aegisos.security.secrets import SecretStore, secret_store


def _infer_nim_capabilities(model_id: str) -> ModelCapabilities:
    lower = model_id.lower()
    supports_tools = any(
        hint in lower
        for hint in ("llama-3.1", "llama-3.3", "mistral", "qwen", "nemotron", "gpt-oss")
    )
    context_window = 128000 if "llama-3.1" in lower or "llama-3.3" in lower else 32768
    return ModelCapabilities(
        supports_streaming=True,
        supports_tools=supports_tools,
        context_window=context_window,
        local_only=False,
    )


class NvidiaNimProvider:
    """First-class NVIDIA NIM provider using OpenAI-compatible endpoints."""

    provider_name = "nvidia_nim"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        limiter: ResourceLimiter | None = None,
        secrets: SecretStore | None = None,
    ) -> None:
        self._explicit_api_key = api_key
        self._secrets = secrets or secret_store
        self.base_url = (base_url or settings.nvidia_nim_base_url).rstrip("/")
        self.model = model or settings.nvidia_nim_model
        self.timeout = timeout
        self._transport = transport
        self._limiter = limiter or resource_limiter

    def __repr__(self) -> str:
        return f"NvidiaNimProvider(base_url={self.base_url!r}, model={self.model!r})"

    def _get_api_key(self) -> str | None:
        if self._explicit_api_key:
            return self._explicit_api_key
        stored = self._secrets.get_secret("nvidia_nim_api_key", env_fallback="NVIDIA_NIM_API_KEY")
        if stored:
            return stored
        return settings.nvidia_nim_api_key

    def _scrub_error(self, text: str) -> str:
        key = self._get_api_key()
        if key and key in text:
            return text.replace(key, "***REDACTED***")
        return text

    def _headers(self) -> dict[str, str]:
        key = self._get_api_key()
        if not key:
            raise LLMProviderError("NVIDIA NIM API key is not configured")
        return {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def get_capabilities(self, model: str | None = None) -> ModelCapabilities:
        return _infer_nim_capabilities(model or self.model)

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        from aegisos.observability.metrics import runtime_metrics

        target_model = model or self.model
        headers = self._headers()
        payload: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "stream": False,
        }
        if tools and self.get_capabilities(target_model).supports_tools:
            payload["tools"] = tools

        started = time.monotonic()
        try:
            async with self._limiter.acquire_llm():
                async with httpx.AsyncClient(
                    timeout=self.timeout, transport=self._transport
                ) as client:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                    )
                    if response.status_code == 429:
                        raise LLMProviderError("NVIDIA NIM rate limit exceeded (429)")
                    response.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMProviderError(
                self._scrub_error(f"NVIDIA NIM request failed: {exc}")
            ) from exc
        finally:
            runtime_metrics.record_duration("model_request", time.monotonic() - started)

        try:
            data = response.json()
        except ValueError as exc:
            raise LLMProviderError("Invalid NVIDIA NIM response: invalid JSON") from exc

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMProviderError("Invalid NVIDIA NIM response: missing choices")
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise LLMProviderError("Invalid NVIDIA NIM response: missing message")

        usage_raw = data.get("usage")
        usage = None
        if isinstance(usage_raw, dict):
            usage = TokenUsage(
                prompt_tokens=int(usage_raw.get("prompt_tokens", 0)),
                completion_tokens=int(usage_raw.get("completion_tokens", 0)),
                total_tokens=int(usage_raw.get("total_tokens", 0)),
            )

        content = message.get("content")
        tool_calls = message.get("tool_calls")
        parsed_tool: ToolCall | None = None
        if isinstance(tool_calls, list) and tool_calls:
            fn = tool_calls[0].get("function") if isinstance(tool_calls[0], dict) else None
            if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
                raise LLMProviderError("Invalid NVIDIA NIM response: malformed tool_calls")
            raw_args = fn.get("arguments", {})
            if isinstance(raw_args, str):
                try:
                    raw_args = json.loads(raw_args)
                except ValueError as exc:
                    raise LLMProviderError("Invalid NVIDIA NIM tool arguments JSON") from exc
            if not isinstance(raw_args, dict):
                raise LLMProviderError("NVIDIA NIM tool arguments must be an object")
            parsed_tool = ToolCall(name=fn["name"], arguments=raw_args)

        return LLMResponse(
            content=content if isinstance(content, str) else None,
            tool_call=parsed_tool,
            usage=usage,
            model=target_model,
            provider=self.provider_name,
        )

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
    ) -> AsyncIterator[StreamChunk]:
        target_model = model or self.model
        headers = self._headers()
        payload: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "stream": True,
        }
        if tools and self.get_capabilities(target_model).supports_tools:
            payload["tools"] = tools

        try:
            async with self._limiter.acquire_llm():
                async with httpx.AsyncClient(
                    timeout=self.timeout, transport=self._transport
                ) as client:
                    async with client.stream(
                        "POST",
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                    ) as response:
                        if response.status_code == 429:
                            raise LLMProviderError("NVIDIA NIM rate limit exceeded (429)")
                        response.raise_for_status()
                        async for line in response.aiter_lines():
                            if not line.startswith("data: "):
                                continue
                            raw = line[6:].strip()
                            if raw == "[DONE]":
                                yield StreamChunk(delta="", done=True)
                                break
                            try:
                                chunk = json.loads(raw)
                            except ValueError:
                                continue
                            choices = chunk.get("choices") or []
                            if not choices:
                                continue
                            delta = choices[0].get("delta", {}).get("content", "")
                            if isinstance(delta, str) and delta:
                                yield StreamChunk(delta=delta, done=False)
        except httpx.HTTPError as exc:
            raise LLMProviderError(
                self._scrub_error(f"NVIDIA NIM stream failed: {exc}")
            ) from exc

    async def list_models(self) -> list[ModelInfo]:
        headers = self._headers()
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as client:
                resp = await client.get(f"{self.base_url}/models", headers=headers)
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMProviderError(
                self._scrub_error(f"Failed to list NVIDIA NIM models: {exc}")
            ) from exc

        data = resp.json()
        models: list[ModelInfo] = []
        for item in data.get("data", []):
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                mid = item["id"]
                models.append(
                    ModelInfo(
                        id=mid,
                        provider=self.provider_name,
                        capabilities=_infer_nim_capabilities(mid),
                    )
                )
        return models

    async def health_check(self) -> ProviderHealth:
        key = self._get_api_key()
        if not key:
            return ProviderHealth(
                provider=self.provider_name,
                healthy=False,
                configured=False,
                message="NVIDIA NIM API key not configured",
                endpoint=self.base_url,
                active_model=self.model,
            )
        started = time.monotonic()
        try:
            models = await self.list_models()
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            return ProviderHealth(
                provider=self.provider_name,
                healthy=True,
                configured=True,
                message=f"Connected ({len(models)} models available)",
                endpoint=self.base_url,
                active_model=self.model,
                latency_ms=latency_ms,
            )
        except LLMProviderError as exc:
            return ProviderHealth(
                provider=self.provider_name,
                healthy=False,
                configured=True,
                message=self._scrub_error(str(exc)),
                endpoint=self.base_url,
                active_model=self.model,
            )
