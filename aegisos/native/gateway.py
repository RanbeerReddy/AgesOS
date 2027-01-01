"""High-level async gateway for invoking C++20 native runtime operations."""

from __future__ import annotations

import logging
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from aegisos.config import settings
from aegisos.native.ipc import NamedPipeClient, NativeIpcError

logger = logging.getLogger(__name__)


class NativeGateway:
    """Manages connection, lifecycle, and structured calls to aegisos_native."""

    def __init__(
        self,
        pipe_name: str | None = None,
        auth_token: str | None = None,
        timeout_seconds: float | None = None,
        executable_path: str | None = None,
    ) -> None:
        self.pipe_name = pipe_name or settings.native_pipe_name
        self._auth_token = auth_token if auth_token is not None else (settings.native_auth_token or "")
        self.timeout_seconds = (
            settings.native_timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        self.executable_path = executable_path or settings.native_executable_path
        self._client = NamedPipeClient(
            pipe_name=self.pipe_name,
            auth_token=self._auth_token,
        )
        self._process: subprocess.Popen[bytes] | None = None

    @property
    def is_connected(self) -> bool:
        return self._client.is_connected

    async def start_managed_process(self) -> None:
        """Start the C++ native runtime subprocess if not already running."""
        if self._process is not None and self._process.poll() is None:
            return
        exe = Path(self.executable_path)
        if not exe.exists():
            raise NativeIpcError(
                f"Native runtime executable not found: {exe}",
                code="NOT_FOUND",
            )
        cmd = [str(exe), "--pipe", self.pipe_name]
        if self._auth_token:
            cmd.extend(["--auth-token", self._auth_token])
        self._process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        logger.info("Started managed native runtime pid=%s pipe=%s", self._process.pid, self.pipe_name)

    async def stop_managed_process(self) -> None:
        """Gracefully shut down the managed native runtime subprocess."""
        if self._process is None:
            await self._client.close()
            return
        try:
            if self._process.poll() is None:
                try:
                    await self.call("runtime.shutdown", {}, timeout_seconds=2.0)
                except Exception:
                    pass
                self._process.terminate()
                self._process.wait(timeout=3.0)
        except Exception:
            if self._process.poll() is None:
                self._process.kill()
        finally:
            self._process = None
            await self._client.close()

    async def call(
        self,
        operation: str,
        arguments: dict[str, Any] | None = None,
        *,
        capability_grant: dict[str, Any] | None = None,
        timeout_seconds: float | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        req_id = request_id or uuid.uuid4().hex
        timeout = self.timeout_seconds if timeout_seconds is None else timeout_seconds
        try:
            resp = await self._client.send(
                operation,
                arguments or {},
                request_id=req_id,
                capability_grant=capability_grant,
                timeout_seconds=timeout,
            )
        except TimeoutError as exc:
            try:
                await self._client.send(
                    "runtime.cancel",
                    {"target_request_id": req_id},
                    timeout_seconds=2.0,
                )
            except Exception:
                pass
            raise NativeIpcError(
                f"Native operation '{operation}' timed out after {timeout}s",
                code="TIMEOUT",
            ) from exc

        if not resp.success:
            err = resp.error
            raise NativeIpcError(
                err.message if err else "Native operation failed",
                code=err.code if err else "INTERNAL_ERROR",
                detail=err.detail if err else None,
            )
        return resp.data or {}

    async def ping(self) -> bool:
        data = await self.call("runtime.ping", {}, timeout_seconds=5.0)
        return bool(data.get("pong", False))

    async def health_check(self) -> dict[str, Any]:
        started = time.monotonic()
        try:
            report = await self.call("runtime.health", {}, timeout_seconds=5.0)
            latency_ms = round((time.monotonic() - started) * 1000.0, 2)
            return {
                "connected": True,
                "pipe_name": self.pipe_name,
                "latency_ms": latency_ms,
                **report,
            }
        except NativeIpcError as exc:
            return {
                "connected": False,
                "pipe_name": self.pipe_name,
                "error": exc.message,
                "error_code": exc.code,
            }

    async def close(self) -> None:
        await self._client.close()


native_gateway = NativeGateway()
