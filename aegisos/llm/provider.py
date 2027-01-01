"""LLM provider abstraction and local Ollama HTTP implementation."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from aegisos.config import settings
from aegisos.llm.base import (
    LLMProvider,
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

__all__ = [
    "LLMProvider",
    "LLMProviderError",
    "LLMResponse",
    "OllamaProvider",
    "ToolCall",
    "recommended_local_models",
]


def _infer_ollama_capabilities(model_name: str) -> ModelCapabilities:
    lower = model_name.lower()
    is_embed = "embed" in lower
    supports_tools = not is_embed and any(
        hint in lower for hint in ("qwen", "llama3.1", "llama3.2", "llama3.3", "mistral", "gemma3")
    )
    return ModelCapabilities(
        supports_streaming=not is_embed,
        supports_tools=supports_tools,
        context_window=settings.context_max_tokens,
        local_only=True,
    )


def recommended_local_models(available_ram_gb: float = 16.0) -> list[dict[str, Any]]:
    """Return realistic CPU-friendly local model recommendations for the host RAM."""
    catalog = [
        {"id": "qwen3:0.6b", "approx_ram_gb": 1.2, "cpu_friendly": True, "role": "chat+tools"},
        {"id": "llama3.2:1b", "approx_ram_gb": 1.8, "cpu_friendly": True, "role": "chat+tools"},
        {"id": "qwen2.5:1.5b", "approx_ram_gb": 2.2, "cpu_friendly": True, "role": "chat+tools"},
        {"id": "llama3.2:3b", "approx_ram_gb": 3.8, "cpu_friendly": True, "role": "chat+tools"},
        {"id": "qwen2.5:7b", "approx_ram_gb": 6.8, "cpu_friendly": False, "role": "chat+tools"},
        {"id": "nomic-embed-text", "approx_ram_gb": 0.6, "cpu_friendly": True, "role": "embeddings"},
    ]
    return [
        {**item, "fits_host_ram": item["approx_ram_gb"] <= available_ram_gb * 0.65}
        for item in catalog
    ]


class OllamaProvider:
    provider_name = "ollama"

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

    def get_capabilities(self, model: str | None = None) -> ModelCapabilities:
        return _infer_ollama_capabilities(model or self.model)

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
    ) -> LLMResponse:
        from aegisos.observability.metrics import runtime_metrics

        target_model = model or self.model
        url = f"{self.base_url}/api/chat"
        payload: dict[str, Any] = {
            "model": target_model,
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

        usage = None
        if "prompt_eval_count" in data or "eval_count" in data:
            p_tok = int(data.get("prompt_eval_count", 0) or 0)
            c_tok = int(data.get("eval_count", 0) or 0)
            usage = TokenUsage(
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=p_tok + c_tok,
            )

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
                usage=usage,
                model=target_model,
                provider=self.provider_name,
            )

        if not isinstance(content, str):
            raise LLMProviderError("Invalid Ollama response: missing text content")

        return LLMResponse(
            content=content,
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
        payload: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "stream": True,
        }
        if tools:
            payload["tools"] = tools

        try:
            async with self._limiter.acquire_llm():
                async with httpx.AsyncClient(
                    timeout=self.timeout, transport=self._transport
                ) as client:
                    async with client.stream(
                        "POST", f"{self.base_url}/api/chat", json=payload
                    ) as response:
                        response.raise_for_status()
                        async for line in response.aiter_lines():
                            if not line.strip():
                                continue
                            try:
                                chunk = json.loads(line)
                            except ValueError:
                                continue
                            msg = chunk.get("message") or {}
                            delta = msg.get("content", "")
                            done = bool(chunk.get("done", False))
                            yield StreamChunk(
                                delta=delta if isinstance(delta, str) else "",
                                done=done,
                            )
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"Ollama stream failed: {exc}") from exc

    async def list_models(self) -> list[ModelInfo]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"Failed to list Ollama models: {exc}") from exc

        data = resp.json()
        models: list[ModelInfo] = []
        for item in data.get("models", []):
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                continue
            name = item["name"]
            size_bytes = item.get("size")
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            param_size = details.get("parameter_size")
            rec_ram = (
                round((float(size_bytes) / (1024**3)) * 1.4, 2)
                if isinstance(size_bytes, (int, float))
                else None
            )
            models.append(
                ModelInfo(
                    id=name,
                    provider=self.provider_name,
                    capabilities=_infer_ollama_capabilities(name),
                    size_bytes=int(size_bytes) if isinstance(size_bytes, int) else None,
                    parameter_size=str(param_size) if param_size else None,
                    recommended_ram_gb=rec_ram,
                )
            )
        return models

    async def pull_model(self, model_name: str) -> AsyncIterator[dict[str, Any]]:
        if not model_name.strip():
            raise LLMProviderError("Model name cannot be empty")
        try:
            async with httpx.AsyncClient(timeout=600.0, transport=self._transport) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/api/pull",
                    json={"name": model_name, "stream": True},
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            data = json.loads(line)
                        except ValueError:
                            continue
                        total = data.get("total") or 0
                        completed = data.get("completed") or 0
                        pct = round((completed / total) * 100.0, 1) if total else None
                        yield {
                            "status": data.get("status", ""),
                            "completed": completed,
                            "total": total,
                            "percent": pct,
                        }
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"Failed to pull Ollama model '{model_name}': {exc}") from exc

    async def delete_model(self, model_name: str) -> bool:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as client:
                resp = await client.request(
                    "DELETE",
                    f"{self.base_url}/api/delete",
                    json={"name": model_name},
                )
                resp.raise_for_status()
                return True
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"Failed to delete Ollama model '{model_name}': {exc}") from exc

    async def health_check(self) -> ProviderHealth:
        started = time.monotonic()
        try:
            models = await self.list_models()
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            return ProviderHealth(
                provider=self.provider_name,
                healthy=True,
                configured=True,
                message=f"Running ({len(models)} local models)",
                endpoint=self.base_url,
                active_model=self.model,
                latency_ms=latency_ms,
            )
        except LLMProviderError as exc:
            return ProviderHealth(
                provider=self.provider_name,
                healthy=False,
                configured=True,
                message=str(exc),
                endpoint=self.base_url,
                active_model=self.model,
            )
