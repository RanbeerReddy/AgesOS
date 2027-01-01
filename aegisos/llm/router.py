"""Unified ProviderManager and ModelRouter for NVIDIA NIM and local Ollama."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Any

from aegisos.llm.base import (
    LLMProviderError,
    LLMResponse,
    ModelCapabilities,
    ModelInfo,
    ProviderHealth,
    StreamChunk,
    UnifiedLLMProvider,
)
from aegisos.llm.nim import NvidiaNimProvider
from aegisos.llm.provider import OllamaProvider

logger = logging.getLogger(__name__)


class ProviderManager:
    """Registers, configures, and checks health of AI providers."""

    def __init__(self) -> None:
        self._providers: dict[str, UnifiedLLMProvider] = {}
        self._active_provider: str = "ollama"
        self.privacy_local_only: bool = False
        self.auto_fallback: bool = False

    def register(self, name: str, provider: UnifiedLLMProvider) -> None:
        self._providers[name] = provider

    def get(self, name: str) -> UnifiedLLMProvider:
        if name not in self._providers:
            raise KeyError(f"Unknown AI provider: {name}")
        return self._providers[name]

    @property
    def active_provider_name(self) -> str:
        return self._active_provider

    def set_active_provider(self, name: str, model: str | None = None) -> None:
        if name not in self._providers:
            raise KeyError(f"Unknown AI provider: {name}")
        if self.privacy_local_only and name != "ollama":
            raise LLMProviderError(
                "Cannot select external provider while privacy_local_only is enabled"
            )
        self._active_provider = name
        if model:
            prov = self._providers[name]
            if hasattr(prov, "model"):
                setattr(prov, "model", model)

    def get_active(self) -> UnifiedLLMProvider:
        return self.get(self._active_provider)

    def list_provider_names(self) -> list[str]:
        return list(self._providers.keys())

    async def health_all(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for name, prov in self._providers.items():
            h: ProviderHealth = await prov.health_check()
            item = asdict(h)
            item["active"] = name == self._active_provider
            results.append(item)
        return results

    async def list_models(self, provider_name: str | None = None) -> list[dict[str, Any]]:
        target = provider_name or self._active_provider
        prov = self.get(target)
        models: list[ModelInfo] = await prov.list_models()
        return [
            {
                "id": m.id,
                "provider": m.provider,
                "size_bytes": m.size_bytes,
                "parameter_size": m.parameter_size,
                "recommended_ram_gb": m.recommended_ram_gb,
                "capabilities": asdict(m.capabilities),
            }
            for m in models
        ]


class ModelRouter:
    """Routes LLM chat/stream requests to the selected provider with policy & privacy guards."""

    def __init__(self, manager: ProviderManager) -> None:
        self._manager = manager

    def select_provider(
        self,
        *,
        provider_name: str | None = None,
        require_tools: bool = False,
        local_only: bool = False,
    ) -> UnifiedLLMProvider:
        chosen = provider_name or self._manager.active_provider_name
        if (local_only or self._manager.privacy_local_only) and chosen != "ollama":
            raise LLMProviderError(
                "External provider blocked by local-only privacy setting"
            )
        prov = self._manager.get(chosen)
        caps: ModelCapabilities = prov.get_capabilities()
        if require_tools and not caps.supports_tools:
            raise LLMProviderError(
                f"Active model on '{chosen}' does not advertise tool-calling support"
            )
        return prov

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        provider_name: str | None = None,
        model: str | None = None,
        local_only: bool = False,
    ) -> LLMResponse:
        primary_name = provider_name or self._manager.active_provider_name
        primary = self.select_provider(provider_name=primary_name, local_only=local_only)
        try:
            return await primary.chat(messages, tools=tools, model=model)
        except LLMProviderError as exc:
            if (
                not self._manager.auto_fallback
                or local_only
                or self._manager.privacy_local_only
            ):
                raise
            fallback_name = "ollama" if primary_name != "ollama" else "nvidia_nim"
            if fallback_name not in self._manager.list_provider_names():
                raise
            logger.warning(
                "Primary provider '%s' failed (%s); falling back to '%s'",
                primary_name,
                exc,
                fallback_name,
            )
            fallback = self._manager.get(fallback_name)
            return await fallback.chat(messages, tools=tools, model=model)

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        provider_name: str | None = None,
        model: str | None = None,
        local_only: bool = False,
    ) -> AsyncIterator[StreamChunk]:
        primary = self.select_provider(provider_name=provider_name, local_only=local_only)
        async for chunk in primary.stream(messages, tools=tools, model=model):
            yield chunk


def create_default_provider_manager() -> ProviderManager:
    mgr = ProviderManager()
    mgr.register("ollama", OllamaProvider())
    mgr.register("nvidia_nim", NvidiaNimProvider())
    return mgr


provider_manager = create_default_provider_manager()
model_router = ModelRouter(provider_manager)
