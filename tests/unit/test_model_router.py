"""Unit tests for ProviderManager, ModelRouter, and ReAct integration."""

from __future__ import annotations

import httpx
import pytest

from aegisos.llm.base import LLMProviderError
from aegisos.llm.nim import NvidiaNimProvider
from aegisos.llm.provider import OllamaProvider
from aegisos.llm.router import ModelRouter, ProviderManager
from aegisos.runtime.react import ReActExecutor


@pytest.mark.asyncio
async def test_router_switches_between_ollama_and_nim_and_enforces_privacy() -> None:
    ollama = OllamaProvider(
        model="qwen3:0.6b",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"message": {"content": "from-ollama"}})
        ),
    )
    nim = NvidiaNimProvider(
        api_key="nvapi-test",
        model="meta/llama-3.1-8b-instruct",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                json={"choices": [{"message": {"content": "from-nim"}}]},
            )
        ),
    )

    mgr = ProviderManager()
    mgr.register("ollama", ollama)
    mgr.register("nvidia_nim", nim)
    router = ModelRouter(mgr)

    # Default is ollama
    r1 = await router.chat([{"role": "user", "content": "hi"}])
    assert r1.content == "from-ollama"

    # Switch to NIM
    mgr.set_active_provider("nvidia_nim")
    r2 = await router.chat([{"role": "user", "content": "hi"}])
    assert r2.content == "from-nim"

    # Local-only blocks NIM
    with pytest.raises(LLMProviderError):
        await router.chat([{"role": "user", "content": "hi"}], local_only=True)

    # ReActExecutor works with ModelRouter directly
    executor = ReActExecutor(provider=router)
    out = await executor.execute(agent_id=1, task_input="say hello", execution_id=1)
    assert out == "from-nim"


@pytest.mark.asyncio
async def test_router_configurable_fallback() -> None:
    failing_nim = NvidiaNimProvider(
        api_key="nvapi-test",
        transport=httpx.MockTransport(lambda r: httpx.Response(503)),
    )
    ollama = OllamaProvider(
        model="qwen3:0.6b",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"message": {"content": "fallback-ok"}})
        ),
    )
    mgr = ProviderManager()
    mgr.register("ollama", ollama)
    mgr.register("nvidia_nim", failing_nim)
    mgr.set_active_provider("nvidia_nim")
    router = ModelRouter(mgr)

    # Without auto_fallback -> raises
    with pytest.raises(LLMProviderError):
        await router.chat([{"role": "user", "content": "hi"}])

    # With auto_fallback -> routes to ollama
    mgr.auto_fallback = True
    res = await router.chat([{"role": "user", "content": "hi"}])
    assert res.content == "fallback-ok"
