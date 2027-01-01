#include "core/runtime.hpp"
#include "ipc/pipe_server.hpp"
#include "ipc/protocol.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Windows.h>
#include <gtest/gtest.h>

#include <chrono>
#include <cstdint>
#include <cstring>
#include <memory>
#include <string>
#include <thread>

namespace {

using namespace aegisos::core;
using namespace aegisos::ipc;

std::wstring utf8_to_wide(const std::string& str) {
    int needed = MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), nullptr, 0);
    std::wstring wide(static_cast<std::size_t>(needed), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), wide.data(), needed);
    return wide;
}

bool send_raw_frame(HANDLE pipe, const std::string& payload) {
    const auto len = static_cast<std::uint32_t>(payload.size());
    DWORD written = 0;
    if (!WriteFile(pipe, &len, sizeof(len), &written, nullptr) || written != sizeof(len)) {
        return false;
    }
    if (!WriteFile(pipe, payload.data(), len, &written, nullptr) || written != len) {
        return false;
    }
    return true;
}

nlohmann::json read_frame(HANDLE pipe) {
    std::uint32_t len = 0;
    DWORD read_bytes = 0;
    if (!ReadFile(pipe, &len, sizeof(len), &read_bytes, nullptr) || read_bytes != sizeof(len)) {
        return {};
    }
    std::string buf(len, '\0');
    std::size_t total = 0;
    while (total < len) {
        DWORD chunk = 0;
        if (!ReadFile(pipe, buf.data() + total, len - static_cast<DWORD>(total), &chunk, nullptr) || chunk == 0) {
            return {};
        }
        total += chunk;
    }
    return nlohmann::json::parse(buf);
}

TEST(IpcProtocolTest, ValidatesVersionAndRequiredFields) {
    auto bad_ver = IpcRequest::from_json({
        {"version", "2.0"},
        {"request_id", "req-1"},
        {"operation", "runtime.ping"}
    });
    EXPECT_TRUE(bad_ver.is_err());

    auto missing_op = IpcRequest::from_json({
        {"version", "1.0"},
        {"request_id", "req-1"}
    });
    EXPECT_TRUE(missing_op.is_err());

    auto ok = IpcRequest::from_json({
        {"version", "1.0"},
        {"request_id", "req-1"},
        {"operation", "runtime.ping"},
        {"arguments", {{"a", 1}}}
    });
    ASSERT_TRUE(ok.is_ok());
    EXPECT_EQ(ok.value().operation, "runtime.ping");
}

TEST(IpcPipeServerTest, RoundTripAuthAndDuplicateProtection) {
    const std::string pipe_name =
        R"(\\.\pipe\aegisos_test_ipc_)" + std::to_string(GetCurrentProcessId());

    auto dispatcher = std::make_shared<OperationDispatcher>();
    dispatcher->register_handler("echo", [](const IpcRequest& req, const CancellationToken&) {
        return Result<nlohmann::json>::ok({{"echo", req.arguments}});
    });

    PipeServerConfig cfg;
    cfg.pipe_name = pipe_name;
    cfg.auth_token = "secret-test-token";
    cfg.max_message_bytes = 4096;

    NamedPipeServer server(cfg, dispatcher);
    ASSERT_TRUE(server.initialize().is_ok());

    const std::wstring wpipe = utf8_to_wide(pipe_name);
    HANDLE client = INVALID_HANDLE_VALUE;
    for (int i = 0; i < 30; ++i) {
        client = CreateFileW(wpipe.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, 0, nullptr);
        if (client != INVALID_HANDLE_VALUE) break;
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
    }
    ASSERT_NE(client, INVALID_HANDLE_VALUE);

    // 1. Unauthorized request rejected
    ASSERT_TRUE(send_raw_frame(client, nlohmann::json({
        {"version", "1.0"},
        {"request_id", "req-unauth"},
        {"operation", "echo"},
        {"auth_token", "wrong"}
    }).dump()));
    auto resp1 = read_frame(client);
    EXPECT_FALSE(resp1["success"].get<bool>());
    EXPECT_EQ(resp1["error"]["code"], "PERMISSION_DENIED");

    // 2. Authorized request succeeds
    ASSERT_TRUE(send_raw_frame(client, nlohmann::json({
        {"version", "1.0"},
        {"request_id", "req-ok-1"},
        {"operation", "echo"},
        {"arguments", {{"msg", "hello"}}},
        {"auth_token", "secret-test-token"}
    }).dump()));
    auto resp2 = read_frame(client);
    EXPECT_TRUE(resp2["success"].get<bool>());
    EXPECT_EQ(resp2["data"]["echo"]["msg"], "hello");

    // 3. Duplicate request_id rejected
    ASSERT_TRUE(send_raw_frame(client, nlohmann::json({
        {"version", "1.0"},
        {"request_id", "req-ok-1"},
        {"operation", "echo"},
        {"auth_token", "secret-test-token"}
    }).dump()));
    auto resp3 = read_frame(client);
    EXPECT_FALSE(resp3["success"].get<bool>());
    EXPECT_EQ(resp3["error"]["code"], "ALREADY_EXISTS");

    // 4. Unknown operation returns SERVICE_NOT_FOUND
    ASSERT_TRUE(send_raw_frame(client, nlohmann::json({
        {"version", "1.0"},
        {"request_id", "req-unknown"},
        {"operation", "nonexistent.op"},
        {"auth_token", "secret-test-token"}
    }).dump()));
    auto resp4 = read_frame(client);
    EXPECT_FALSE(resp4["success"].get<bool>());
    EXPECT_EQ(resp4["error"]["code"], "SERVICE_NOT_FOUND");

    CloseHandle(client);
    server.shutdown();
}

}  // namespace
