# Python ↔ C++ IPC Architecture

## Transport
AgesOS uses **Windows Named Pipes** (`\\.\pipe\aegisos_native_ipc` by default) with a 4-byte little-endian unsigned length prefix followed by a UTF-8 JSON payload.

## Security Controls
- **Pipe DACL:** Created with `ConvertStringSecurityDescriptorToSecurityDescriptorW("D:(A;;GA;;;OW)(A;;GA;;;BA)(A;;GA;;;SY)")` so only the owning user, Administrators, and SYSTEM can connect.
- **Token Authentication:** Constant-time comparison of `auth_token` (`AEGISOS_NATIVE_TOKEN` / `--auth-token`).
- **Size Limits:** Enforces `max_message_bytes` (default 1 MiB) before allocating/parsing payloads.
- **Deduplication:** Bounded `dedup_cache_size` rejects replayed `request_id`s with `ALREADY_EXISTS`.
- **Cancellation & Timeouts:** Python `NativeGateway` sends `runtime.cancel` on timeout.

## Message Format (`version: "1.0"`)
Request:
```json
{
  "version": "1.0",
  "request_id": "unique-request-id",
  "operation": "filesystem.list_directory",
  "arguments": { "path": "C:\\Users\\Example\\Projects" },
  "auth_token": "...",
  "capability_grant": { "grant_id": "...", "capabilities": ["filesystem.read"], "expires_at": 1799999999 },
  "timeout_ms": 30000
}
```
Response:
```json
{
  "version": "1.0",
  "request_id": "unique-request-id",
  "success": true,
  "data": { "entries": [] },
  "error": null
}
```
