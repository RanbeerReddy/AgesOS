#pragma once

#include <nlohmann/json.hpp>
#include <optional>
#include <string>
#include <utility>

namespace aegisos::core {

enum class ErrorCode {
    None = 0,
    InvalidArgument,
    InvalidConfig,
    NotInitialized,
    AlreadyInitialized,
    ServiceNotFound,
    ServiceFailed,
    PermissionDenied,
    InvalidPath,
    NotFound,
    AlreadyExists,
    Timeout,
    Cancelled,
    IpcError,
    MessageTooLarge,
    SystemError,
    InternalError
};

[[nodiscard]] inline const char* to_string(ErrorCode code) noexcept {
    switch (code) {
        case ErrorCode::None: return "NONE";
        case ErrorCode::InvalidArgument: return "INVALID_ARGUMENT";
        case ErrorCode::InvalidConfig: return "INVALID_CONFIG";
        case ErrorCode::NotInitialized: return "NOT_INITIALIZED";
        case ErrorCode::AlreadyInitialized: return "ALREADY_INITIALIZED";
        case ErrorCode::ServiceNotFound: return "SERVICE_NOT_FOUND";
        case ErrorCode::ServiceFailed: return "SERVICE_FAILED";
        case ErrorCode::PermissionDenied: return "PERMISSION_DENIED";
        case ErrorCode::InvalidPath: return "INVALID_PATH";
        case ErrorCode::NotFound: return "NOT_FOUND";
        case ErrorCode::AlreadyExists: return "ALREADY_EXISTS";
        case ErrorCode::Timeout: return "TIMEOUT";
        case ErrorCode::Cancelled: return "CANCELLED";
        case ErrorCode::IpcError: return "IPC_ERROR";
        case ErrorCode::MessageTooLarge: return "MESSAGE_TOO_LARGE";
        case ErrorCode::SystemError: return "SYSTEM_ERROR";
        case ErrorCode::InternalError: return "INTERNAL_ERROR";
    }
    return "UNKNOWN";
}

struct RuntimeError {
    ErrorCode code{ErrorCode::InternalError};
    std::string message;
    std::string detail;

    [[nodiscard]] nlohmann::json to_json() const {
        nlohmann::json j = {
            {"code", to_string(code)},
            {"message", message}
        };
        if (!detail.empty()) {
            j["detail"] = detail;
        }
        return j;
    }
};

template <typename T>
class Result {
public:
    static Result ok(T value) {
        return Result(std::move(value));
    }

    static Result err(ErrorCode code, std::string message, std::string detail = {}) {
        return Result(RuntimeError{code, std::move(message), std::move(detail)});
    }

    static Result err(RuntimeError error) {
        return Result(std::move(error));
    }

    [[nodiscard]] bool is_ok() const noexcept { return value_.has_value(); }
    [[nodiscard]] bool is_err() const noexcept { return error_.has_value(); }
    [[nodiscard]] explicit operator bool() const noexcept { return is_ok(); }

    [[nodiscard]] const T& value() const { return *value_; }
    [[nodiscard]] T& value() { return *value_; }
    [[nodiscard]] const RuntimeError& error() const { return *error_; }

private:
    explicit Result(T value) : value_(std::move(value)) {}
    explicit Result(RuntimeError error) : error_(std::move(error)) {}

    std::optional<T> value_;
    std::optional<RuntimeError> error_;
};

template <>
class Result<void> {
public:
    static Result ok() { return Result(true); }

    static Result err(ErrorCode code, std::string message, std::string detail = {}) {
        return Result(RuntimeError{code, std::move(message), std::move(detail)});
    }

    static Result err(RuntimeError error) {
        return Result(std::move(error));
    }

    [[nodiscard]] bool is_ok() const noexcept { return ok_; }
    [[nodiscard]] bool is_err() const noexcept { return !ok_; }
    [[nodiscard]] explicit operator bool() const noexcept { return is_ok(); }

    [[nodiscard]] const RuntimeError& error() const { return *error_; }

private:
    explicit Result(bool ok) : ok_(ok) {}
    explicit Result(RuntimeError error) : ok_(false), error_(std::move(error)) {}

    bool ok_{false};
    std::optional<RuntimeError> error_;
};

}  // namespace aegisos::core
