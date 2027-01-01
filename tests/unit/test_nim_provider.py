"""Unit tests for NVIDIA NIM provider, streaming, tool calling, and secret scrubbing."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from aegisos.llm.base import LLMProviderError
from aegisos.llm.nim import NvidiaNimProvider
from aegisos.security.secrets import SecretStore


@pytest.mark.asyncio
async def test_nim_chat_tool_call_and_usage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer nvapi-secret-123"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "calculator",
                                        "arguments": json.dumps({"operation": "add", "a": 2, "b": 3}),
                                    }
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    provider = NvidiaNimProvider(
        api_key="nvapi-secret-123",
        model="meta/llama-3.1-8b-instruct",
        transport=httpx.MockTransport(handler),
    )
    resp = await provider.chat([{"role": "user", "content": "2+3"}])
    assert resp.tool_call is not None
    assert resp.tool_call.name == "calculator"
    assert resp.tool_call.arguments == {"operation": "add", "a": 2, "b": 3}
    assert resp.usage is not None
    assert resp.usage.total_tokens == 15


@pytest.mark.asyncio
async def test_nim_list_models_health_and_secret_scrubbing(tmp_path: Path) -> None:
    store = SecretStore(tmp_path / "secrets.json")
    store.set_secret("nvidia_nim_api_key", "nvapi-top-secret-xyz")
    assert store.get_secret("nvidia_nim_api_key") == "nvapi-top-secret-xyz"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "meta/llama-3.1-8b-instruct"}]},
            )
        return httpx.Response(429, json={"error": "rate limited nvapi-top-secret-xyz"})

    provider = NvidiaNimProvider(
        transport=httpx.MockTransport(handler),
        secrets=store,
    )
    health = await provider.health_check()
    assert health.healthy is True
    assert health.configured is True

    with pytest.raises(LLMProviderError) as exc_info:
        await provider.chat([{"role": "user", "content": "hi"}])
    assert "nvapi-top-secret-xyz" not in str(exc_info.value)
    assert "nvapi-top-secret-xyz" not in repr(provider)
