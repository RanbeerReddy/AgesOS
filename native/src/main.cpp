#include "core/config.hpp"
#include "core/logger.hpp"
#include "core/runtime.hpp"

#include <atomic>
#include <chrono>
#include <csignal>
#include <iostream>
#include <string>
#include <thread>

namespace {
std::atomic<bool> g_stop_requested{false};

void handle_signal(int) {
    g_stop_requested.store(true, std::memory_order_release);
}
}  // namespace

int main(int argc, char* argv[]) {
    std::signal(SIGINT, handle_signal);
    std::signal(SIGTERM, handle_signal);

    aegisos::core::RuntimeConfig config;
    bool health_only = false;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--config" && i + 1 < argc) {
            auto loaded = aegisos::core::RuntimeConfig::from_file(argv[++i]);
            if (loaded.is_err()) {
                std::cerr << "Failed to load config: " << loaded.error().message << "\n";
                return 1;
            }
            config = loaded.value();
        } else if (arg == "--health-check") {
            health_only = true;
        }
    }

    aegisos::core::NativeRuntime runtime(config);
    auto init_res = runtime.initialize();
    if (init_res.is_err()) {
        std::cerr << "Runtime initialization failed: " << init_res.error().message << "\n";
        return 1;
    }

    if (health_only) {
        std::cout << runtime.health_report().dump(2) << std::endl;
        runtime.shutdown();
        return 0;
    }

    aegisos::core::Logger::get()->info("AgesOS Native Runtime started (pipe={})",
                                        config.pipe_name);

    while (!g_stop_requested.load(std::memory_order_acquire) &&
           !runtime.cancellation_token().is_cancelled()) {
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }

    runtime.shutdown();
    return 0;
}
