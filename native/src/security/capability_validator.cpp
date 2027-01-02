#include "security/capability_validator.hpp"

#include "core/logger.hpp"

#include <algorithm>
#include <chrono>

namespace aegisos::security {

namespace {

std::int64_t current_epoch_seconds() {
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch())
        .count();
}

}  // namespace

CapabilityValidator::CapabilityValidator(bool enforce_grants)
    : enforce_grants_(enforce_grants) {}

std::optional<std::string> CapabilityValidator::required_capability(
    const std::string& operation) {
    if (operation == "runtime.ping" || operation == "runtime.health" ||
        operation == "runtime.cancel" || operation == "runtime.shutdown" ||
        operation == "security.revoke_grant") {
        return std::nullopt;
    }
    if (operation == "filesystem.list_directory" || operation == "filesystem.read_file" ||
        operation == "filesystem.search_files" || operation == "filesystem.get_metadata") {
        return "filesystem.read";
    }
    if (operation == "filesystem.create_file" || operation == "filesystem.create_directory" ||
        operation == "filesystem.write_file" || operation == "filesystem.copy_file" ||
        operation == "filesystem.move_file" || operation == "filesystem.rename_file") {
        return "filesystem.write";
    }
    if (operation == "filesystem.delete_file") {
        return "filesystem.delete";
    }
    if (operation == "process.list" || operation == "process.details") {
        return "process.list";
    }
    if (operation == "process.launch") {
        return "process.launch";
    }
    if (operation == "process.terminate") {
        return "process.terminate";
    }
    if (operation == "system.monitor" || operation == "system.info") {
        return "system.monitor";
    }
    if (operation == "desktop.windows.list" || operation == "desktop.windows.info") {
        return "desktop.window.read";
    }
    if (operation == "desktop.windows.focus" || operation == "desktop.windows.minimize" ||
        operation == "desktop.windows.maximize" || operation == "desktop.windows.restore" ||
        operation == "desktop.uia.action") {
        return "desktop.window.control";
    }
    if (operation == "desktop.screenshot") {
        return "desktop.screenshot";
    }
    if (operation == "desktop.input") {
        return "desktop.input";
    }
    if (operation == "command.execute") {
        return "command.execute";
    }
    return std::nullopt;
}

core::Result<void> CapabilityValidator::authorize(const ipc::IpcRequest& req) {
    const auto req_cap = required_capability(req.operation);
    if (!req_cap.has_value()) {
        return core::Result<void>::ok();
    }
    if (!enforce_grants_) {
        return core::Result<void>::ok();
    }

    const auto& grant = req.capability_grant;
    if (!grant.is_object() || grant.empty()) {
        return core::Result<void>::err(
            core::ErrorCode::PermissionDenied,
            "Missing capability_grant for operation: " + req.operation,
            *req_cap);
    }

    const std::string grant_id = grant.value("grant_id", std::string{});
    if (grant_id.empty()) {
        return core::Result<void>::err(
            core::ErrorCode::PermissionDenied,
            "capability_grant missing grant_id");
    }

    if (grant.value("revoked", false)) {
        return core::Result<void>::err(
            core::ErrorCode::PermissionDenied,
            "Capability grant is marked revoked",
            grant_id);
    }

    if (grant.contains("expires_at") && grant["expires_at"].is_number()) {
        const std::int64_t expires_at = grant["expires_at"].get<std::int64_t>();
        if (expires_at <= current_epoch_seconds()) {
            return core::Result<void>::err(
                core::ErrorCode::PermissionDenied,
                "Capability grant has expired",
                grant_id);
        }
    } else {
        return core::Result<void>::err(
            core::ErrorCode::PermissionDenied,
            "capability_grant missing expires_at timestamp");
    }

    if (!grant.contains("capabilities") || !grant["capabilities"].is_array()) {
        return core::Result<void>::err(
            core::ErrorCode::PermissionDenied,
            "capability_grant missing capabilities array");
    }

    bool has_cap = false;
    for (const auto& c : grant["capabilities"]) {
        if (c.is_string() && c.get<std::string>() == *req_cap) {
            has_cap = true;
            break;
        }
    }
    if (!has_cap) {
        return core::Result<void>::err(
            core::ErrorCode::PermissionDenied,
            "Capability grant does not include required capability: " + *req_cap,
            grant_id);
    }

    const bool single_use = grant.value("single_use", false);
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (revoked_grants_.find(grant_id) != revoked_grants_.end()) {
            return core::Result<void>::err(
                core::ErrorCode::PermissionDenied,
                "Capability grant has been revoked",
                grant_id);
        }
        if (single_use) {
            if (consumed_single_use_grants_.find(grant_id) != consumed_single_use_grants_.end()) {
                return core::Result<void>::err(
                    core::ErrorCode::PermissionDenied,
                    "Single-use capability grant already consumed",
                    grant_id);
            }
            consumed_single_use_grants_.insert(grant_id);
        }
    }

    return core::Result<void>::ok();
}

void CapabilityValidator::revoke_grant(const std::string& grant_id) {
    if (grant_id.empty()) return;
    std::lock_guard<std::mutex> lock(mutex_);
    revoked_grants_.insert(grant_id);
    core::Logger::log_event("security", "grant_revoked", {{"grant_id", grant_id}});
}

bool CapabilityValidator::is_revoked(const std::string& grant_id) const {
    std::lock_guard<std::mutex> lock(mutex_);
    return revoked_grants_.find(grant_id) != revoked_grants_.end();
}

bool CapabilityValidator::is_consumed(const std::string& grant_id) const {
    std::lock_guard<std::mutex> lock(mutex_);
    return consumed_single_use_grants_.find(grant_id) != consumed_single_use_grants_.end();
}

}  // namespace aegisos::security
