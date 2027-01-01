"""Python client and gateway for the AgesOS C++20 Native Runtime."""

from aegisos.native.gateway import NativeGateway, native_gateway
from aegisos.native.ipc import (
    IpcErrorModel,
    IpcRequestModel,
    IpcResponseModel,
    NamedPipeClient,
    NativeIpcError,
)

__all__ = [
    "IpcErrorModel",
    "IpcRequestModel",
    "IpcResponseModel",
    "NamedPipeClient",
    "NativeGateway",
    "NativeIpcError",
    "native_gateway",
]
