"""Windows DPAPI-backed local secret storage for API keys (never logged or exposed)."""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wintypes
import json
import os
import sys
from pathlib import Path


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _dpapi_protect(plaintext: bytes) -> bytes:
    if sys.platform != "win32":
        return base64.b64encode(plaintext)
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    in_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    in_blob = _DataBlob(len(plaintext), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_byte)))
    out_blob = _DataBlob()
    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "AgesOS Secret",
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise OSError(f"CryptProtectData failed (winerr={ctypes.get_last_error()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if sys.platform != "win32":
        return base64.b64decode(ciphertext)
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    in_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    in_blob = _DataBlob(len(ciphertext), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_byte)))
    out_blob = _DataBlob()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise OSError(f"CryptUnprotectData failed (winerr={ctypes.get_last_error()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


class SecretStore:
    """Encrypted local secret store using Windows DPAPI."""

    def __init__(self, store_path: str | Path = "./.aegisos_secrets.json") -> None:
        self._path = Path(store_path)

    def _load_raw(self) -> dict[str, str]:
        if not self._path.exists():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def set_secret(self, name: str, value: str) -> None:
        if not name:
            raise ValueError("Secret name cannot be empty")
        data = self._load_raw()
        protected = _dpapi_protect(value.encode("utf-8"))
        data[name] = base64.b64encode(protected).decode("ascii")
        self._path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def get_secret(self, name: str, env_fallback: str | None = None) -> str | None:
        data = self._load_raw()
        encoded = data.get(name)
        if encoded:
            try:
                raw = base64.b64decode(encoded)
                return _dpapi_unprotect(raw).decode("utf-8")
            except Exception:
                return None
        if env_fallback:
            val = os.environ.get(env_fallback)
            if val:
                return val
        return None

    def has_secret(self, name: str, env_fallback: str | None = None) -> bool:
        val = self.get_secret(name, env_fallback=env_fallback)
        return bool(val and val.strip())

    def delete_secret(self, name: str) -> bool:
        data = self._load_raw()
        if name not in data:
            return False
        del data[name]
        self._path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return True


secret_store = SecretStore()
