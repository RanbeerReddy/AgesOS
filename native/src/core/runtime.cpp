#include "core/runtime.hpp"

#include "core/logger.hpp"

#include <algorithm>
#include <exception>

namespace aegisos::core {

NativeRuntime::NativeRuntime(RuntimeConfig config)
    : config_(std::move(config)) {}

NativeRuntime::~NativeRuntime() {
    shutdown();
}

Result<void> NativeRuntime::register_service(std::shared_ptr<INativeService> service) {
    if (!service) {
        return Result<void>::err(ErrorCode::InvalidArgument, "Service pointer cannot be null");
    }
    std::lock_guard<std::mutex> lock(mutex_);
    if (state_ != RuntimeState::Uninitialized) {
        return Result<void>::err(
            ErrorCode::AlreadyInitialized,
            "Cannot register services after runtime initialization");
    }
    const std::string svc_name = service->name();
    if (svc_name.empty()) {
        return Result<void>::err(ErrorCode::InvalidArgument, "Service name cannot be empty");
    }
    for (const auto& entry : services_) {
        if (entry.service->name() == svc_name) {
            return Result<void>::err(
                ErrorCode::AlreadyExists,
                "Service already registered: " + svc_name);
        }
    }
    services_.push_back(ServiceEntry{std::move(service), ServiceState::Registered, {}});
    return Result<void>::ok();
}

Result<void> NativeRuntime::initialize() {
    auto valid = config_.validate();
    if (valid.is_err()) {
        return valid;
    }

    std::lock_guard<std::mutex> lock(mutex_);
    if (state_ == RuntimeState::Running || state_ == RuntimeState::Degraded) {
        return Result<void>::err(ErrorCode::AlreadyInitialized, "Runtime already initialized");
    }

    Logger::init(config_.log_level, config_.log_file, config_.log_to_console);
    Logger::log_event("runtime", "initialize_start", {{"service_count", services_.size()}});

    bool any_failed = false;
    for (auto& entry : services_) {
        const std::string svc_name = entry.service->name();
        try {
            auto res = entry.service->initialize();
            if (res.is_ok()) {
                entry.state = ServiceState::Running;
                entry.last_error.clear();
                Logger::log_event("runtime", "service_started", {{"service", svc_name}});
            } else {
                entry.state = ServiceState::Failed;
                entry.last_error = res.error().message;
                any_failed = true;
                Logger::get()->error("Service '{}' failed to initialize: {}",
                                     svc_name, entry.last_error);
            }
        } catch (const std::exception& ex) {
            entry.state = ServiceState::Failed;
            entry.last_error = ex.what();
            any_failed = true;
            Logger::get()->error("Service '{}' threw exception on initialize: {}",
                                 svc_name, ex.what());
        } catch (...) {
            entry.state = ServiceState::Failed;
            entry.last_error = "Unknown exception";
            any_failed = true;
            Logger::get()->error("Service '{}' threw unknown exception on initialize", svc_name);
        }
    }

    state_ = any_failed ? RuntimeState::Degraded : RuntimeState::Running;
    Logger::log_event("runtime", "initialize_complete", {{"state", to_string(state_)}});
    return Result<void>::ok();
}

void NativeRuntime::shutdown() noexcept {
    std::vector<ServiceEntry> to_stop;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (state_ == RuntimeState::Stopped || state_ == RuntimeState::Uninitialized) {
            return;
        }
        state_ = RuntimeState::ShuttingDown;
        cancellation_.cancel();
        to_stop = services_;
    }

    // Shut down services in reverse registration order, isolating failures.
    for (auto it = to_stop.rbegin(); it != to_stop.rend(); ++it) {
        if (it->state == ServiceState::Running || it->state == ServiceState::Degraded) {
            try {
                it->service->shutdown();
            } catch (...) {
                // Service shutdown must not abort runtime teardown.
            }
        }
    }

    {
        std::lock_guard<std::mutex> lock(mutex_);
        for (auto& entry : services_) {
            if (entry.state == ServiceState::Running || entry.state == ServiceState::Degraded) {
                entry.state = ServiceState::Stopped;
            }
        }
        state_ = RuntimeState::Stopped;
    }

    try {
        Logger::log_event("runtime", "shutdown_complete");
        Logger::shutdown();
    } catch (...) {
    }
}

RuntimeState NativeRuntime::state() const noexcept {
    std::lock_guard<std::mutex> lock(mutex_);
    return state_;
}

const RuntimeConfig& NativeRuntime::config() const noexcept {
    return config_;
}

CancellationToken NativeRuntime::cancellation_token() const noexcept {
    return cancellation_.token();
}

void NativeRuntime::request_cancellation() noexcept {
    cancellation_.cancel();
}

std::shared_ptr<INativeService> NativeRuntime::get_service(const std::string& name) const {
    std::lock_guard<std::mutex> lock(mutex_);
    for (const auto& entry : services_) {
        if (entry.service->name() == name) {
            return entry.service;
        }
    }
    return nullptr;
}

nlohmann::json NativeRuntime::health_report() const {
    std::lock_guard<std::mutex> lock(mutex_);
    nlohmann::json services_json = nlohmann::json::array();

    for (const auto& entry : services_) {
        if (entry.state == ServiceState::Failed) {
            services_json.push_back({
                {"name", entry.service->name()},
                {"state", to_string(ServiceState::Failed)},
                {"healthy", false},
                {"message", entry.last_error},
                {"details", nlohmann::json::object()}
            });
            continue;
        }
        try {
            services_json.push_back(entry.service->health_check().to_json());
        } catch (const std::exception& ex) {
            services_json.push_back({
                {"name", entry.service->name()},
                {"state", to_string(ServiceState::Degraded)},
                {"healthy", false},
                {"message", ex.what()},
                {"details", nlohmann::json::object()}
            });
        } catch (...) {
            services_json.push_back({
                {"name", entry.service->name()},
                {"state", to_string(ServiceState::Degraded)},
                {"healthy", false},
                {"message", "Unknown health check exception"},
                {"details", nlohmann::json::object()}
            });
        }
    }

    return {
        {"runtime_state", to_string(state_)},
        {"cancelled", cancellation_.is_cancelled()},
        {"services", services_json}
    };
}

}  // namespace aegisos::core
