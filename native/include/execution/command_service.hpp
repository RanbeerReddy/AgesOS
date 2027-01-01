#pragma once

#include "core/cancellation.hpp"
#include "core/error.hpp"
#include "core/service.hpp"
#include "ipc/protocol.hpp"

#include <nlohmann/json.hpp>
#include <string>
#include <unordered_set>

namespace aegisos::execution {

class CommandExecutionService : public core::INativeService {
public:
    CommandExecutionService();

    [[nodiscard]] std::string name() const override { return "command_execution"; }
    [[nodiscard]] core::Result<void> initialize() override;
    void shutdown() noexcept override;
    [[nodiscard]] core::ServiceHealth health_check() const override;

    void register_handlers(ipc::OperationDispatcher& dispatcher);

    [[nodiscard]] core::Result<nlohmann::json> execute_command(
        const nlohmann::json& args,
        const nlohmann::json& grant,
        const core::CancellationToken& cancel) const;

private:
    [[nodiscard]] bool is_allowed_executable(const std::string& exe) const;
    [[nodiscard]] static bool is_sensitive_executable(const std::string& exe);

    std::unordered_set<std::string> allowed_executables_;
    bool initialized_{false};
};

}  // namespace aegisos::execution
