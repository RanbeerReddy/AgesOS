#include "execution/command_service.hpp"

#include "core/logger.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Windows.h>

#include <algorithm>
#include <cctype>
#include <chrono>
#include <vector>

namespace aegisos::execution {

namespace {

std::string to_lower_ascii(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return s;
}

std::string basename_lower(const std::string& path) {
    auto pos = path.find_last_of("\\/");
    return to_lower_ascii(pos == std::string::npos ? path : path.substr(pos + 1));
}

std::wstring utf8_to_wide(const std::string& str) {
    if (str.empty()) return {};
    int needed = MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), nullptr, 0);
    if (needed <= 0) return {};
    std::wstring wide(static_cast<std::size_t>(needed), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), wide.data(), needed);
    return wide;
}

std::wstring quote_arg(const std::wstring& arg) {
    if (!arg.empty() && arg.find_first_of(L" \t\n\v\"") == std::wstring::npos) {
        return arg;
    }
    std::wstring quoted = L"\"";
    for (auto it = arg.begin();; ++it) {
        unsigned num_backslashes = 0;
        while (it != arg.end() && *it == L'\\') {
            ++it;
            ++num_backslashes;
        }
        if (it == arg.end()) {
            quoted.append(num_backslashes * 2, L'\\');
            break;
        } else if (*it == L'"') {
            quoted.append(num_backslashes * 2 + 1, L'\\');
            quoted.push_back(L'"');
        } else {
            quoted.append(num_backslashes, L'\\');
            quoted.push_back(*it);
        }
    }
    quoted.push_back(L'"');
    return quoted;
}

}  // namespace

CommandExecutionService::CommandExecutionService() {
    allowed_executables_ = {
        "python", "python.exe",
        "pip", "pip.exe",
        "uv", "uv.exe",
        "git", "git.exe",
        "cmake", "cmake.exe",
        "ctest", "ctest.exe",
        "node", "node.exe",
        "npm", "npm.cmd",
        "winget", "winget.exe",
        "powershell", "powershell.exe",
        "pwsh", "pwsh.exe",
        "cmd", "cmd.exe",
        "where", "where.exe"
    };
}

core::Result<void> CommandExecutionService::initialize() {
    initialized_ = true;
    core::Logger::log_event("command_execution", "initialized");
    return core::Result<void>::ok();
}

void CommandExecutionService::shutdown() noexcept {
    initialized_ = false;
}

core::ServiceHealth CommandExecutionService::health_check() const {
    return core::ServiceHealth{
        name(),
        initialized_ ? core::ServiceState::Running : core::ServiceState::Stopped,
        initialized_,
        initialized_ ? "Command execution service ready" : "Stopped",
        nlohmann::json::object()
    };
}

void CommandExecutionService::register_handlers(ipc::OperationDispatcher& dispatcher) {
    dispatcher.register_handler(
        "command.execute",
        [this](const ipc::IpcRequest& req, const core::CancellationToken& cancel) {
            return execute_command(req.arguments, req.capability_grant, cancel);
        });
}

bool CommandExecutionService::is_allowed_executable(const std::string& exe) const {
    if (exe.empty() || exe.find_first_of(";&|`$<>") != std::string::npos) {
        return false;
    }
    return allowed_executables_.find(basename_lower(exe)) != allowed_executables_.end();
}

bool CommandExecutionService::is_sensitive_executable(const std::string& exe) {
    const std::string base = basename_lower(exe);
    return base == "powershell" || base == "powershell.exe" ||
           base == "pwsh" || base == "pwsh.exe" ||
           base == "cmd" || base == "cmd.exe";
}

core::Result<nlohmann::json> CommandExecutionService::execute_command(
    const nlohmann::json& args,
    const nlohmann::json& grant,
    const core::CancellationToken& cancel) const {
    const std::string executable = args.value("executable", std::string{});
    if (!is_allowed_executable(executable)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::PermissionDenied,
            "Executable is not in the approved command allowlist",
            executable);
    }

    const bool approved = args.value("approved", false) ||
                          (grant.is_object() && grant.value("approved", false));
    if (is_sensitive_executable(executable) && !approved) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::PermissionDenied,
            "Sensitive shell executable requires explicit operator approval",
            executable);
    }

    std::wstring cmdline = quote_arg(utf8_to_wide(executable));
    if (args.contains("args")) {
        if (!args["args"].is_array()) {
            return core::Result<nlohmann::json>::err(
                core::ErrorCode::InvalidArgument, "args must be an array of strings");
        }
        for (const auto& a : args["args"]) {
            if (!a.is_string()) {
                return core::Result<nlohmann::json>::err(
                    core::ErrorCode::InvalidArgument, "All command arguments must be strings");
            }
            cmdline.push_back(L' ');
            cmdline += quote_arg(utf8_to_wide(a.get<std::string>()));
        }
    }

    const DWORD timeout_ms = std::min<DWORD>(args.value("timeout_ms", DWORD{10000}), 60000);
    const std::string working_dir = args.value("working_dir", std::string{});
    const std::wstring wdir = utf8_to_wide(working_dir);

    SECURITY_ATTRIBUTES sa{};
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = TRUE;

    HANDLE out_read = nullptr, out_write = nullptr;
    HANDLE err_read = nullptr, err_write = nullptr;
    if (!CreatePipe(&out_read, &out_write, &sa, 0) ||
        !CreatePipe(&err_read, &err_write, &sa, 0)) {
        if (out_read) CloseHandle(out_read);
        if (out_write) CloseHandle(out_write);
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "CreatePipe failed");
    }
    SetHandleInformation(out_read, HANDLE_FLAG_INHERIT, 0);
    SetHandleInformation(err_read, HANDLE_FLAG_INHERIT, 0);

    HANDLE job = CreateJobObjectW(nullptr, nullptr);
    if (job) {
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION jeli{};
        jeli.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        SetInformationJobObject(job, JobObjectExtendedLimitInformation, &jeli, sizeof(jeli));
    }

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = out_write;
    si.hStdError = err_write;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);

    PROCESS_INFORMATION pi{};
    std::vector<wchar_t> cmd_buf(cmdline.begin(), cmdline.end());
    cmd_buf.push_back(L'\0');

    const auto started = std::chrono::steady_clock::now();
    BOOL created = CreateProcessW(
        nullptr,
        cmd_buf.data(),
        nullptr,
        nullptr,
        TRUE,
        CREATE_NO_WINDOW,
        nullptr,
        wdir.empty() ? nullptr : wdir.c_str(),
        &si,
        &pi);

    CloseHandle(out_write);
    CloseHandle(err_write);

    if (!created) {
        DWORD err = GetLastError();
        CloseHandle(out_read);
        CloseHandle(err_read);
        if (job) CloseHandle(job);
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError,
            "Failed to launch command",
            "winerr=" + std::to_string(err));
    }

    if (job) {
        AssignProcessToJobObject(job, pi.hProcess);
    }
    CloseHandle(pi.hThread);

    bool timed_out = false;
    bool cancelled = false;
    const auto deadline = started + std::chrono::milliseconds(timeout_ms);

    while (true) {
        if (cancel.is_cancelled()) {
            cancelled = true;
            TerminateProcess(pi.hProcess, 1);
            break;
        }
        DWORD wait_rc = WaitForSingleObject(pi.hProcess, 50);
        if (wait_rc == WAIT_OBJECT_0) {
            break;
        }
        if (std::chrono::steady_clock::now() >= deadline) {
            timed_out = true;
            TerminateProcess(pi.hProcess, 1);
            break;
        }
    }

    const auto duration_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                 std::chrono::steady_clock::now() - started)
                                 .count();
    DWORD exit_code = 1;
    GetExitCodeProcess(pi.hProcess, &exit_code);

    auto drain_pipe = [](HANDLE h) -> std::string {
        std::string out;
        char buf[4096];
        DWORD avail = 0;
        while (PeekNamedPipe(h, nullptr, 0, nullptr, &avail, nullptr) && avail > 0) {
            DWORD r = 0;
            if (!ReadFile(h, buf, sizeof(buf), &r, nullptr) || r == 0) break;
            out.append(buf, r);
            if (out.size() >= 65536) break;
        }
        return out;
    };

    const std::string stdout_str = drain_pipe(out_read);
    const std::string stderr_str = drain_pipe(err_read);

    CloseHandle(out_read);
    CloseHandle(err_read);
    CloseHandle(pi.hProcess);
    if (job) CloseHandle(job);

    return core::Result<nlohmann::json>::ok({
        {"executable", executable},
        {"exit_code", exit_code},
        {"duration_ms", duration_ms},
        {"timed_out", timed_out},
        {"cancelled", cancelled},
        {"stdout", stdout_str},
        {"stderr", stderr_str}
    });
}

}  // namespace aegisos::execution
