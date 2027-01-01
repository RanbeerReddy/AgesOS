#pragma once

#include "core/cancellation.hpp"
#include "core/error.hpp"

#include <functional>
#include <nlohmann/json.hpp>
#include <string>
#include <unordered_map>

namespace aegisos::ipc {

inline constexpr const char* kProtocolVersion = "1.0";

struct IpcRequest {
    std::string version{kProtocolVersion};
    std::string request_id;
    std::string operation;
    nlohmann::json arguments{nlohmann::json::object()};
    std::string auth_token;
    nlohmann::json capability_grant{nlohmann::json::object()};
    std::uint32_t timeout_ms{30000};

    [[nodiscard]] core::Result<void> validate() const;
    static core::Result<IpcRequest> from_json(const nlohmann::json& j);
};

struct IpcResponse {
    std::string version{kProtocolVersion};
    std::string request_id;
    bool success{false};
    nlohmann::json data{nlohmann::json::object()};
    std::optional<core::RuntimeError> error;

    [[nodiscard]] nlohmann::json to_json() const;

    static IpcResponse ok(std::string request_id, nlohmann::json data = nlohmann::json::object());
    static IpcResponse fail(std::string request_id, core::RuntimeError err);
};

using OperationHandler = std::function<core::Result<nlohmann::json>(
    const IpcRequest& req, const core::CancellationToken& cancel)>;
using AuthorizationHook = std::function<core::Result<void>(const IpcRequest& req)>;

class OperationDispatcher {
public:
    void set_authorizer(AuthorizationHook hook);
    void register_handler(const std::string& operation, OperationHandler handler);
    [[nodiscard]] bool has_handler(const std::string& operation) const;
    [[nodiscard]] IpcResponse dispatch(const IpcRequest& req,
                                       const core::CancellationToken& cancel) const;

private:
    AuthorizationHook authorizer_;
    std::unordered_map<std::string, OperationHandler> handlers_;
};

}  // namespace aegisos::ipc
