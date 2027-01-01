# C++20 Native Runtime Architecture

## Overview
`aegisos_native` is a modular C++20 Windows 11 runtime subsystem located in `native/`. It complements the existing Linux Docker sandbox supervisor (`native/supervisor.cpp`) without replacing it.

## Core Components
- **`NativeRuntime` (`include/core/runtime.hpp`):** Manages service registration, initialization, health aggregation (`health_report()`), cancellation propagation (`CancellationSource` / `CancellationToken`), and reverse-order graceful shutdown.
- **Service Isolation:** Each subsystem implements `INativeService` (`initialize()`, `shutdown()`, `health_check()`). Exceptions or initialization failures in one service mark that service `FAILED` and transition the runtime to `DEGRADED` rather than crashing the process.
- **Structured Logging (`include/core/logger.hpp`):** `spdlog` console/file sinks with structured JSON event logging (`Logger::log_event`).
- **Configuration (`include/core/config.hpp`):** Validated `RuntimeConfig` loaded from JSON or CLI flags (`--pipe`, `--auth-token`, `--config`, `--health-check`).

## Subsystems
1. **IPC (`ipc::NamedPipeServer`, `ipc::OperationDispatcher`)**
2. **Security (`security::CapabilityValidator`)**
3. **Filesystem (`filesystem::FilesystemService`, `filesystem::PathValidator`)**
4. **Process Management (`process::ProcessService`)**
5. **System Monitoring (`system::SystemMonitorService`)**
6. **Desktop & Input (`desktop::DesktopService`)**
7. **Command Execution (`execution::CommandExecutionService`)**
