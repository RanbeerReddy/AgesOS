#include "process/process_service.hpp"

#include "core/logger.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Windows.h>
#include <Psapi.h>
#include <TlHelp32.h>

#include <algorithm>
#include <cctype>
#include <chrono>
#include <vector>

namespace aegisos::process {

namespace {

std::wstring utf8_to_wide(const std::string& str) {
    if (str.empty()) return {};
    int needed = MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), nullptr, 0);
    if (needed <= 0) return {};
    std::wstring wide(static_cast<std::size_t>(needed), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), wide.data(), needed);
    return wide;
}

std::string wide_to_utf8(const std::wstring& wide) {
    if (wide.empty()) return {};
    int needed = WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), nullptr, 0, nullptr, nullptr);
    if (needed <= 0) return {};
    std::string str(static_cast<std::size_t>(needed), '\0');
    WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), str.data(), needed, nullptr, nullptr);
    return str;
}

std::string to_lower_ascii(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return s;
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

double filetime_to_seconds(const FILETIME& ft) {
    ULARGE_INTEGER uli{};
    uli.LowPart = ft.dwLowDateTime;
    uli.HighPart = ft.dwHighDateTime;
    return static_cast<double>(uli.QuadPart) / 10'000'000.0;
}

}  // namespace

ProcessService::~ProcessService() {
    shutdown();
}

core::Result<void> ProcessService::initialize() {
    initialized_ = true;
    core::Logger::log_event("process", "initialized");
    return core::Result<void>::ok();
}

void ProcessService::shutdown() noexcept {
    std::lock_guard<std::mutex> lock(mutex_);
    for (auto& [pid, proc] : managed_) {
        if (proc.job_handle) {
            CloseHandle(static_cast<HANDLE>(proc.job_handle));
        }
        if (proc.process_handle) {
            CloseHandle(static_cast<HANDLE>(proc.process_handle));
        }
    }
    managed_.clear();
    initialized_ = false;
}

core::ServiceHealth ProcessService::health_check() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return core::ServiceHealth{
        name(),
        initialized_ ? core::ServiceState::Running : core::ServiceState::Stopped,
        initialized_,
        initialized_ ? "Process service ready" : "Stopped",
        {{"managed_processes", managed_.size()}}
    };
}

void ProcessService::register_handlers(ipc::OperationDispatcher& dispatcher) {
    dispatcher.register_handler(
        "process.list",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return list_processes(req.arguments);
        });
    dispatcher.register_handler(
        "process.details",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return get_process_details(req.arguments);
        });
    dispatcher.register_handler(
        "process.launch",
        [this](const ipc::IpcRequest& req, const core::CancellationToken& cancel) {
            return launch_process(req.arguments, req.capability_grant, cancel);
        });
    dispatcher.register_handler(
        "process.terminate",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return terminate_process(req.arguments, req.capability_grant);
        });
}

bool ProcessService::is_protected_process(std::uint32_t pid, const std::string& exe_name) {
    if (pid == 0 || pid == 4 || pid == GetCurrentProcessId()) {
        return true;
    }
    const std::string lower = to_lower_ascii(exe_name);
    return lower == "csrss.exe" || lower == "wininit.exe" ||
           lower == "lsass.exe" || lower == "services.exe" ||
           lower == "smss.exe" || lower == "winlogon.exe";
}

core::Result<nlohmann::json> ProcessService::list_processes(const nlohmann::json& args) const {
    const std::size_t limit = args.value("limit", std::size_t{200});
    const std::string filter = to_lower_ascii(args.value("name_filter", std::string{}));

    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snap == INVALID_HANDLE_VALUE) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "CreateToolhelp32Snapshot failed");
    }

    PROCESSENTRY32W pe{};
    pe.dwSize = sizeof(pe);
    nlohmann::json processes = nlohmann::json::array();

    if (Process32FirstW(snap, &pe)) {
        do {
            const std::string pname = wide_to_utf8(pe.szExeFile);
            if (!filter.empty() && to_lower_ascii(pname).find(filter) == std::string::npos) {
                continue;
            }
            processes.push_back({
                {"pid", pe.th32ProcessID},
                {"parent_pid", pe.th32ParentProcessID},
                {"name", pname},
                {"threads", pe.cntThreads}
            });
            if (processes.size() >= limit) break;
        } while (Process32NextW(snap, &pe));
    }

    CloseHandle(snap);
    return core::Result<nlohmann::json>::ok({
        {"processes", processes},
        {"count", processes.size()}
    });
}

core::Result<nlohmann::json> ProcessService::get_process_details(const nlohmann::json& args) const {
    if (!args.contains("pid") ||
        (!args["pid"].is_number_unsigned() &&
         !(args["pid"].is_number_integer() && args["pid"].get<std::int64_t>() >= 0))) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidArgument, "pid is required");
    }
    const DWORD pid = args["pid"].get<DWORD>();
    HANDLE proc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, FALSE, pid);
    if (proc == nullptr) {
        proc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    }
    if (proc == nullptr) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::NotFound, "Unable to open process", std::to_string(pid));
    }

    wchar_t path_buf[MAX_PATH]{};
    DWORD path_len = MAX_PATH;
    std::string exe_path;
    if (QueryFullProcessImageNameW(proc, 0, path_buf, &path_len)) {
        exe_path = wide_to_utf8(std::wstring(path_buf, path_len));
    }

    PROCESS_MEMORY_COUNTERS pmc{};
    std::uint64_t rss_bytes = 0;
    std::uint64_t peak_rss_bytes = 0;
    if (GetProcessMemoryInfo(proc, &pmc, sizeof(pmc))) {
        rss_bytes = pmc.WorkingSetSize;
        peak_rss_bytes = pmc.PeakWorkingSetSize;
    }

    FILETIME ct{}, et{}, kt{}, ut{};
    double cpu_user_s = 0.0;
    double cpu_kernel_s = 0.0;
    if (GetProcessTimes(proc, &ct, &et, &kt, &ut)) {
        cpu_user_s = filetime_to_seconds(ut);
        cpu_kernel_s = filetime_to_seconds(kt);
    }

    DWORD exit_code = 0;
    bool running = false;
    if (GetExitCodeProcess(proc, &exit_code)) {
        running = (exit_code == STILL_ACTIVE);
    }

    CloseHandle(proc);
    return core::Result<nlohmann::json>::ok({
        {"pid", pid},
        {"executable", exe_path},
        {"running", running},
        {"rss_bytes", rss_bytes},
        {"peak_rss_bytes", peak_rss_bytes},
        {"cpu_user_seconds", cpu_user_s},
        {"cpu_kernel_seconds", cpu_kernel_s}
    });
}

core::Result<nlohmann::json> ProcessService::launch_process(
    const nlohmann::json& args,
    const nlohmann::json& grant,
    const core::CancellationToken& cancel) {
    const bool approved = args.value("approved", false) ||
                          (grant.is_object() && grant.value("approved", false));
    if (!approved) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::PermissionDenied,
            "Process launch requires explicit authorization");
    }

    const std::string executable = args.value("executable", std::string{});
    if (executable.empty()) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidArgument, "executable is required");
    }

    const std::wstring wexe = utf8_to_wide(executable);
    std::wstring cmdline = quote_arg(wexe);
    if (args.contains("args") && args["args"].is_array()) {
        for (const auto& a : args["args"]) {
            if (!a.is_string()) {
                return core::Result<nlohmann::json>::err(
                    core::ErrorCode::InvalidArgument, "All args must be strings");
            }
            cmdline.push_back(L' ');
            cmdline += quote_arg(utf8_to_wide(a.get<std::string>()));
        }
    }

    const bool wait_for_exit = args.value("wait", true);
    const DWORD timeout_ms = args.value("timeout_ms", DWORD{10000});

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

    BOOL created = CreateProcessW(
        nullptr,
        cmd_buf.data(),
        nullptr,
        nullptr,
        TRUE,
        CREATE_NO_WINDOW,
        nullptr,
        nullptr,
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
            "CreateProcessW failed",
            "winerr=" + std::to_string(err));
    }

    if (job) {
        AssignProcessToJobObject(job, pi.hProcess);
    }
    CloseHandle(pi.hThread);

    const std::uint32_t pid = pi.dwProcessId;
    if (!wait_for_exit) {
        CloseHandle(out_read);
        CloseHandle(err_read);
        std::lock_guard<std::mutex> lock(mutex_);
        managed_[pid] = ManagedProcess{pid, pi.hProcess, job, executable};
        return core::Result<nlohmann::json>::ok({
            {"pid", pid},
            {"running", true},
            {"executable", executable}
        });
    }

    bool timed_out = false;
    bool cancelled = false;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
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
        {"pid", pid},
        {"running", false},
        {"exit_code", exit_code},
        {"timed_out", timed_out},
        {"cancelled", cancelled},
        {"stdout", stdout_str},
        {"stderr", stderr_str}
    });
}

core::Result<nlohmann::json> ProcessService::terminate_process(
    const nlohmann::json& args, const nlohmann::json& grant) {
    if (!args.contains("pid") ||
        (!args["pid"].is_number_unsigned() &&
         !(args["pid"].is_number_integer() && args["pid"].get<std::int64_t>() >= 0))) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidArgument, "pid is required");
    }
    const std::uint32_t pid = args["pid"].get<std::uint32_t>();

    bool is_managed = false;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        is_managed = managed_.find(pid) != managed_.end();
    }

    const bool approved = args.value("approved", false) ||
                          (grant.is_object() && grant.value("approved", false));
    if (!is_managed && !approved) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::PermissionDenied,
            "Terminating an unmanaged process requires explicit authorization");
    }

    auto details = get_process_details({{"pid", pid}});
    std::string exe_name;
    if (details.is_ok()) {
        const std::string full = details.value().value("executable", std::string{});
        auto pos = full.find_last_of("\\/");
        exe_name = (pos == std::string::npos) ? full : full.substr(pos + 1);
    }
    if (is_protected_process(pid, exe_name)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::PermissionDenied,
            "Cannot terminate protected system or runtime process",
            std::to_string(pid));
    }

    HANDLE proc = OpenProcess(PROCESS_TERMINATE, FALSE, pid);
    if (proc == nullptr) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::NotFound, "Unable to open process for termination", std::to_string(pid));
    }
    BOOL ok = TerminateProcess(proc, 1);
    CloseHandle(proc);
    if (!ok) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "TerminateProcess failed", std::to_string(pid));
    }

    {
        std::lock_guard<std::mutex> lock(mutex_);
        auto it = managed_.find(pid);
        if (it != managed_.end()) {
            if (it->second.job_handle) CloseHandle(static_cast<HANDLE>(it->second.job_handle));
            if (it->second.process_handle) CloseHandle(static_cast<HANDLE>(it->second.process_handle));
            managed_.erase(it);
        }
    }

    return core::Result<nlohmann::json>::ok({
        {"pid", pid},
        {"terminated", true}
    });
}

}  // namespace aegisos::process
