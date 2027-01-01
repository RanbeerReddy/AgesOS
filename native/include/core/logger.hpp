#pragma once

#include <memory>
#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>
#include <string>

namespace aegisos::core {

class Logger {
public:
    static void init(const std::string& level = "info",
                     const std::string& log_file = {},
                     bool console = true);
    static void shutdown();

    static std::shared_ptr<spdlog::logger> get();
    static void set_level(const std::string& level);

    static void log_event(const std::string& component,
                          const std::string& event,
                          const nlohmann::json& fields = nlohmann::json::object());
};

}  // namespace aegisos::core
