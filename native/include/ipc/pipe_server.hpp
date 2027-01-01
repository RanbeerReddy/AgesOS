#pragma once

#include "core/cancellation.hpp"
#include "core/error.hpp"
#include "core/service.hpp"
#include "ipc/protocol.hpp"

#include <atomic>
#include <cstdint>
#include <deque>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace aegisos::ipc {

struct PipeServerConfig {
    std::string pipe_name{R"(\\.\pipe\aegisos_native_ipc)"};
    std::string auth_token;
    std::size_t max_message_bytes{1024 * 1024};
    std::size_t max_concurrent_connections{16};
    std::size_t dedup_cache_size{1024};
};

class NamedPipeServer : public core::INativeService {
public:
    NamedPipeServer(PipeServerConfig config, std::shared_ptr<OperationDispatcher> dispatcher);
    ~NamedPipeServer() override;

    NamedPipeServer(const NamedPipeServer&) = delete;
    NamedPipeServer& operator=(const NamedPipeServer&) = delete;

    [[nodiscard]] std::string name() const override { return "ipc_pipe_server"; }
    [[nodiscard]] core::Result<void> initialize() override;
    void shutdown() noexcept override;
    [[nodiscard]] core::ServiceHealth health_check() const override;

    [[nodiscard]] bool cancel_request(const std::string& request_id);
    [[nodiscard]] std::uint64_t total_requests() const noexcept {
        return total_requests_.load(std::memory_order_relaxed);
    }

private:
    void accept_loop();
    void handle_client(void* pipe_handle);
    bool check_and_record_request_id(const std::string& request_id);
    static bool constant_time_equals(const std::string& a, const std::string& b) noexcept;

    PipeServerConfig config_;
    std::shared_ptr<OperationDispatcher> dispatcher_;

    std::atomic<bool> running_{false};
    std::atomic<std::size_t> active_connections_{0};
    std::atomic<std::uint64_t> total_requests_{0};
    std::thread accept_thread_;

    mutable std::mutex inflight_mutex_;
    std::unordered_map<std::string, core::CancellationSource> inflight_cancellations_;

    std::mutex dedup_mutex_;
    std::deque<std::string> dedup_order_;
    std::unordered_set<std::string> dedup_set_;

    std::mutex workers_mutex_;
    std::vector<std::thread> workers_;
};

}  // namespace aegisos::ipc
