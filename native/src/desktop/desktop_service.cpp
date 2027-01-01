#include "desktop/desktop_service.hpp"

#include "core/logger.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Windows.h>

#include <cstdint>
#include <string>
#include <vector>

namespace aegisos::desktop {

namespace {

std::string wide_to_utf8(const std::wstring& wide) {
    if (wide.empty()) return {};
    int needed = WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), nullptr, 0, nullptr, nullptr);
    if (needed <= 0) return {};
    std::string str(static_cast<std::size_t>(needed), '\0');
    WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), str.data(), needed, nullptr, nullptr);
    return str;
}

std::wstring utf8_to_wide(const std::string& str) {
    if (str.empty()) return {};
    int needed = MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), nullptr, 0);
    if (needed <= 0) return {};
    std::wstring wide(static_cast<std::size_t>(needed), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, str.data(), static_cast<int>(str.size()), wide.data(), needed);
    return wide;
}

bool is_approved(const nlohmann::json& args, const nlohmann::json& grant) {
    return args.value("approved", false) ||
           (grant.is_object() && grant.value("approved", false));
}

struct EnumWindowsCtx {
    nlohmann::json* list{nullptr};
    std::size_t limit{100};
};

BOOL CALLBACK enum_windows_proc(HWND hwnd, LPARAM lparam) {
    auto* ctx = reinterpret_cast<EnumWindowsCtx*>(lparam);
    if (ctx->list->size() >= ctx->limit) return FALSE;
    if (!IsWindowVisible(hwnd)) return TRUE;

    wchar_t title_buf[512]{};
    int len = GetWindowTextW(hwnd, title_buf, 512);
    if (len <= 0) return TRUE;

    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    RECT rect{};
    GetWindowRect(hwnd, &rect);

    ctx->list->push_back({
        {"hwnd", reinterpret_cast<std::uintptr_t>(hwnd)},
        {"title", wide_to_utf8(std::wstring(title_buf, static_cast<std::size_t>(len)))},
        {"pid", pid},
        {"minimized", IsIconic(hwnd) != FALSE},
        {"maximized", IsZoomed(hwnd) != FALSE},
        {"rect", {
            {"left", rect.left},
            {"top", rect.top},
            {"right", rect.right},
            {"bottom", rect.bottom}
        }}
    });
    return TRUE;
}

}  // namespace

core::Result<void> DesktopService::initialize() {
    initialized_ = true;
    core::Logger::log_event("desktop", "initialized");
    return core::Result<void>::ok();
}

void DesktopService::shutdown() noexcept {
    initialized_ = false;
}

core::ServiceHealth DesktopService::health_check() const {
    return core::ServiceHealth{
        name(),
        initialized_ ? core::ServiceState::Running : core::ServiceState::Stopped,
        initialized_,
        initialized_ ? "Desktop service ready" : "Stopped",
        nlohmann::json::object()
    };
}

void DesktopService::register_handlers(ipc::OperationDispatcher& dispatcher) {
    dispatcher.register_handler(
        "desktop.windows.list",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return list_windows(req.arguments);
        });
    dispatcher.register_handler(
        "desktop.windows.info",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return window_info(req.arguments);
        });
    dispatcher.register_handler(
        "desktop.windows.focus",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return control_window(req.arguments, req.capability_grant, SW_RESTORE, true);
        });
    dispatcher.register_handler(
        "desktop.windows.minimize",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return control_window(req.arguments, req.capability_grant, SW_MINIMIZE);
        });
    dispatcher.register_handler(
        "desktop.windows.maximize",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return control_window(req.arguments, req.capability_grant, SW_MAXIMIZE);
        });
    dispatcher.register_handler(
        "desktop.windows.restore",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return control_window(req.arguments, req.capability_grant, SW_RESTORE);
        });
    dispatcher.register_handler(
        "desktop.screenshot",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return capture_screenshot(req.arguments, req.capability_grant);
        });
    dispatcher.register_handler(
        "desktop.input",
        [this](const ipc::IpcRequest& req, const core::CancellationToken& cancel) {
            return send_input_sequence(req.arguments, req.capability_grant, cancel);
        });
}

core::Result<nlohmann::json> DesktopService::list_windows(const nlohmann::json& args) const {
    const std::size_t limit = args.value("limit", std::size_t{100});
    nlohmann::json windows = nlohmann::json::array();
    EnumWindowsCtx ctx{&windows, limit};
    EnumWindows(enum_windows_proc, reinterpret_cast<LPARAM>(&ctx));
    return core::Result<nlohmann::json>::ok({
        {"windows", windows},
        {"count", windows.size()}
    });
}

core::Result<nlohmann::json> DesktopService::window_info(const nlohmann::json& args) const {
    if (!args.contains("hwnd") || !args["hwnd"].is_number()) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidArgument, "hwnd is required");
    }
    HWND hwnd = reinterpret_cast<HWND>(args["hwnd"].get<std::uintptr_t>());
    if (!IsWindow(hwnd)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::NotFound, "Window handle is invalid");
    }
    wchar_t title_buf[512]{};
    int len = GetWindowTextW(hwnd, title_buf, 512);
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    RECT rect{};
    GetWindowRect(hwnd, &rect);

    return core::Result<nlohmann::json>::ok({
        {"hwnd", reinterpret_cast<std::uintptr_t>(hwnd)},
        {"title", wide_to_utf8(std::wstring(title_buf, len > 0 ? static_cast<std::size_t>(len) : 0))},
        {"pid", pid},
        {"visible", IsWindowVisible(hwnd) != FALSE},
        {"minimized", IsIconic(hwnd) != FALSE},
        {"maximized", IsZoomed(hwnd) != FALSE},
        {"rect", {
            {"left", rect.left},
            {"top", rect.top},
            {"right", rect.right},
            {"bottom", rect.bottom}
        }}
    });
}

core::Result<nlohmann::json> DesktopService::control_window(
    const nlohmann::json& args,
    const nlohmann::json& grant,
    int show_cmd,
    bool focus_only) const {
    if (!is_approved(args, grant)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::PermissionDenied,
            "Window control requires explicit authorization");
    }
    if (!args.contains("hwnd") || !args["hwnd"].is_number()) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidArgument, "hwnd is required");
    }
    HWND hwnd = reinterpret_cast<HWND>(args["hwnd"].get<std::uintptr_t>());
    if (!IsWindow(hwnd)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::NotFound, "Window handle is invalid");
    }

    if (focus_only) {
        if (IsIconic(hwnd)) {
            ShowWindow(hwnd, SW_RESTORE);
        }
        SetForegroundWindow(hwnd);
    } else {
        ShowWindow(hwnd, show_cmd);
    }

    return core::Result<nlohmann::json>::ok({
        {"hwnd", reinterpret_cast<std::uintptr_t>(hwnd)},
        {"applied", true}
    });
}

core::Result<nlohmann::json> DesktopService::capture_screenshot(
    const nlohmann::json& args, const nlohmann::json& grant) const {
    if (!is_approved(args, grant)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::PermissionDenied,
            "Screenshot capture requires explicit authorization");
    }

    const int width = GetSystemMetrics(SM_CXSCREEN);
    const int height = GetSystemMetrics(SM_CYSCREEN);
    if (width <= 0 || height <= 0) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "Invalid screen metrics");
    }

    HDC screen_dc = GetDC(nullptr);
    HDC mem_dc = CreateCompatibleDC(screen_dc);
    HBITMAP bmp = CreateCompatibleBitmap(screen_dc, width, height);
    HGDIOBJ old_obj = SelectObject(mem_dc, bmp);

    BOOL copied = BitBlt(mem_dc, 0, 0, width, height, screen_dc, 0, 0, SRCCOPY);
    SelectObject(mem_dc, old_obj);
    DeleteObject(bmp);
    DeleteDC(mem_dc);
    ReleaseDC(nullptr, screen_dc);

    if (!copied) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "BitBlt screen capture failed");
    }

    core::Logger::log_event("desktop", "screenshot_captured", {{"width", width}, {"height", height}});
    return core::Result<nlohmann::json>::ok({
        {"width", width},
        {"height", height},
        {"captured", true}
    });
}

core::Result<nlohmann::json> DesktopService::send_input_sequence(
    const nlohmann::json& args,
    const nlohmann::json& grant,
    const core::CancellationToken& cancel) const {
    if (!is_approved(args, grant)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::PermissionDenied,
            "Desktop input automation requires explicit authorization");
    }
    if (!args.contains("actions") || !args["actions"].is_array()) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidArgument, "actions array is required");
    }

    const auto& actions = args["actions"];
    if (actions.size() > 100) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidArgument, "Too many input actions in single sequence (max 100)");
    }

    std::size_t executed = 0;
    for (const auto& act : actions) {
        if (cancel.is_cancelled()) {
            return core::Result<nlohmann::json>::err(
                core::ErrorCode::Cancelled, "Input sequence cancelled");
        }
        const std::string kind = act.value("type", std::string{});
        if (kind == "mouse_move") {
            const int x = act.value("x", 0);
            const int y = act.value("y", 0);
            const int sx = GetSystemMetrics(SM_CXSCREEN);
            const int sy = GetSystemMetrics(SM_CYSCREEN);
            if (sx <= 0 || sy <= 0) {
                return core::Result<nlohmann::json>::err(
                    core::ErrorCode::SystemError, "Invalid screen metrics");
            }
            INPUT inp{};
            inp.type = INPUT_MOUSE;
            inp.mi.dx = (x * 65535) / sx;
            inp.mi.dy = (y * 65535) / sy;
            inp.mi.dwFlags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE;
            SendInput(1, &inp, sizeof(INPUT));
        } else if (kind == "mouse_click") {
            const std::string button = act.value("button", std::string{"left"});
            INPUT inps[2]{};
            inps[0].type = INPUT_MOUSE;
            inps[1].type = INPUT_MOUSE;
            if (button == "right") {
                inps[0].mi.dwFlags = MOUSEEVENTF_RIGHTDOWN;
                inps[1].mi.dwFlags = MOUSEEVENTF_RIGHTUP;
            } else {
                inps[0].mi.dwFlags = MOUSEEVENTF_LEFTDOWN;
                inps[1].mi.dwFlags = MOUSEEVENTF_LEFTUP;
            }
            SendInput(2, inps, sizeof(INPUT));
        } else if (kind == "mouse_scroll") {
            const int delta = act.value("delta", 120);
            INPUT inp{};
            inp.type = INPUT_MOUSE;
            inp.mi.mouseData = static_cast<DWORD>(delta);
            inp.mi.dwFlags = MOUSEEVENTF_WHEEL;
            SendInput(1, &inp, sizeof(INPUT));
        } else if (kind == "key_text") {
            const std::wstring text = utf8_to_wide(act.value("text", std::string{}));
            for (wchar_t ch : text) {
                if (cancel.is_cancelled()) {
                    return core::Result<nlohmann::json>::err(
                        core::ErrorCode::Cancelled, "Input sequence cancelled");
                }
                INPUT inps[2]{};
                inps[0].type = INPUT_KEYBOARD;
                inps[0].ki.wScan = ch;
                inps[0].ki.dwFlags = KEYEVENTF_UNICODE;
                inps[1].type = INPUT_KEYBOARD;
                inps[1].ki.wScan = ch;
                inps[1].ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP;
                SendInput(2, inps, sizeof(INPUT));
            }
        } else {
            return core::Result<nlohmann::json>::err(
                core::ErrorCode::InvalidArgument, "Unsupported input action type: " + kind);
        }
        ++executed;
    }

    core::Logger::log_event("desktop", "input_sequence_executed", {{"actions", executed}});
    return core::Result<nlohmann::json>::ok({{"executed_actions", executed}});
}

}  // namespace aegisos::desktop
