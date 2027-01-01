#pragma once

#include "core/error.hpp"

#include <nlohmann/json.hpp>
#include <string>
#include <vector>

namespace aegisos::core {

struct RuntimeConfig {
    std::string pipe_name{R"(\\.\pipe\aegisos_native_ipc)"};
    std::string log_level{"info"};
    std::string log_file{};
    bool log_to_console{true};
    std::size_t max_message_bytes{1024 * 1024};  // 1 MiB
    std::size_t max_concurrent_requests{16};
    std::uint32_t default_timeout_ms{30000};
    std::vector<std::string> approved_directories{};

    [[nodiscard]] Result<void> validate() const;
    [[nodiscard]] nlohmann::json to_json() const;

    static Result<RuntimeConfig> from_json(const nlohmann::json& j);
    static Result<RuntimeConfig> from_file(const std::string& path);
};

}  // namespace aegisos::core
