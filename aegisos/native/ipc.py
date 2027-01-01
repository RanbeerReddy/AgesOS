"""Windows Named Pipe IPC client with versioned JSON framing and validation."""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes as wintypes
import json
import os
import struct
import sys
import threading
import uuid
from typing import Any

from pydantic import BaseModel, Field

PROTOCOL_VERSION = "1.0"
DEFAULT_MAX_MESSAGE_BYTES = 1024 * 1024


class NativeIpcError(Exception):
    """Raised when IPC communication or a native operation fails."""

    def __init__(
        self,
        message: str,
        code: str = "IPC_ERROR",
        detail: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


class IpcErrorModel(BaseModel):
    code: str
    message: str
    detail: str | None = None


class IpcRequestModel(BaseModel):
    version: str = PROTOCOL_VERSION
    request_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    operation: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)
    auth_token: str = ""
    capability_grant: dict[str, Any] = Field(default_factory=dict)
    timeout_ms: int = Field(default=30000, gt=0)


class IpcResponseModel(BaseModel):
    version: str = PROTOCOL_VERSION
    request_id: str
    success: bool
    data: dict[str, Any] | None = None
    error: IpcErrorModel | None = None


if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _OPEN_EXISTING = 3

    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _kernel32.CreateFileW.restype = wintypes.HANDLE

    _kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    _kernel32.WaitNamedPipeW.restype = wintypes.BOOL

    _kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    _kernel32.ReadFile.restype = wintypes.BOOL

    _kernel32.WriteFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPCVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    _kernel32.WriteFile.restype = wintypes.BOOL

    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


class NamedPipeClient:
    """Thread-safe Windows Named Pipe client with length-prefixed JSON framing."""

    def __init__(
        self,
        pipe_name: str,
        auth_token: str = "",
        max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES,
    ) -> None:
        self.pipe_name = pipe_name
        self._auth_token = auth_token
        self._max_message_bytes = max_message_bytes
        self._handle: int | None = None
        self._lock = threading.Lock()

    @property
    def is_connected(self) -> bool:
        return self._handle is not None

    def _connect_sync(self, wait_ms: int = 2000) -> None:
        if sys.platform != "win32":
            raise NativeIpcError("Named Pipes are only supported on Windows", code="SYSTEM_ERROR")
        if self._handle is not None:
            return

        _kernel32.WaitNamedPipeW(self.pipe_name, wait_ms)
        handle = _kernel32.CreateFileW(
            self.pipe_name,
            _GENERIC_READ | _GENERIC_WRITE,
            0,
            None,
            _OPEN_EXISTING,
            0,
            None,
        )
        if handle == _INVALID_HANDLE_VALUE or handle == 0:
            err = ctypes.get_last_error()
            raise NativeIpcError(
                f"Failed to connect to named pipe '{self.pipe_name}' (winerr={err})",
                code="IPC_ERROR",
            )
        self._handle = handle

    def _close_sync(self) -> None:
        if self._handle is not None and sys.platform == "win32":
            _kernel32.CloseHandle(self._handle)
            self._handle = None

    def _read_exact_sync(self, nbytes: int) -> bytes:
        assert self._handle is not None
        chunks: list[bytes] = []
        remaining = nbytes
        while remaining > 0:
            buf = ctypes.create_string_buffer(min(remaining, 65536))
            read_count = wintypes.DWORD(0)
            ok = _kernel32.ReadFile(
                self._handle,
                buf,
                len(buf),
                ctypes.byref(read_count),
                None,
            )
            if not ok or read_count.value == 0:
                err = ctypes.get_last_error()
                raise NativeIpcError(f"Pipe read failed (winerr={err})", code="IPC_ERROR")
            chunks.append(buf.raw[: read_count.value])
            remaining -= read_count.value
        return b"".join(chunks)

    def _write_exact_sync(self, data: bytes) -> None:
        assert self._handle is not None
        view = memoryview(data)
        offset = 0
        total = len(data)
        while offset < total:
            chunk = bytes(view[offset : offset + 65536])
            written = wintypes.DWORD(0)
            ok = _kernel32.WriteFile(
                self._handle,
                chunk,
                len(chunk),
                ctypes.byref(written),
                None,
            )
            if not ok or written.value == 0:
                err = ctypes.get_last_error()
                raise NativeIpcError(f"Pipe write failed (winerr={err})", code="IPC_ERROR")
            offset += written.value

    def _send_and_receive_sync(self, request: IpcRequestModel) -> IpcResponseModel:
        payload_bytes = request.model_dump_json().encode("utf-8")
        if len(payload_bytes) > self._max_message_bytes:
            raise NativeIpcError(
                f"IPC request exceeds max_message_bytes ({self._max_message_bytes})",
                code="MESSAGE_TOO_LARGE",
            )

        with self._lock:
            for attempt in range(2):
                try:
                    self._connect_sync()
                    header = struct.pack("<I", len(payload_bytes))
                    self._write_exact_sync(header + payload_bytes)
                    resp_header = self._read_exact_sync(4)
                    (resp_len,) = struct.unpack("<I", resp_header)
                    if resp_len == 0 or resp_len > self._max_message_bytes:
                        raise NativeIpcError(
                            f"Invalid response length: {resp_len}",
                            code="MESSAGE_TOO_LARGE",
                        )
                    resp_bytes = self._read_exact_sync(resp_len)
                    raw_obj = json.loads(resp_bytes.decode("utf-8"))
                    return IpcResponseModel.model_validate(raw_obj)
                except NativeIpcError:
                    self._close_sync()
                    if attempt == 1:
                        raise
            raise NativeIpcError("IPC request failed after reconnect", code="IPC_ERROR")

    async def send(
        self,
        operation: str,
        arguments: dict[str, Any] | None = None,
        *,
        request_id: str | None = None,
        capability_grant: dict[str, Any] | None = None,
        timeout_seconds: float = 30.0,
    ) -> IpcResponseModel:
        req = IpcRequestModel(
            request_id=request_id or uuid.uuid4().hex,
            operation=operation,
            arguments=arguments or {},
            auth_token=self._auth_token or os.environ.get("AEGISOS_NATIVE_TOKEN", ""),
            capability_grant=capability_grant or {},
            timeout_ms=max(1, int(timeout_seconds * 1000)),
        )
        return await asyncio.wait_for(
            asyncio.to_thread(self._send_and_receive_sync, req),
            timeout=timeout_seconds,
        )

    async def close(self) -> None:
        await asyncio.to_thread(self._close_sync)
