"""Unit and live-service tests for extended OllamaProvider."""

from __future__ import annotations

import json

import httpx
import pytest

from aegisos.llm.provider import OllamaProvider, recommended_local_models


@pytest.mark.asyncio
async def test_ollama_list_models_stream_and_pull() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "qwen3:0.6b",
                            "size": 522_000_000,
                            "details": {"parameter_size": "0.6B"},
                        }
                    ]
                },
            )
        if request.url.path == "/api/pull":
            lines = [
                json.dumps({"status": "pulling manifest"}),
                json.dumps({"status": "downloading", "completed": 50, "total": 100}),
                json.dumps({"status": "success"}),
            ]
            return httpx.Response(200, text="\n".join(lines))
        if request.url.path == "/api/chat":
            lines = [
                json.dumps({"message": {"content": "Hello "}, "done": False}),
                json.dumps({"message": {"content": "world"}, "done": True}),
            ]
            return httpx.Response(200, text="\n".join(lines))
        return httpx.Response(404)

    provider = OllamaProvider(model="qwen3:0.6b", transport=httpx.MockTransport(handler))
    health = await provider.health_check()
    assert health.healthy is True

    models = await provider.list_models()
    assert len(models) == 1
    assert models[0].id == "qwen3:0.6b"
    assert models[0].capabilities.local_only is True

    chunks = [c.delta async for c in provider.stream([{"role": "user", "content": "hi"}])]
    assert "".join(chunks) == "Hello world"

    progress = [p async for p in provider.pull_model("qwen3:0.6b")]
    assert progress[-1]["status"] == "success"
    assert progress[1]["percent"] == 50.0


def test_recommended_local_models_hardware_aware() -> None:
    recs = recommended_local_models(available_ram_gb=16.0)
    by_id = {r["id"]: r for r in recs}
    assert by_id["qwen3:0.6b"]["fits_host_ram"] is True
    assert by_id["qwen3:0.6b"]["cpu_friendly"] is True
