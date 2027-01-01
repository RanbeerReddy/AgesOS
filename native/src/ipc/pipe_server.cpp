#include "ipc/pipe_server.hpp"

#include "core/logger.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Windows.h>
#include <sddl.h>

#include <algorithm>
#include <cstring>
#include <vector>

namespace aegisos::ipc {

namespace {

std::wstring utf8_to_wide(const std::string& str) {
    if (str.empty()) return {};
    int needed = MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), nullptr, 0);
    if (needed <= 0) return {};
    std::wstring wide(static_cast<std::size_t>(needed), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), wide.data(), needed);
    return wide;
}

struct ScopedSecurityDescriptor {
    PSECURITY_DESCRIPTOR sd{nullptr};
    ~ScopedSecurityDescriptor() {
        if (sd != nullptr) {
            LocalFree(sd);
        }
    }
};

struct ScopedHandle {
    HANDLE handle{INVALID_HANDLE_VALUE};
    ~ScopedHandle() {
        if (handle != INVALID_HANDLE_VALUE && handle != nullptr) {
            CloseHandle(handle);
        }
    }
};

bool read_exact(HANDLE pipe, void* buffer, std::size_t bytes) {
    auto* ptr = static_cast<std::uint8_t*>(buffer);
    std::size_t remaining = bytes;
    while (remaining > 0) {
        DWORD chunk = static_cast<DWORD>(std::min<std::size_t>(remaining, 65536));
        DWORD read_bytes = 0;
        if (!ReadFile(pipe, ptr, chunk, &read_bytes, nullptr)) {
            return false;
        }
        if (read_bytes == 0) {
            return false;
        }
        ptr += read_bytes;
        remaining -= read_bytes;
    }
    return true;
}

bool write_exact(HANDLE pipe, const void* buffer, std::size_t bytes) {
    const auto* ptr = static_cast<const std::uint8_t*>(buffer);
    std::size_t remaining = bytes;
    while (remaining > 0) {
        DWORD chunk = static_cast<DWORD>(std::min<std::size_t>(remaining, 65536));
        DWORD written = 0;
        if (!WriteFile(pipe, ptr, chunk, &written, nullptr)) {
            return false;
        }
        if (written == 0) {
            return false;
        }
        ptr += written;
        remaining -= written;
    }
    return true;
}

bool write_framed_response(HANDLE pipe, const IpcResponse& resp) {
    const std::string payload = resp.to_json().dump();
    const std::uint32_t length = static_cast<std::uint32_t>(payload.size());
    if (!write_exact(pipe, &length, sizeof(length))) {
        return false;
    }
    if (!write_exact(pipe, payload.data(), payload.size())) {
        return false;
    }
    FlushFileBuffers(pipe);
    return true;
}

}  // namespace

NamedPipeServer::NamedPipeServer(PipeServerConfig config,
                                 std::shared_ptr<OperationDispatcher> dispatcher)
    : config_(std::move(config)), dispatcher_(std::move(dispatcher)) {}

NamedPipeServer::~NamedPipeServer() {
    shutdown();
}

core::Result<void> NamedPipeServer::initialize() {
    if (running_.load(std::memory_order_acquire)) {
        return core::Result<void>::err(
            core::ErrorCode::AlreadyInitialized, "NamedPipeServer already running");
    }
    if (config_.pipe_name.empty()) {
        return core::Result<void>::err(
            core::ErrorCode::InvalidConfig, "Pipe name cannot be empty");
    }
    if (!dispatcher_) {
        return core::Result<void>::err(
            core::ErrorCode::InvalidArgument, "OperationDispatcher cannot be null");
    }

    running_.store(true, std::memory_order_release);
    accept_thread_ = std::thread(&NamedPipeServer::accept_loop, this);
    core::Logger::log_event("ipc", "pipe_server_started", {{"pipe_name", config_.pipe_name}});
    return core::Result<void>::ok();
}

void NamedPipeServer::shutdown() noexcept {
    bool expected = true;
    if (!running_.compare_exchange_strong(expected, false, std::memory_order_acq_rel)) {
        return;
    }

    // Wake up blocking ConnectNamedPipe by briefly connecting a client handle.
    const std::wstring wide_pipe = utf8_to_wide(config_.pipe_name);
    HANDLE wake = CreateFileW(
        wide_pipe.c_str(),
        GENERIC_READ | GENERIC_WRITE,
        0,
        nullptr,
        OPEN_EXISTING,
        0,
        nullptr);
    if (wake != INVALID_HANDLE_VALUE) {
        CloseHandle(wake);
    }

    if (accept_thread_.joinable()) {
        accept_thread_.join();
    }

    std::vector<std::thread> to_join;
    {
        std::lock_guard<std::mutex> lock(workers_mutex_);
        to_join.swap(workers_);
    }
    for (auto& t : to_join) {
        if (t.joinable()) {
            t.join();
        }
    }

    core::Logger::log_event("ipc", "pipe_server_stopped");
}

core::ServiceHealth NamedPipeServer::health_check() const {
    const bool is_running = running_.load(std::memory_order_acquire);
    return core::ServiceHealth{
        name(),
        is_running ? core::ServiceState::Running : core::ServiceState::Stopped,
        is_running,
        is_running ? "Listening on Named Pipe" : "Stopped",
        {
            {"pipe_name", config_.pipe_name},
            {"active_connections", active_connections_.load(std::memory_order_relaxed)},
            {"total_requests", total_requests_.load(std::memory_order_relaxed)}
        }
    };
}

bool NamedPipeServer::cancel_request(const std::string& request_id) {
    std::lock_guard<std::mutex> lock(inflight_mutex_);
    auto it = inflight_cancellations_.find(request_id);
    if (it == inflight_cancellations_.end()) {
        return false;
    }
    it->second.cancel();
    return true;
}

bool NamedPipeServer::constant_time_equals(const std::string& a, const std::string& b) noexcept {
    if (a.size() != b.size()) {
        return false;
    }
    volatile unsigned char diff = 0;
    for (std::size_t i = 0; i < a.size(); ++i) {
        diff |= static_cast<unsigned char>(a[i]) ^ static_cast<unsigned char>(b[i]);
    }
    return diff == 0;
}

bool NamedPipeServer::check_and_record_request_id(const std::string& request_id) {
    std::lock_guard<std::mutex> lock(dedup_mutex_);
    if (dedup_set_.find(request_id) != dedup_set_.end()) {
        return false;
    }
    dedup_set_.insert(request_id);
    dedup_order_.push_back(request_id);
    while (dedup_order_.size() > config_.dedup_cache_size) {
        dedup_set_.erase(dedup_order_.front());
        dedup_order_.pop_front();
    }
    return true;
}

void NamedPipeServer::accept_loop() {
    const std::wstring wide_pipe = utf8_to_wide(config_.pipe_name);

    // Restrict pipe access to Owner, Administrators, and SYSTEM.
    ScopedSecurityDescriptor sec_desc;
    SECURITY_ATTRIBUTES sa{};
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = FALSE;
    if (ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"D:(A;;GA;;;OW)(A;;GA;;;BA)(A;;GA;;;SY)",
            SDDL_REVISION_1,
            &sec_desc.sd,
            nullptr)) {
        sa.lpSecurityDescriptor = sec_desc.sd;
    }

    while (running_.load(std::memory_order_acquire)) {
        HANDLE pipe = CreateNamedPipeW(
            wide_pipe.c_str(),
            PIPE_ACCESS_DUPLEX,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
            PIPE_UNLIMITED_INSTANCES,
            65536,
            65536,
            5000,
            sec_desc.sd ? &sa : nullptr);

        if (pipe == INVALID_HANDLE_VALUE) {
            core::Logger::get()->error("CreateNamedPipeW failed: {}", GetLastError());
            Sleep(100);
            continue;
        }

        BOOL connected = ConnectNamedPipe(pipe, nullptr) ? TRUE : (GetLastError() == ERROR_PIPE_CONNECTED);
        if (!running_.load(std::memory_order_acquire)) {
            DisconnectNamedPipe(pipe);
            CloseHandle(pipe);
            break;
        }
        if (!connected) {
            CloseHandle(pipe);
            continue;
        }

        if (active_connections_.load(std::memory_order_acquire) >= config_.max_concurrent_connections) {
            core::Logger::get()->warn("IPC connection limit reached, rejecting client");
            DisconnectNamedPipe(pipe);
            CloseHandle(pipe);
            continue;
        }

        active_connections_.fetch_add(1, std::memory_order_acq_rel);
        std::lock_guard<std::mutex> lock(workers_mutex_);
        workers_.emplace_back(&NamedPipeServer::handle_client, this, static_cast<void*>(pipe));
    }
}

void NamedPipeServer::handle_client(void* pipe_handle) {
    HANDLE pipe = static_cast<HANDLE>(pipe_handle);
    struct Guard {
        HANDLE h;
        std::atomic<std::size_t>& active;
        ~Guard() {
            DisconnectNamedPipe(h);
            CloseHandle(h);
            active.fetch_sub(1, std::memory_order_acq_rel);
        }
    } guard{pipe, active_connections_};

    while (running_.load(std::memory_order_acquire)) {
        std::uint32_t msg_len = 0;
        if (!read_exact(pipe, &msg_len, sizeof(msg_len))) {
            break;
        }

        if (msg_len == 0 || msg_len > config_.max_message_bytes) {
            write_framed_response(
                pipe,
                IpcResponse::fail(
                    "",
                    core::RuntimeError{
                        core::ErrorCode::MessageTooLarge,
                        "IPC message exceeds max_message_bytes or is empty",
                        {}}));
            break;
        }

        std::string raw(msg_len, '\0');
        if (!read_exact(pipe, raw.data(), msg_len)) {
            break;
        }

        total_requests_.fetch_add(1, std::memory_order_relaxed);

        nlohmann::json parsed;
        try {
            parsed = nlohmann::json::parse(raw);
        } catch (const nlohmann::json::exception& ex) {
            write_framed_response(
                pipe,
                IpcResponse::fail(
                    "",
                    core::RuntimeError{
                        core::ErrorCode::InvalidArgument,
                        "Malformed JSON payload",
                        ex.what()}));
            continue;
        }

        auto req_res = IpcRequest::from_json(parsed);
        if (req_res.is_err()) {
            std::string req_id = parsed.is_object() ? parsed.value("request_id", std::string{}) : std::string{};
            write_framed_response(pipe, IpcResponse::fail(req_id, req_res.error()));
            continue;
        }

        const IpcRequest& req = req_res.value();

        if (!config_.auth_token.empty() && !constant_time_equals(req.auth_token, config_.auth_token)) {
            write_framed_response(
                pipe,
                IpcResponse::fail(
                    req.request_id,
                    core::RuntimeError{
                        core::ErrorCode::PermissionDenied,
                        "Invalid IPC authentication token",
                        {}}));
            continue;
        }

        if (!check_and_record_request_id(req.request_id)) {
            write_framed_response(
                pipe,
                IpcResponse::fail(
                    req.request_id,
                    core::RuntimeError{
                        core::ErrorCode::AlreadyExists,
                        "Duplicate request_id",
                        req.request_id}));
            continue;
        }

        core::CancellationToken token;
        {
            std::lock_guard<std::mutex> lock(inflight_mutex_);
            auto [it, _] = inflight_cancellations_.emplace(
                req.request_id, core::CancellationSource{});
            token = it->second.token();
        }

        IpcResponse resp = dispatcher_->dispatch(req, token);

        {
            std::lock_guard<std::mutex> lock(inflight_mutex_);
            inflight_cancellations_.erase(req.request_id);
        }

        if (!write_framed_response(pipe, resp)) {
            break;
        }
    }
}

}  // namespace aegisos::ipc
