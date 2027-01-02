#include "filesystem/filesystem_service.hpp"

#include "core/logger.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Windows.h>

#include <algorithm>
#include <cctype>
#include <chrono>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <sstream>

namespace aegisos::filesystem {

namespace fs = std::filesystem;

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

std::string format_file_time(fs::file_time_type ftime) {
    auto sctp = std::chrono::time_point_cast<std::chrono::system_clock::duration>(
        ftime - fs::file_time_type::clock::now() + std::chrono::system_clock::now());
    std::time_t tt = std::chrono::system_clock::to_time_t(sctp);
    std::tm tm_utc{};
    gmtime_s(&tm_utc, &tt);
    std::ostringstream oss;
    oss << std::put_time(&tm_utc, "%Y-%m-%dT%H:%M:%SZ");
    return oss.str();
}

bool wildcard_match(const std::string& pattern, const std::string& text) {
    const std::string p = to_lower_ascii(pattern);
    const std::string t = to_lower_ascii(text);
    std::size_t pi = 0, ti = 0, star = std::string::npos, match = 0;
    while (ti < t.size()) {
        if (pi < p.size() && (p[pi] == '?' || p[pi] == t[ti])) {
            ++pi;
            ++ti;
        } else if (pi < p.size() && p[pi] == '*') {
            star = pi++;
            match = ti;
        } else if (star != std::string::npos) {
            pi = star + 1;
            ti = ++match;
        } else {
            return false;
        }
    }
    while (pi < p.size() && p[pi] == '*') {
        ++pi;
    }
    return pi == p.size();
}

nlohmann::json entry_metadata(const fs::path& p) {
    std::error_code ec;
    const bool is_dir = fs::is_directory(p, ec);
    const bool is_reg = fs::is_regular_file(p, ec);
    std::uintmax_t size = 0;
    if (is_reg) {
        size = fs::file_size(p, ec);
        if (ec) size = 0;
    }
    auto mtime = fs::last_write_time(p, ec);
    std::string modified_at = ec ? "" : format_file_time(mtime);

    return {
        {"name", wide_to_utf8(p.filename().wstring())},
        {"path", wide_to_utf8(p.wstring())},
        {"is_directory", is_dir},
        {"is_file", is_reg},
        {"size_bytes", size},
        {"modified_at", modified_at}
    };
}

}  // namespace

PathValidator::PathValidator(std::vector<std::string> approved_directories) {
    set_approved_directories(std::move(approved_directories));
}

void PathValidator::set_approved_directories(std::vector<std::string> dirs) {
    approved_roots_.clear();
    for (const auto& d : dirs) {
        if (d.empty()) continue;
        std::error_code ec;
        fs::path p(utf8_to_wide(d));
        fs::path canon = fs::weakly_canonical(p, ec);
        if (!ec) {
            approved_roots_.push_back(canon);
        }
    }
}

bool PathValidator::has_reparse_point_in_chain(const fs::path& p) {
    fs::path cur;
    for (const auto& part : p) {
        cur /= part;
        if (cur.empty() || cur == p.root_name() || cur == p.root_path()) {
            continue;
        }
        DWORD attrs = GetFileAttributesW(cur.c_str());
        if (attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0) {
            return true;
        }
    }
    return false;
}

bool PathValidator::is_within_root(const fs::path& target, const fs::path& root) {
    std::string t = to_lower_ascii(wide_to_utf8(target.lexically_normal().wstring()));
    std::string r = to_lower_ascii(wide_to_utf8(root.lexically_normal().wstring()));
    while (r.size() > 3 && (r.back() == '\\' || r.back() == '/')) {
        r.pop_back();
    }
    if (t == r) {
        return true;
    }
    if (t.size() > r.size() && t.compare(0, r.size(), r) == 0) {
        return t[r.size()] == '\\' || t[r.size()] == '/';
    }
    return false;
}

core::Result<fs::path> PathValidator::validate_path(
    const std::string& raw_path,
    const nlohmann::json& capability_grant,
    bool allow_nonexistent_leaf) const {
    if (raw_path.empty()) {
        return core::Result<fs::path>::err(
            core::ErrorCode::InvalidPath, "Path cannot be empty");
    }
    if (raw_path.find('\0') != std::string::npos) {
        return core::Result<fs::path>::err(
            core::ErrorCode::InvalidPath, "Path contains null byte");
    }

    fs::path input(utf8_to_wide(raw_path));
    if (!input.is_absolute()) {
        return core::Result<fs::path>::err(
            core::ErrorCode::InvalidPath, "Path must be absolute", raw_path);
    }

    std::error_code ec;
    fs::path canonical;
    if (fs::exists(input, ec)) {
        if (has_reparse_point_in_chain(input)) {
            return core::Result<fs::path>::err(
                core::ErrorCode::PermissionDenied,
                "Reparse points, junctions, and symbolic links are blocked",
                raw_path);
        }
        canonical = fs::canonical(input, ec);
        if (ec) {
            return core::Result<fs::path>::err(
                core::ErrorCode::InvalidPath, "Failed to canonicalize path", ec.message());
        }
    } else if (allow_nonexistent_leaf) {
        fs::path parent = input.parent_path();
        if (parent.empty() || !fs::exists(parent, ec)) {
            return core::Result<fs::path>::err(
                core::ErrorCode::NotFound, "Parent directory does not exist", raw_path);
        }
        if (has_reparse_point_in_chain(parent)) {
            return core::Result<fs::path>::err(
                core::ErrorCode::PermissionDenied,
                "Reparse points, junctions, and symbolic links are blocked",
                raw_path);
        }
        fs::path canon_parent = fs::canonical(parent, ec);
        if (ec) {
            return core::Result<fs::path>::err(
                core::ErrorCode::InvalidPath, "Failed to canonicalize parent", ec.message());
        }
        canonical = canon_parent / input.filename();
    } else {
        return core::Result<fs::path>::err(
            core::ErrorCode::NotFound, "Path does not exist", raw_path);
    }

    // Collect effective approved roots: runtime configured + per-grant allowed_paths
    std::vector<fs::path> effective_roots = approved_roots_;
    if (capability_grant.is_object() && capability_grant.contains("allowed_paths") &&
        capability_grant["allowed_paths"].is_array()) {
        for (const auto& item : capability_grant["allowed_paths"]) {
            if (item.is_string()) {
                fs::path p(utf8_to_wide(item.get<std::string>()));
                fs::path c = fs::weakly_canonical(p, ec);
                if (!ec) {
                    effective_roots.push_back(c);
                }
            }
        }
    }

    if (effective_roots.empty()) {
        return core::Result<fs::path>::err(
            core::ErrorCode::PermissionDenied,
            "No approved directories configured for filesystem access");
    }

    const bool allowed = std::any_of(
        effective_roots.begin(),
        effective_roots.end(),
        [&canonical](const fs::path& root) { return is_within_root(canonical, root); });

    if (!allowed) {
        return core::Result<fs::path>::err(
            core::ErrorCode::PermissionDenied,
            "Path is outside approved directories",
            wide_to_utf8(canonical.wstring()));
    }

    return core::Result<fs::path>::ok(std::move(canonical));
}

FilesystemService::FilesystemService(std::vector<std::string> approved_directories)
    : validator_(std::move(approved_directories)) {}

core::Result<void> FilesystemService::initialize() {
    initialized_ = true;
    core::Logger::log_event(
        "filesystem",
        "initialized",
        {{"approved_roots", validator_.approved_roots().size()}});
    return core::Result<void>::ok();
}

void FilesystemService::shutdown() noexcept {
    initialized_ = false;
}

core::ServiceHealth FilesystemService::health_check() const {
    return core::ServiceHealth{
        name(),
        initialized_ ? core::ServiceState::Running : core::ServiceState::Stopped,
        initialized_,
        initialized_ ? "Filesystem service ready" : "Stopped",
        {{"approved_roots", validator_.approved_roots().size()}}
    };
}

void FilesystemService::register_handlers(ipc::OperationDispatcher& dispatcher) {
    dispatcher.register_handler(
        "filesystem.list_directory",
        [this](const ipc::IpcRequest& req, const core::CancellationToken& cancel) {
            return list_directory(req.arguments, req.capability_grant, cancel);
        });
    dispatcher.register_handler(
        "filesystem.read_file",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return read_file(req.arguments, req.capability_grant);
        });
    dispatcher.register_handler(
        "filesystem.create_file",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return create_file(req.arguments, req.capability_grant);
        });
    dispatcher.register_handler(
        "filesystem.create_directory",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return create_directory(req.arguments, req.capability_grant);
        });
    dispatcher.register_handler(
        "filesystem.write_file",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return write_file(req.arguments, req.capability_grant);
        });
    dispatcher.register_handler(
        "filesystem.copy_file",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return copy_file(req.arguments, req.capability_grant);
        });
    dispatcher.register_handler(
        "filesystem.move_file",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return move_file(req.arguments, req.capability_grant);
        });
    dispatcher.register_handler(
        "filesystem.rename_file",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return rename_file(req.arguments, req.capability_grant);
        });
    dispatcher.register_handler(
        "filesystem.delete_file",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return delete_file(req.arguments, req.capability_grant);
        });
    dispatcher.register_handler(
        "filesystem.search_files",
        [this](const ipc::IpcRequest& req, const core::CancellationToken& cancel) {
            return search_files(req.arguments, req.capability_grant, cancel);
        });
    dispatcher.register_handler(
        "filesystem.get_metadata",
        [this](const ipc::IpcRequest& req, const core::CancellationToken&) {
            return get_metadata(req.arguments, req.capability_grant);
        });
}

core::Result<nlohmann::json> FilesystemService::list_directory(
    const nlohmann::json& args,
    const nlohmann::json& grant,
    const core::CancellationToken& cancel) const {
    const std::string path_str = args.value("path", std::string{});
    auto valid = validator_.validate_path(path_str, grant, false);
    if (valid.is_err()) return core::Result<nlohmann::json>::err(valid.error());

    const fs::path dir = valid.value();
    std::error_code ec;
    if (!fs::is_directory(dir, ec)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidPath, "Path is not a directory", path_str);
    }

    const bool recursive = args.value("recursive", false);
    const std::size_t max_entries = args.value("max_entries", std::size_t{500});
    nlohmann::json entries = nlohmann::json::array();

    if (recursive) {
        for (const auto& entry : fs::recursive_directory_iterator(
                 dir, fs::directory_options::skip_permission_denied, ec)) {
            if (cancel.is_cancelled()) {
                return core::Result<nlohmann::json>::err(core::ErrorCode::Cancelled, "Cancelled");
            }
            if (entry.is_symlink(ec)) continue;
            entries.push_back(entry_metadata(entry.path()));
            if (entries.size() >= max_entries) break;
        }
    } else {
        for (const auto& entry : fs::directory_iterator(
                 dir, fs::directory_options::skip_permission_denied, ec)) {
            if (cancel.is_cancelled()) {
                return core::Result<nlohmann::json>::err(core::ErrorCode::Cancelled, "Cancelled");
            }
            if (entry.is_symlink(ec)) continue;
            entries.push_back(entry_metadata(entry.path()));
            if (entries.size() >= max_entries) break;
        }
    }

    return core::Result<nlohmann::json>::ok({
        {"path", wide_to_utf8(dir.wstring())},
        {"entries", entries},
        {"count", entries.size()}
    });
}

core::Result<nlohmann::json> FilesystemService::read_file(
    const nlohmann::json& args, const nlohmann::json& grant) const {
    const std::string path_str = args.value("path", std::string{});
    auto valid = validator_.validate_path(path_str, grant, false);
    if (valid.is_err()) return core::Result<nlohmann::json>::err(valid.error());

    const fs::path file_path = valid.value();
    std::error_code ec;
    if (!fs::is_regular_file(file_path, ec)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidPath, "Path is not a regular file", path_str);
    }

    const std::size_t max_bytes = std::min<std::size_t>(
        args.value("max_bytes", std::size_t{262144}), 512 * 1024);
    const std::size_t offset = args.value("offset", std::size_t{0});

    std::ifstream ifs(file_path, std::ios::binary);
    if (!ifs.is_open()) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "Failed to open file for reading", path_str);
    }
    if (offset > 0) {
        ifs.seekg(static_cast<std::streamoff>(offset), std::ios::beg);
    }
    std::string content(max_bytes, '\0');
    ifs.read(content.data(), static_cast<std::streamsize>(max_bytes));
    const std::size_t bytes_read = static_cast<std::size_t>(ifs.gcount());
    content.resize(bytes_read);

    return core::Result<nlohmann::json>::ok({
        {"path", wide_to_utf8(file_path.wstring())},
        {"content", content},
        {"bytes_read", bytes_read},
        {"truncated", !ifs.eof() && bytes_read == max_bytes}
    });
}

core::Result<nlohmann::json> FilesystemService::create_file(
    const nlohmann::json& args, const nlohmann::json& grant) const {
    const std::string path_str = args.value("path", std::string{});
    const bool overwrite = args.value("overwrite", false);
    auto valid = validator_.validate_path(path_str, grant, true);
    if (valid.is_err()) return core::Result<nlohmann::json>::err(valid.error());

    const fs::path file_path = valid.value();
    std::error_code ec;
    if (fs::exists(file_path, ec) && !overwrite) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::AlreadyExists, "File already exists", path_str);
    }

    const std::string content = args.value("content", std::string{});
    std::ofstream ofs(file_path, std::ios::binary | std::ios::trunc);
    if (!ofs.is_open()) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "Failed to create file", path_str);
    }
    ofs.write(content.data(), static_cast<std::streamsize>(content.size()));
    ofs.flush();
    if (!ofs) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "Failed while writing file", path_str);
    }

    return core::Result<nlohmann::json>::ok({
        {"path", wide_to_utf8(file_path.wstring())},
        {"bytes_written", content.size()},
        {"created", true}
    });
}

core::Result<nlohmann::json> FilesystemService::create_directory(
    const nlohmann::json& args, const nlohmann::json& grant) const {
    const std::string path_str = args.value("path", std::string{});
    auto valid = validator_.validate_path(path_str, grant, true);
    if (valid.is_err()) return core::Result<nlohmann::json>::err(valid.error());

    const fs::path dir_path = valid.value();
    std::error_code ec;
    const bool created = fs::create_directories(dir_path, ec);
    if (ec) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "Failed to create directory", ec.message());
    }
    return core::Result<nlohmann::json>::ok({
        {"path", wide_to_utf8(dir_path.wstring())},
        {"created", created || fs::exists(dir_path, ec)}
    });
}

core::Result<nlohmann::json> FilesystemService::write_file(
    const nlohmann::json& args, const nlohmann::json& grant) const {
    const std::string path_str = args.value("path", std::string{});
    const bool append = args.value("append", false);
    auto valid = validator_.validate_path(path_str, grant, true);
    if (valid.is_err()) return core::Result<nlohmann::json>::err(valid.error());

    const fs::path file_path = valid.value();
    const std::string content = args.value("content", std::string{});
    const auto mode = std::ios::binary | (append ? std::ios::app : std::ios::trunc);
    std::ofstream ofs(file_path, mode);
    if (!ofs.is_open()) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "Failed to open file for writing", path_str);
    }
    ofs.write(content.data(), static_cast<std::streamsize>(content.size()));
    ofs.flush();

    return core::Result<nlohmann::json>::ok({
        {"path", wide_to_utf8(file_path.wstring())},
        {"bytes_written", content.size()},
        {"appended", append}
    });
}

core::Result<nlohmann::json> FilesystemService::copy_file(
    const nlohmann::json& args, const nlohmann::json& grant) const {
    auto src = validator_.validate_path(args.value("source", std::string{}), grant, false);
    if (src.is_err()) return core::Result<nlohmann::json>::err(src.error());
    auto dst = validator_.validate_path(args.value("destination", std::string{}), grant, true);
    if (dst.is_err()) return core::Result<nlohmann::json>::err(dst.error());

    const bool overwrite = args.value("overwrite", false);
    std::error_code ec;
    fs::path dst_path = dst.value();
    if (fs::is_directory(dst_path, ec)) {
        dst_path /= src.value().filename();
    }
    const auto opt = overwrite ? fs::copy_options::overwrite_existing : fs::copy_options::none;
    if (!fs::copy_file(src.value(), dst_path, opt, ec)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "Failed to copy file", ec.message());
    }
    return core::Result<nlohmann::json>::ok({
        {"source", wide_to_utf8(src.value().wstring())},
        {"destination", wide_to_utf8(dst_path.wstring())},
        {"copied", true}
    });
}

core::Result<nlohmann::json> FilesystemService::move_file(
    const nlohmann::json& args, const nlohmann::json& grant) const {
    auto src = validator_.validate_path(args.value("source", std::string{}), grant, false);
    if (src.is_err()) return core::Result<nlohmann::json>::err(src.error());
    auto dst = validator_.validate_path(args.value("destination", std::string{}), grant, true);
    if (dst.is_err()) return core::Result<nlohmann::json>::err(dst.error());

    const bool overwrite = args.value("overwrite", false);
    std::error_code ec;
    fs::path dst_path = dst.value();
    if (fs::is_directory(dst_path, ec)) {
        dst_path /= src.value().filename();
    }
    if (fs::exists(dst_path, ec) && !overwrite) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::AlreadyExists, "Destination already exists");
    }
    fs::rename(src.value(), dst_path, ec);
    if (ec) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "Failed to move file", ec.message());
    }
    return core::Result<nlohmann::json>::ok({
        {"source", wide_to_utf8(src.value().wstring())},
        {"destination", wide_to_utf8(dst_path.wstring())},
        {"moved", true}
    });
}

core::Result<nlohmann::json> FilesystemService::rename_file(
    const nlohmann::json& args, const nlohmann::json& grant) const {
    auto src = validator_.validate_path(args.value("path", std::string{}), grant, false);
    if (src.is_err()) return core::Result<nlohmann::json>::err(src.error());

    const std::string new_name = args.value("new_name", std::string{});
    if (new_name.empty() || new_name.find('\\') != std::string::npos ||
        new_name.find('/') != std::string::npos || new_name == "." || new_name == "..") {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidPath, "Invalid new_name for rename", new_name);
    }

    const fs::path dst = src.value().parent_path() / utf8_to_wide(new_name);
    std::error_code ec;
    if (fs::exists(dst, ec)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::AlreadyExists, "Target name already exists");
    }
    fs::rename(src.value(), dst, ec);
    if (ec) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "Failed to rename file", ec.message());
    }
    return core::Result<nlohmann::json>::ok({
        {"old_path", wide_to_utf8(src.value().wstring())},
        {"new_path", wide_to_utf8(dst.wstring())}
    });
}

core::Result<nlohmann::json> FilesystemService::delete_file(
    const nlohmann::json& args, const nlohmann::json& grant) const {
    const bool approved = args.value("approved", false) ||
                          (grant.is_object() && grant.value("approved", false));
    if (!approved) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::PermissionDenied,
            "Destructive delete_file requires explicit approval");
    }

    auto valid = validator_.validate_path(args.value("path", std::string{}), grant, false);
    if (valid.is_err()) return core::Result<nlohmann::json>::err(valid.error());

    std::error_code ec;
    if (!fs::is_regular_file(valid.value(), ec)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::InvalidPath, "Only regular files may be deleted via delete_file");
    }
    if (!fs::remove(valid.value(), ec)) {
        return core::Result<nlohmann::json>::err(
            core::ErrorCode::SystemError, "Failed to delete file", ec.message());
    }
    return core::Result<nlohmann::json>::ok({
        {"path", wide_to_utf8(valid.value().wstring())},
        {"deleted", true}
    });
}

core::Result<nlohmann::json> FilesystemService::search_files(
    const nlohmann::json& args,
    const nlohmann::json& grant,
    const core::CancellationToken& cancel) const {
    auto valid = validator_.validate_path(args.value("root", std::string{}), grant, false);
    if (valid.is_err()) return core::Result<nlohmann::json>::err(valid.error());

    const std::string pattern = args.value("pattern", std::string{"*"});
    const bool recursive = args.value("recursive", true);
    const std::size_t max_results = args.value("max_results", std::size_t{200});

    nlohmann::json matches = nlohmann::json::array();
    std::error_code ec;

    auto handle_entry = [&](const fs::directory_entry& entry) {
        if (entry.is_symlink(ec)) return;
        const std::string fname = wide_to_utf8(entry.path().filename().wstring());
        if (wildcard_match(pattern, fname)) {
            matches.push_back(entry_metadata(entry.path()));
        }
    };

    if (recursive) {
        for (const auto& entry : fs::recursive_directory_iterator(
                 valid.value(), fs::directory_options::skip_permission_denied, ec)) {
            if (cancel.is_cancelled()) {
                return core::Result<nlohmann::json>::err(core::ErrorCode::Cancelled, "Cancelled");
            }
            handle_entry(entry);
            if (matches.size() >= max_results) break;
        }
    } else {
        for (const auto& entry : fs::directory_iterator(
                 valid.value(), fs::directory_options::skip_permission_denied, ec)) {
            if (cancel.is_cancelled()) {
                return core::Result<nlohmann::json>::err(core::ErrorCode::Cancelled, "Cancelled");
            }
            handle_entry(entry);
            if (matches.size() >= max_results) break;
        }
    }

    return core::Result<nlohmann::json>::ok({
        {"root", wide_to_utf8(valid.value().wstring())},
        {"pattern", pattern},
        {"matches", matches},
        {"count", matches.size()}
    });
}

core::Result<nlohmann::json> FilesystemService::get_metadata(
    const nlohmann::json& args, const nlohmann::json& grant) const {
    auto valid = validator_.validate_path(args.value("path", std::string{}), grant, false);
    if (valid.is_err()) return core::Result<nlohmann::json>::err(valid.error());
    return core::Result<nlohmann::json>::ok(entry_metadata(valid.value()));
}

}  // namespace aegisos::filesystem
