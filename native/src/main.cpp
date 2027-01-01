#include "core/config.hpp"
#include "core/logger.hpp"
#include "core/runtime.hpp"
#include "desktop/desktop_service.hpp"
#include "execution/command_service.hpp"
#include "filesystem/filesystem_service.hpp"
#include "ipc/pipe_server.hpp"
#include "ipc/protocol.hpp"
#include "process/process_service.hpp"
#include "security/capability_validator.hpp"
#include "system/system_monitor.hpp"

#include <atomic>
#include <chrono>
#include <csignal>
#include <cstdlib>
#include <iostream>
#include <memory>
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
    std::string auth_token;
    if (const char* env_token = std::getenv("AEGISOS_NATIVE_TOKEN")) {
        auth_token = env_token;
    }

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
        } else if (arg == "--pipe" && i + 1 < argc) {
            config.pipe_name = argv[++i];
        } else if (arg == "--auth-token" && i + 1 < argc) {
            auth_token = argv[++i];
        } else if (arg == "--health-check") {
            health_only = true;
        }
    }

    aegisos::core::NativeRuntime runtime(config);
    auto dispatcher = std::make_shared<aegisos::ipc::OperationDispatcher>();
    auto capability_validator = std::make_shared<aegisos::security::CapabilityValidator>(true);
    dispatcher->set_authorizer([capability_validator](const aegisos::ipc::IpcRequest& req) {
        return capability_validator->authorize(req);
    });
    dispatcher->register_handler(
        "security.revoke_grant",
        [capability_validator](const aegisos::ipc::IpcRequest& req, const aegisos::core::CancellationToken&) {
            const std::string grant_id = req.arguments.value("grant_id", std::string{});
            if (grant_id.empty()) {
                return aegisos::core::Result<nlohmann::json>::err(
                    aegisos::core::ErrorCode::InvalidArgument, "grant_id is required");
            }
            capability_validator->revoke_grant(grant_id);
            return aegisos::core::Result<nlohmann::json>::ok({
                {"grant_id", grant_id},
                {"revoked", true}
            });
        });

    aegisos::ipc::PipeServerConfig pipe_cfg;
    pipe_cfg.pipe_name = config.pipe_name;
    pipe_cfg.auth_token = auth_token;
    pipe_cfg.max_message_bytes = config.max_message_bytes;
    pipe_cfg.max_concurrent_connections = config.max_concurrent_requests;

    auto pipe_server = std::make_shared<aegisos::ipc::NamedPipeServer>(pipe_cfg, dispatcher);
    auto fs_service = std::make_shared<aegisos::filesystem::FilesystemService>(
        config.approved_directories);
    fs_service->register_handlers(*dispatcher);
    auto proc_service = std::make_shared<aegisos::process::ProcessService>();
    proc_service->register_handlers(*dispatcher);
    auto sys_service = std::make_shared<aegisos::system::SystemMonitorService>();
    sys_service->register_handlers(*dispatcher);
    auto desktop_service = std::make_shared<aegisos::desktop::DesktopService>();
    desktop_service->register_handlers(*dispatcher);
    auto cmd_service = std::make_shared<aegisos::execution::CommandExecutionService>();
    cmd_service->register_handlers(*dispatcher);

    dispatcher->register_handler(
        "runtime.ping",
        [](const aegisos::ipc::IpcRequest&, const aegisos::core::CancellationToken&) {
            return aegisos::core::Result<nlohmann::json>::ok({{"pong", true}});
        });

    dispatcher->register_handler(
        "runtime.health",
        [&runtime](const aegisos::ipc::IpcRequest&, const aegisos::core::CancellationToken&) {
            return aegisos::core::Result<nlohmann::json>::ok(runtime.health_report());
        });

    dispatcher->register_handler(
        "runtime.cancel",
        [&pipe_server](const aegisos::ipc::IpcRequest& req, const aegisos::core::CancellationToken&) {
            const std::string target_id = req.arguments.value("target_request_id", std::string{});
            if (target_id.empty()) {
                return aegisos::core::Result<nlohmann::json>::err(
                    aegisos::core::ErrorCode::InvalidArgument,
                    "target_request_id is required");
            }
            const bool cancelled = pipe_server->cancel_request(target_id);
            return aegisos::core::Result<nlohmann::json>::ok({
                {"target_request_id", target_id},
                {"cancelled", cancelled}
            });
        });

    dispatcher->register_handler(
        "runtime.shutdown",
        [&runtime](const aegisos::ipc::IpcRequest&, const aegisos::core::CancellationToken&) {
            g_stop_requested.store(true, std::memory_order_release);
            runtime.request_cancellation();
            return aegisos::core::Result<nlohmann::json>::ok({{"shutting_down", true}});
        });

    if (!health_only) {
        auto reg_fs = runtime.register_service(fs_service);
        if (reg_fs.is_err()) {
            std::cerr << "Failed to register filesystem service: " << reg_fs.error().message << "\n";
            return 1;
        }
        auto reg_proc = runtime.register_service(proc_service);
        if (reg_proc.is_err()) {
            std::cerr << "Failed to register process service: " << reg_proc.error().message << "\n";
            return 1;
        }
        auto reg_sys = runtime.register_service(sys_service);
        if (reg_sys.is_err()) {
            std::cerr << "Failed to register system monitor service: " << reg_sys.error().message << "\n";
            return 1;
        }
        auto reg_desktop = runtime.register_service(desktop_service);
        if (reg_desktop.is_err()) {
            std::cerr << "Failed to register desktop service: " << reg_desktop.error().message << "\n";
            return 1;
        }
        auto reg_cmd = runtime.register_service(cmd_service);
        if (reg_cmd.is_err()) {
            std::cerr << "Failed to register command service: " << reg_cmd.error().message << "\n";
            return 1;
        }
        auto reg_res = runtime.register_service(pipe_server);
        if (reg_res.is_err()) {
            std::cerr << "Failed to register IPC server: " << reg_res.error().message << "\n";
            return 1;
        }
    }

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

    aegisos::core::Logger::get()->info("AgesOS Native Runtime listening on {}",
                                        config.pipe_name);

    while (!g_stop_requested.load(std::memory_order_acquire) &&
           !runtime.cancellation_token().is_cancelled()) {
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }

    runtime.shutdown();
    return 0;
}
