#pragma once

#include "core/cancellation.hpp"
#include "core/config.hpp"
#include "core/error.hpp"
#include "core/service.hpp"

#include <memory>
#include <mutex>
#include <nlohmann/json.hpp>
#include <string>
#include <vector>

namespace aegisos::core {

enum class RuntimeState {
    Uninitialized,
    Running,
    Degraded,
    ShuttingDown,
    Stopped
};

[[nodiscard]] inline const char* to_string(RuntimeState state) noexcept {
    switch (state) {
        case RuntimeState::Uninitialized: return "UNINITIALIZED";
        case RuntimeState::Running: return "RUNNING";
        case RuntimeState::Degraded: return "DEGRADED";
        case RuntimeState::ShuttingDown: return "SHUTTING_DOWN";
        case RuntimeState::Stopped: return "STOPPED";
    }
    return "UNKNOWN";
}

class NativeRuntime {
public:
    explicit NativeRuntime(RuntimeConfig config = {});
    ~NativeRuntime();

    NativeRuntime(const NativeRuntime&) = delete;
    NativeRuntime& operator=(const NativeRuntime&) = delete;

    [[nodiscard]] Result<void> register_service(std::shared_ptr<INativeService> service);
    [[nodiscard]] Result<void> initialize();
    void shutdown() noexcept;

    [[nodiscard]] RuntimeState state() const noexcept;
    [[nodiscard]] const RuntimeConfig& config() const noexcept;
    [[nodiscard]] CancellationToken cancellation_token() const noexcept;
    void request_cancellation() noexcept;

    [[nodiscard]] std::shared_ptr<INativeService> get_service(const std::string& name) const;
    [[nodiscard]] nlohmann::json health_report() const;

private:
    struct ServiceEntry {
        std::shared_ptr<INativeService> service;
        ServiceState state{ServiceState::Registered};
        std::string last_error;
    };

    RuntimeConfig config_;
    mutable std::mutex mutex_;
    RuntimeState state_{RuntimeState::Uninitialized};
    CancellationSource cancellation_;
    std::vector<ServiceEntry> services_;
};

}  // namespace aegisos::core
