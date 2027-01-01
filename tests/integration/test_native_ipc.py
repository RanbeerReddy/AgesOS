"""Integration tests for Python <-> C++ Windows Named Pipe IPC."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

from aegisos.native.gateway import NativeGateway
from aegisos.native.ipc import NativeIpcError

NATIVE_EXE = Path("native/build/Release/aegisos_native.exe")


@pytest.mark.skipif(
    sys.platform != "win32" or not NATIVE_EXE.exists(),
    reason="Windows native runtime executable not built",
)
@pytest.mark.asyncio
async def test_python_cpp_named_pipe_roundtrip_and_auth() -> None:
    pipe_name = rf"\\.\pipe\aegisos_py_test_{os.getpid()}"
    token = "test-ipc-secret-token"
    gateway = NativeGateway(
        pipe_name=pipe_name,
        auth_token=token,
        executable_path=str(NATIVE_EXE),
    )

    await gateway.start_managed_process()
    try:
        # Wait briefly for pipe server startup
        for _ in range(25):
            try:
                if await gateway.ping():
                    break
            except NativeIpcError:
                await asyncio.sleep(0.1)
        else:
            pytest.fail("Native runtime pipe server did not become ready")

        health = await gateway.health_check()
        assert health["connected"] is True
        assert health["runtime_state"] == "RUNNING"

        # Unknown operation returns structured SERVICE_NOT_FOUND
        with pytest.raises(NativeIpcError) as exc_info:
            await gateway.call("unknown.operation", {})
        assert exc_info.value.code == "SERVICE_NOT_FOUND"

        # Invalid auth token is rejected
        bad_gateway = NativeGateway(pipe_name=pipe_name, auth_token="wrong-token")
        with pytest.raises(NativeIpcError) as auth_exc:
            await bad_gateway.call("runtime.ping", {})
        assert auth_exc.value.code == "PERMISSION_DENIED"
        await bad_gateway.close()
    finally:
        await gateway.stop_managed_process()
