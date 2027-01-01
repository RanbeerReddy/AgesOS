# Native C++20 Runtime Setup Guide (Windows 11)

## Prerequisites
- Visual Studio 2022 Build Tools (MSVC C++20)
- CMake >= 3.24

## Build & Test
```powershell
cmake -S native -B native/build -G "Visual Studio 17 2022" -A x64
cmake --build native/build --config Release
ctest --test-dir native/build -C Release --output-on-failure
```

## Run Standalone
```powershell
.\native\build\Release\aegisos_native.exe --pipe \\.\pipe\aegisos_native_ipc
```
