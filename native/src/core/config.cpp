#include "core/config.hpp"

#include <fstream>

namespace aegisos::core {

Result<void> RuntimeConfig::validate() const {
    if (pipe_name.empty()) {
        return Result<void>::err(ErrorCode::InvalidConfig, "pipe_name cannot be empty");
    }
    if (max_message_bytes < 1024 || max_message_bytes > 64 * 1024 * 1024) {
        return Result<void>::err(
            ErrorCode::InvalidConfig,
            "max_message_bytes must be between 1024 and 67108864");
    }
    if (max_concurrent_requests == 0 || max_concurrent_requests > 1024) {
        return Result<void>::err(
            ErrorCode::InvalidConfig,
            "max_concurrent_requests must be between 1 and 1024");
    }
    if (default_timeout_ms == 0) {
        return Result<void>::err(
            ErrorCode::InvalidConfig,
            "default_timeout_ms must be greater than 0");
    }
    return Result<void>::ok();
}

nlohmann::json RuntimeConfig::to_json() const {
    return {
        {"pipe_name", pipe_name},
        {"log_level", log_level},
        {"log_file", log_file},
        {"log_to_console", log_to_console},
        {"max_message_bytes", max_message_bytes},
        {"max_concurrent_requests", max_concurrent_requests},
        {"default_timeout_ms", default_timeout_ms},
        {"approved_directories", approved_directories}
    };
}

Result<RuntimeConfig> RuntimeConfig::from_json(const nlohmann::json& j) {
    if (!j.is_object()) {
        return Result<RuntimeConfig>::err(
            ErrorCode::InvalidConfig, "Configuration JSON must be an object");
    }
    RuntimeConfig cfg;
    try {
        if (j.contains("pipe_name")) cfg.pipe_name = j.at("pipe_name").get<std::string>();
        if (j.contains("log_level")) cfg.log_level = j.at("log_level").get<std::string>();
        if (j.contains("log_file")) cfg.log_file = j.at("log_file").get<std::string>();
        if (j.contains("log_to_console")) cfg.log_to_console = j.at("log_to_console").get<bool>();
        if (j.contains("max_message_bytes")) {
            cfg.max_message_bytes = j.at("max_message_bytes").get<std::size_t>();
        }
        if (j.contains("max_concurrent_requests")) {
            cfg.max_concurrent_requests = j.at("max_concurrent_requests").get<std::size_t>();
        }
        if (j.contains("default_timeout_ms")) {
            cfg.default_timeout_ms = j.at("default_timeout_ms").get<std::uint32_t>();
        }
        if (j.contains("approved_directories")) {
            cfg.approved_directories = j.at("approved_directories").get<std::vector<std::string>>();
        }
    } catch (const nlohmann::json::exception& ex) {
        return Result<RuntimeConfig>::err(
            ErrorCode::InvalidConfig, "Malformed configuration field", ex.what());
    }

    auto valid = cfg.validate();
    if (valid.is_err()) {
        return Result<RuntimeConfig>::err(valid.error());
    }
    return Result<RuntimeConfig>::ok(std::move(cfg));
}

Result<RuntimeConfig> RuntimeConfig::from_file(const std::string& path) {
    std::ifstream ifs(path);
    if (!ifs.is_open()) {
        return Result<RuntimeConfig>::err(
            ErrorCode::NotFound, "Configuration file not found", path);
    }
    try {
        nlohmann::json j;
        ifs >> j;
        return from_json(j);
    } catch (const nlohmann::json::exception& ex) {
        return Result<RuntimeConfig>::err(
            ErrorCode::InvalidConfig, "Failed to parse configuration JSON", ex.what());
    }
}

}  // namespace aegisos::core
