#include "system/system_monitor.hpp"

#include "core/logger.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <WinSock2.h>
#include <Windows.h>
#include <iphlpapi.h>

#include <algorithm>
#include <thread>
#include <vector>

namespace aegisos::system {

namespace {

std::uint64_t filetime_to_u64(const FILETIME& ft) {
    ULARGE_INTEGER uli{};
    uli.LowPart = ft.dwLowDateTime;
    uli.HighPart = ft.dwHighDateTime;
    return uli.QuadPart;
}

std::string wide_to_utf8(const std::wstring& wide) {
    if (wide.empty()) return {};
    int needed = WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), nullptr, 0, nullptr, nullptr);
    if (needed <= 0) return {};
    std::string str(static_cast<std::size_t>(needed), '\0');
    WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), str.data(), needed, nullptr, nullptr);
    return str;
}

}  // namespace

core::Result<void> SystemMonitorService::initialize() {
    FILETIME idle{}, kernel{}, user{};
    if (GetSystemTimes(&idle, &kernel, &user)) {
        std::lock_guard<std::mutex> lock(cpu_mutex_);
        prev_idle_ = filetime_to_u64(idle);
        prev_kernel_ = filetime_to_u64(kernel);
        prev_user_ = filetime_to_u64(user);
        has_prev_cpu_ = true;
    }
    initialized_ = true;
    core::Logger::log_event("system_monitor", "initialized");
    return core::Result<void>::ok();
}

void SystemMonitorService::shutdown() noexcept {
    initialized_ = false;
}

core::ServiceHealth SystemMonitorService::health_check() const {
    return core::ServiceHealth{
        name(),
        initialized_ ? core::ServiceState::Running : core::ServiceState::Stopped,
        initialized_,
        initialized_ ? "System monitor ready" : "Stopped",
        nlohmann::json::object()
    };
}

void SystemMonitorService::register_handlers(ipc::OperationDispatcher& dispatcher) {
    dispatcher.register_handler(
        "system.monitor",
        [this](const ipc::IpcRequest&, const core::CancellationToken&) {
            return get_metrics();
        });
    dispatcher.register_handler(
        "system.info",
        [this](const ipc::IpcRequest&, const core::CancellationToken&) {
            return get_system_info();
        });
}

double SystemMonitorService::sample_cpu_percent() {
    FILETIME idle{}, kernel{}, user{};
    if (!GetSystemTimes(&idle, &kernel, &user)) {
        return 0.0;
    }

    std::uint64_t cur_idle = filetime_to_u64(idle);
    std::uint64_t cur_kernel = filetime_to_u64(kernel);
    std::uint64_t cur_user = filetime_to_u64(user);

    std::lock_guard<std::mutex> lock(cpu_mutex_);
    if (!has_prev_cpu_) {
        prev_idle_ = cur_idle;
        prev_kernel_ = cur_kernel;
        prev_user_ = cur_user;
        has_prev_cpu_ = true;
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
        if (GetSystemTimes(&idle, &kernel, &user)) {
            cur_idle = filetime_to_u64(idle);
            cur_kernel = filetime_to_u64(kernel);
            cur_user = filetime_to_u64(user);
        }
    }

    const std::uint64_t d_idle = cur_idle - prev_idle_;
    const std::uint64_t d_kernel = cur_kernel - prev_kernel_;
    const std::uint64_t d_user = cur_user - prev_user_;
    const std::uint64_t total = d_kernel + d_user;

    prev_idle_ = cur_idle;
    prev_kernel_ = cur_kernel;
    prev_user_ = cur_user;

    if (total == 0) return 0.0;
    const double busy = static_cast<double>(total - d_idle);
    const double pct = (busy / static_cast<double>(total)) * 100.0;
    return std::clamp(pct, 0.0, 100.0);
}

core::Result<nlohmann::json> SystemMonitorService::get_metrics() {
    const double cpu_pct = sample_cpu_percent();

    MEMORYSTATUSEX mem{};
    mem.dwLength = sizeof(mem);
    nlohmann::json mem_json = nlohmann::json::object();
    if (GlobalMemoryStatusEx(&mem)) {
        mem_json = {
            {"total_bytes", mem.ullTotalPhys},
            {"available_bytes", mem.ullAvailPhys},
            {"used_bytes", mem.ullTotalPhys - mem.ullAvailPhys},
            {"used_percent", mem.dwMemoryLoad}
        };
    }

    nlohmann::json disks = nlohmann::json::array();
    wchar_t drives[512]{};
    DWORD len = GetLogicalDriveStringsW(511, drives);
    for (wchar_t* p = drives; len > 0 && *p != L'\0'; p += wcslen(p) + 1) {
        if (GetDriveTypeW(p) != DRIVE_FIXED) continue;
        ULARGE_INTEGER avail{}, total{}, free_bytes{};
        if (GetDiskFreeSpaceExW(p, &avail, &total, &free_bytes)) {
            disks.push_back({
                {"drive", wide_to_utf8(p)},
                {"total_bytes", total.QuadPart},
                {"free_bytes", free_bytes.QuadPart},
                {"used_bytes", total.QuadPart - free_bytes.QuadPart}
            });
        }
    }

    SYSTEM_POWER_STATUS sps{};
    nlohmann::json battery = {{"present", false}};
    if (GetSystemPowerStatus(&sps)) {
        const bool has_battery = (sps.BatteryFlag != 128 && sps.BatteryFlag != 255);
        battery = {
            {"present", has_battery},
            {"ac_online", sps.ACLineStatus == 1},
            {"percent", sps.BatteryLifePercent <= 100 ? static_cast<int>(sps.BatteryLifePercent) : -1}
        };
    }

    nlohmann::json network = nlohmann::json::array();
    ULONG buf_len = 16384;
    std::vector<BYTE> net_buf(buf_len);
    auto* addrs = reinterpret_cast<IP_ADAPTER_ADDRESSES*>(net_buf.data());
    if (GetAdaptersAddresses(AF_UNSPEC, GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST, nullptr, addrs, &buf_len) == NO_ERROR) {
        for (auto* cur = addrs; cur != nullptr; cur = cur->Next) {
            if (cur->IfType == IF_TYPE_SOFTWARE_LOOPBACK) continue;
            network.push_back({
                {"name", cur->FriendlyName ? wide_to_utf8(cur->FriendlyName) : ""},
                {"up", cur->OperStatus == IfOperStatusUp}
            });
        }
    }

    return core::Result<nlohmann::json>::ok({
        {"cpu_percent", cpu_pct},
        {"memory", mem_json},
        {"disks", disks},
        {"battery", battery},
        {"network_adapters", network}
    });
}

core::Result<nlohmann::json> SystemMonitorService::get_system_info() const {
    SYSTEM_INFO si{};
    GetNativeSystemInfo(&si);

    wchar_t comp_name[MAX_COMPUTERNAME_LENGTH + 1]{};
    DWORD comp_len = MAX_COMPUTERNAME_LENGTH + 1;
    std::string hostname;
    if (GetComputerNameW(comp_name, &comp_len)) {
        hostname = wide_to_utf8(std::wstring(comp_name, comp_len));
    }

    std::string arch = "unknown";
    if (si.wProcessorArchitecture == PROCESSOR_ARCHITECTURE_AMD64) arch = "x64";
    else if (si.wProcessorArchitecture == PROCESSOR_ARCHITECTURE_ARM64) arch = "arm64";
    else if (si.wProcessorArchitecture == PROCESSOR_ARCHITECTURE_INTEL) arch = "x86";

    return core::Result<nlohmann::json>::ok({
        {"os", "Windows"},
        {"hostname", hostname},
        {"architecture", arch},
        {"logical_processors", si.dwNumberOfProcessors}
    });
}

}  // namespace aegisos::system
