"""End-to-end workflow test: ReAct + ModelRouter (Ollama & NIM) + PolicyEngine + Native C++ Runtime."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from aegisos.database.models import AuditLog
from aegisos.database.operations import create_agent, create_execution
from aegisos.database.session import create_db_engine, init_db
from aegisos.llm.nim import NvidiaNimProvider
from aegisos.llm.provider import OllamaProvider
from aegisos.llm.router import ModelRouter, ProviderManager
from aegisos.native.gateway import NativeGateway
from aegisos.native.ipc import NativeIpcError
from aegisos.runtime.react import ReActExecutor
from aegisos.security.policy import PolicyEngine
from aegisos.tools.builtin import create_default_registry
from aegisos.tools.native_tools import register_native_tools

NATIVE_EXE = Path("native/build/Release/aegisos_native.exe")


@pytest.mark.skipif(
    sys.platform != "win32" or not NATIVE_EXE.exists(),
    reason="Windows native runtime executable not built",
)
@pytest.mark.asyncio
async def test_e2e_python_files_report_with_ollama_and_nim(tmp_path: Path) -> None:
    projects_dir = tmp_path / "Projects"
    desktop_dir = tmp_path / "Desktop"
    projects_dir.mkdir()
    desktop_dir.mkdir()
    (projects_dir / "alpha.py").write_text("print('alpha')\n", encoding="utf-8")
    (projects_dir / "beta.py").write_text("x = 12345\n", encoding="utf-8")

    report_path = desktop_dir / "summary_report.txt"
    pipe_name = rf"\\.\pipe\aegisos_e2e_{os.getpid()}"
    gateway = NativeGateway(
        pipe_name=pipe_name,
        auth_token="e2e-secret-token",
        executable_path=str(NATIVE_EXE),
    )

    test_engine = create_db_engine(f"sqlite+aiosqlite:///{tmp_path / 'e2e.db'}")
    session_factory = async_sessionmaker(test_engine, expire_on_commit=False)

    await gateway.start_managed_process()
    try:
        for _ in range(30):
            try:
                if await gateway.ping():
                    break
            except NativeIpcError:
                await asyncio.sleep(0.1)
        else:
            pytest.fail("Native runtime did not become ready")

        await init_db(test_engine)
        async with session_factory() as session:
            agent = await create_agent(session, name="e2e-agent", description="E2E test")
            exec_row = await create_execution(session, agent.id, "Find python files and report")

        policy = PolicyEngine(
            permissions={
                str(agent.id): {
                    "native_search_files": "ALLOW",
                    "native_create_file": "ALLOW",
                }
            }
        )
        registry = create_default_registry(
            policy_engine=policy,
            audit_session_factory=session_factory,
        )
        register_native_tools(registry, gateway=gateway)

        # Mocked deterministic Ollama & NIM transports driving the real ReAct + Native C++ loop
        ollama_step = {"n": 0}

        def ollama_handler(_req: httpx.Request) -> httpx.Response:
            ollama_step["n"] += 1
            if ollama_step["n"] == 1:
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "native_search_files",
                                        "arguments": {
                                            "root": str(projects_dir),
                                            "pattern": "*.py",
                                        },
                                    }
                                }
                            ],
                        }
                    },
                )
            if ollama_step["n"] == 2:
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "native_create_file",
                                        "arguments": {
                                            "path": str(report_path),
                                            "content": "Found alpha.py and beta.py",
                                            "overwrite": True,
                                        },
                                    }
                                }
                            ],
                        }
                    },
                )
            return httpx.Response(
                200,
                json={"message": {"content": f"Report created at {report_path}"}},
            )

        nim_step = {"n": 0}

        def nim_handler(_req: httpx.Request) -> httpx.Response:
            nim_step["n"] += 1
            if nim_step["n"] == 1:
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
                                                "name": "native_search_files",
                                                "arguments": json.dumps(
                                                    {"root": str(projects_dir), "pattern": "*.py"}
                                                ),
                                            }
                                        }
                                    ],
                                }
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "NIM verified 2 Python files"}}]},
            )

        mgr = ProviderManager()
        mgr.register(
            "ollama",
            OllamaProvider(model="qwen3:0.6b", transport=httpx.MockTransport(ollama_handler)),
        )
        mgr.register(
            "nvidia_nim",
            NvidiaNimProvider(
                api_key="nvapi-e2e-mock",
                model="meta/llama-3.1-8b-instruct",
                transport=httpx.MockTransport(nim_handler),
            ),
        )
        router = ModelRouter(mgr)

        executor = ReActExecutor(
            provider=router,
            tool_executor=registry,
            checkpoint_session_factory=session_factory,
        )

        # 1. Execute workflow with Ollama
        out_ollama = await executor.execute(
            agent_id=agent.id,
            task_input="Find all Python files and create a summary report",
            execution_id=exec_row.id,
        )
        assert "Report created" in out_ollama
        assert report_path.exists()
        assert report_path.read_text(encoding="utf-8") == "Found alpha.py and beta.py"

        # 2. Switch to NVIDIA NIM and run
        mgr.set_active_provider("nvidia_nim")
        out_nim = await executor.execute(
            agent_id=agent.id,
            task_input="Inspect Python files via NIM",
            execution_id=exec_row.id,
        )
        assert "NIM verified 2 Python files" in out_nim

        # 3. Verify AuditLog recorded tool executions
        async with session_factory() as session:
            rows = (await session.execute(select(AuditLog))).scalars().all()
            tool_names = [r.tool_name for r in rows]
            assert "native_search_files" in tool_names
            assert "native_create_file" in tool_names
    finally:
        await gateway.stop_managed_process()
        await test_engine.dispose()
