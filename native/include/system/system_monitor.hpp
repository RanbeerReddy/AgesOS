#pragma once

#include "core/error.hpp"
#include "core/service.hpp"
#include "ipc/protocol.hpp"

#include <cstdint>
#include <mutex>
#include <nlohmann/json.hpp>

namespace aegisos::system {

class SystemMonitorService : public core::INativeService {
public:
    SystemMonitorService() = default;

    [[nodiscard]] std::string name() const override { return "system_monitor"; }
    [[nodiscard]] core::Result<void> initialize() override;
    void shutdown() noexcept override;
    [[nodiscard]] core::ServiceHealth health_check() const override;

    void register_handlers(ipc::OperationDispatcher& dispatcher);

    [[nodiscard]] core::Result<nlohmann::json> get_metrics();
    [[nodiscard]] core::Result<nlohmann::json> get_system_info() const;

private:
    double sample_cpu_percent();

    mutable std::mutex cpu_mutex_;
    std::uint64_t prev_idle_{0};
    std::uint64_t prev_kernel_{0};
    std::uint64_t prev_user_{0};
    bool has_prev_cpu_{false};
    bool initialized_{false};
};

}  // namespace aegisos::system
