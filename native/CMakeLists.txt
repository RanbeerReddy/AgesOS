cmake_minimum_required(VERSION 3.24)
project(aegisos_native VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(MSVC)
    add_compile_options(/W4 /WX- /utf-8 /EHsc)
    add_compile_definitions(_UNICODE UNICODE WIN32_LEAN_AND_MEAN NOMINMAX _CRT_SECURE_NO_WARNINGS)
endif()

include(FetchContent)

FetchContent_Declare(
    nlohmann_json
    GIT_REPOSITORY https://github.com/nlohmann/json.git
    GIT_TAG v3.11.3
)

FetchContent_Declare(
    spdlog
    GIT_REPOSITORY https://github.com/gabime/spdlog.git
    GIT_TAG v1.15.0
)

FetchContent_Declare(
    googletest
    GIT_REPOSITORY https://github.com/google/googletest.git
    GIT_TAG v1.15.2
)
set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)

FetchContent_MakeAvailable(nlohmann_json spdlog googletest)

add_library(aegisos_native_core STATIC
    src/core/config.cpp
    src/core/logger.cpp
    src/core/runtime.cpp
    src/ipc/protocol.cpp
    src/ipc/pipe_server.cpp
    src/filesystem/filesystem_service.cpp
    src/process/process_service.cpp
    src/security/capability_validator.cpp
    src/system/system_monitor.cpp
    src/desktop/desktop_service.cpp
    src/execution/command_service.cpp
)

target_include_directories(aegisos_native_core
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_link_libraries(aegisos_native_core
    PUBLIC
        nlohmann_json::nlohmann_json
        spdlog::spdlog
)

if(WIN32)
    target_link_libraries(aegisos_native_core PUBLIC advapi32 user32 gdi32 psapi iphlpapi ws2_32)
endif()

add_executable(aegisos_native
    src/main.cpp
)

target_link_libraries(aegisos_native
    PRIVATE
        aegisos_native_core
)

enable_testing()

add_executable(aegisos_native_tests
    tests/test_runtime_core.cpp
    tests/test_ipc.cpp
    tests/test_filesystem.cpp
    tests/test_process.cpp
    tests/test_security.cpp
    tests/test_system_monitor.cpp
    tests/test_desktop.cpp
    tests/test_command.cpp
)

target_link_libraries(aegisos_native_tests
    PRIVATE
        aegisos_native_core
        GTest::gtest_main
)

include(GoogleTest)
gtest_discover_tests(aegisos_native_tests)
