#include "ipc/protocol.hpp"

#include <exception>

namespace aegisos::ipc {

core::Result<void> IpcRequest::validate() const {
    if (version != kProtocolVersion) {
        return core::Result<void>::err(
            core::ErrorCode::InvalidArgument,
            "Unsupported protocol version",
            version);
    }
    if (request_id.empty() || request_id.size() > 128) {
        return core::Result<void>::err(
            core::ErrorCode::InvalidArgument,
            "request_id must be between 1 and 128 characters");
    }
    if (operation.empty() || operation.size() > 128) {
        return core::Result<void>::err(
            core::ErrorCode::InvalidArgument,
            "operation must be between 1 and 128 characters");
    }
    if (!arguments.is_object()) {
        return core::Result<void>::err(
            core::ErrorCode::InvalidArgument,
            "arguments must be a JSON object");
    }
    if (!capability_grant.is_null() && !capability_grant.is_object()) {
        return core::Result<void>::err(
            core::ErrorCode::InvalidArgument,
            "capability_grant must be a JSON object");
    }
    return core::Result<void>::ok();
}

core::Result<IpcRequest> IpcRequest::from_json(const nlohmann::json& j) {
    if (!j.is_object()) {
        return core::Result<IpcRequest>::err(
            core::ErrorCode::InvalidArgument, "IPC request must be a JSON object");
    }

    IpcRequest req;
    try {
        req.version = j.value("version", std::string(kProtocolVersion));
        if (!j.contains("request_id") || !j.at("request_id").is_string()) {
            return core::Result<IpcRequest>::err(
                core::ErrorCode::InvalidArgument, "Missing or invalid request_id");
        }
        req.request_id = j.at("request_id").get<std::string>();

        if (!j.contains("operation") || !j.at("operation").is_string()) {
            return core::Result<IpcRequest>::err(
                core::ErrorCode::InvalidArgument, "Missing or invalid operation");
        }
        req.operation = j.at("operation").get<std::string>();

        if (j.contains("arguments")) {
            req.arguments = j.at("arguments");
        }
        if (j.contains("auth_token") && j.at("auth_token").is_string()) {
            req.auth_token = j.at("auth_token").get<std::string>();
        }
        if (j.contains("capability_grant")) {
            req.capability_grant = j.at("capability_grant");
        }
        if (j.contains("timeout_ms") && j.at("timeout_ms").is_number_unsigned()) {
            req.timeout_ms = j.at("timeout_ms").get<std::uint32_t>();
        }
    } catch (const nlohmann::json::exception& ex) {
        return core::Result<IpcRequest>::err(
            core::ErrorCode::InvalidArgument, "Malformed IPC request JSON", ex.what());
    }

    auto valid = req.validate();
    if (valid.is_err()) {
        return core::Result<IpcRequest>::err(valid.error());
    }
    return core::Result<IpcRequest>::ok(std::move(req));
}

nlohmann::json IpcResponse::to_json() const {
    nlohmann::json j = {
        {"version", version},
        {"request_id", request_id},
        {"success", success},
        {"data", success ? data : nlohmann::json(nullptr)},
        {"error", error.has_value() ? error->to_json() : nlohmann::json(nullptr)}
    };
    return j;
}

IpcResponse IpcResponse::ok(std::string request_id, nlohmann::json data) {
    IpcResponse resp;
    resp.request_id = std::move(request_id);
    resp.success = true;
    resp.data = std::move(data);
    return resp;
}

IpcResponse IpcResponse::fail(std::string request_id, core::RuntimeError err) {
    IpcResponse resp;
    resp.request_id = std::move(request_id);
    resp.success = false;
    resp.error = std::move(err);
    return resp;
}

void OperationDispatcher::set_authorizer(AuthorizationHook hook) {
    authorizer_ = std::move(hook);
}

void OperationDispatcher::register_handler(const std::string& operation,
                                           OperationHandler handler) {
    handlers_[operation] = std::move(handler);
}

bool OperationDispatcher::has_handler(const std::string& operation) const {
    return handlers_.find(operation) != handlers_.end();
}

IpcResponse OperationDispatcher::dispatch(const IpcRequest& req,
                                          const core::CancellationToken& cancel) const {
    if (cancel.is_cancelled()) {
        return IpcResponse::fail(
            req.request_id,
            core::RuntimeError{core::ErrorCode::Cancelled, "Request was cancelled", {}});
    }

    auto it = handlers_.find(req.operation);
    if (it == handlers_.end()) {
        return IpcResponse::fail(
            req.request_id,
            core::RuntimeError{
                core::ErrorCode::ServiceNotFound,
                "Unknown operation: " + req.operation,
                {}});
    }

    if (authorizer_) {
        auto auth = authorizer_(req);
        if (auth.is_err()) {
            return IpcResponse::fail(req.request_id, auth.error());
        }
    }

    try {
        auto result = it->second(req, cancel);
        if (result.is_ok()) {
            return IpcResponse::ok(req.request_id, result.value());
        }
        return IpcResponse::fail(req.request_id, result.error());
    } catch (const std::exception& ex) {
        return IpcResponse::fail(
            req.request_id,
            core::RuntimeError{
                core::ErrorCode::InternalError,
                "Operation handler threw exception",
                ex.what()});
    } catch (...) {
        return IpcResponse::fail(
            req.request_id,
            core::RuntimeError{
                core::ErrorCode::InternalError,
                "Operation handler threw unknown exception",
                {}});
    }
}

}  // namespace aegisos::ipc
