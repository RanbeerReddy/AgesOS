#pragma once

#include "core/cancellation.hpp"
#include "core/error.hpp"
#include "core/service.hpp"
#include "ipc/protocol.hpp"

#include <nlohmann/json.hpp>

namespace aegisos::desktop {

class DesktopService : public core::INativeService {
public:
    DesktopService() = default;

    [[nodiscard]] std::string name() const override { return "desktop"; }
    [[nodiscard]] core::Result<void> initialize() override;
    void shutdown() noexcept override;
    [[nodiscard]] core::ServiceHealth health_check() const override;

    void register_handlers(ipc::OperationDispatcher& dispatcher);

    [[nodiscard]] core::Result<nlohmann::json> list_windows(const nlohmann::json& args) const;
    [[nodiscard]] core::Result<nlohmann::json> window_info(const nlohmann::json& args) const;
    [[nodiscard]] core::Result<nlohmann::json> control_window(
        const nlohmann::json& args,
        const nlohmann::json& grant,
        int show_cmd,
        bool focus_only = false) const;
    [[nodiscard]] core::Result<nlohmann::json> capture_screenshot(
        const nlohmann::json& args, const nlohmann::json& grant) const;
    [[nodiscard]] core::Result<nlohmann::json> send_input_sequence(
        const nlohmann::json& args,
        const nlohmann::json& grant,
        const core::CancellationToken& cancel) const;

private:
    bool initialized_{false};
};

}  // namespace aegisos::desktop
