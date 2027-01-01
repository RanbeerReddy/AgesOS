#pragma once

#include "core/cancellation.hpp"
#include "core/error.hpp"

#include <nlohmann/json.hpp>
#include <string>

namespace aegisos::core {

enum class ServiceState {
    Registered,
    Running,
    Degraded,
    Stopped,
    Failed
};

[[nodiscard]] inline const char* to_string(ServiceState state) noexcept {
    switch (state) {
        case ServiceState::Registered: return "REGISTERED";
        case ServiceState::Running: return "RUNNING";
        case ServiceState::Degraded: return "DEGRADED";
        case ServiceState::Stopped: return "STOPPED";
        case ServiceState::Failed: return "FAILED";
    }
    return "UNKNOWN";
}

struct ServiceHealth {
    std::string name;
    ServiceState state{ServiceState::Registered};
    bool healthy{false};
    std::string message;
    nlohmann::json details{nlohmann::json::object()};

    [[nodiscard]] nlohmann::json to_json() const {
        return {
            {"name", name},
            {"state", to_string(state)},
            {"healthy", healthy},
            {"message", message},
            {"details", details}
        };
    }
};

class INativeService {
public:
    virtual ~INativeService() = default;

    [[nodiscard]] virtual std::string name() const = 0;
    [[nodiscard]] virtual Result<void> initialize() = 0;
    virtual void shutdown() noexcept = 0;
    [[nodiscard]] virtual ServiceHealth health_check() const = 0;
};

}  // namespace aegisos::core
