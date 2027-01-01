#pragma once

#include "core/error.hpp"
#include "ipc/protocol.hpp"

#include <cstdint>
#include <mutex>
#include <nlohmann/json.hpp>
#include <optional>
#include <string>
#include <unordered_map>
#include <unordered_set>

namespace aegisos::security {

class CapabilityValidator {
public:
    explicit CapabilityValidator(bool enforce_grants = true);

    void set_enforce_grants(bool enforce) noexcept { enforce_grants_ = enforce; }
    [[nodiscard]] bool enforce_grants() const noexcept { return enforce_grants_; }

    [[nodiscard]] static std::optional<std::string> required_capability(
        const std::string& operation);

    [[nodiscard]] core::Result<void> authorize(const ipc::IpcRequest& req);
    void revoke_grant(const std::string& grant_id);
    [[nodiscard]] bool is_revoked(const std::string& grant_id) const;
    [[nodiscard]] bool is_consumed(const std::string& grant_id) const;

private:
    bool enforce_grants_{true};
    mutable std::mutex mutex_;
    std::unordered_set<std::string> revoked_grants_;
    std::unordered_set<std::string> consumed_single_use_grants_;
};

}  // namespace aegisos::security
