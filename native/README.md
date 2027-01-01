# AgesOS Native C++20 Runtime

## Overview
This directory contains:
- `supervisor.cpp` — POSIX sandbox supervisor compiled inside [docker/Dockerfile.sandbox](../docker/Dockerfile.sandbox) (Linux container use only).
- `CMakeLists.txt`, `include/`, `src/`, `tests/` — Windows 11 C++20 Native Runtime (`aegisos_native`).

## Build & Test (Windows 11)

```powershell
cmake -S native -B native/build -G "Visual Studio 17 2022" -A x64
cmake --build native/build --config Release
ctest --test-dir native/build -C Release --output-on-failure
```

## Health Check CLI

```powershell
.\native\build\Release\aegisos_native.exe --health-check
```
