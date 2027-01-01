#pragma once

#include "core/cancellation.hpp"
#include "core/error.hpp"
#include "core/service.hpp"
#include "ipc/protocol.hpp"

#include <cstdint>
#include <mutex>
#include <nlohmann/json.hpp>
#include <string>
#include <unordered_map>

namespace aegisos::process {

class ProcessService : public core::INativeService {
public:
    ProcessService() = default;
    ~ProcessService() override;

    [[nodiscard]] std::string name() const override { return "process"; }
    [[nodiscard]] core::Result<void> initialize() override;
    void shutdown() noexcept override;
    [[nodiscard]] core::ServiceHealth health_check() const override;

    void register_handlers(ipc::OperationDispatcher& dispatcher);

    [[nodiscard]] core::Result<nlohmann::json> list_processes(const nlohmann::json& args) const;
    [[nodiscard]] core::Result<nlohmann::json> get_process_details(const nlohmann::json& args) const;
    [[nodiscard]] core::Result<nlohmann::json> launch_process(
        const nlohmann::json& args,
        const nlohmann::json& grant,
        const core::CancellationToken& cancel);
    [[nodiscard]] core::Result<nlohmann::json> terminate_process(
        const nlohmann::json& args, const nlohmann::json& grant);

private:
    struct ManagedProcess {
        std::uint32_t pid{0};
        void* process_handle{nullptr};
        void* job_handle{nullptr};
        std::string executable;
    };

    static bool is_protected_process(std::uint32_t pid, const std::string& exe_name);

    mutable std::mutex mutex_;
    std::unordered_map<std::uint32_t, ManagedProcess> managed_;
    bool initialized_{false};
};

}  // namespace aegisos::process
