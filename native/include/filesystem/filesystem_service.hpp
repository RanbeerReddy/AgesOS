#pragma once

#include "core/cancellation.hpp"
#include "core/error.hpp"
#include "core/service.hpp"
#include "ipc/protocol.hpp"

#include <filesystem>
#include <nlohmann/json.hpp>
#include <string>
#include <vector>

namespace aegisos::filesystem {

class PathValidator {
public:
    explicit PathValidator(std::vector<std::string> approved_directories = {});

    void set_approved_directories(std::vector<std::string> dirs);
    [[nodiscard]] const std::vector<std::filesystem::path>& approved_roots() const noexcept {
        return approved_roots_;
    }

    [[nodiscard]] core::Result<std::filesystem::path> validate_path(
        const std::string& raw_path,
        const nlohmann::json& capability_grant = nlohmann::json::object(),
        bool allow_nonexistent_leaf = false) const;

private:
    [[nodiscard]] static bool has_reparse_point_in_chain(const std::filesystem::path& p);
    [[nodiscard]] static bool is_within_root(const std::filesystem::path& target,
                                             const std::filesystem::path& root);

    std::vector<std::filesystem::path> approved_roots_;
};

class FilesystemService : public core::INativeService {
public:
    explicit FilesystemService(std::vector<std::string> approved_directories = {});

    [[nodiscard]] std::string name() const override { return "filesystem"; }
    [[nodiscard]] core::Result<void> initialize() override;
    void shutdown() noexcept override;
    [[nodiscard]] core::ServiceHealth health_check() const override;

    void register_handlers(ipc::OperationDispatcher& dispatcher);

    [[nodiscard]] core::Result<nlohmann::json> list_directory(
        const nlohmann::json& args,
        const nlohmann::json& grant,
        const core::CancellationToken& cancel) const;
    [[nodiscard]] core::Result<nlohmann::json> read_file(
        const nlohmann::json& args, const nlohmann::json& grant) const;
    [[nodiscard]] core::Result<nlohmann::json> create_file(
        const nlohmann::json& args, const nlohmann::json& grant) const;
    [[nodiscard]] core::Result<nlohmann::json> create_directory(
        const nlohmann::json& args, const nlohmann::json& grant) const;
    [[nodiscard]] core::Result<nlohmann::json> write_file(
        const nlohmann::json& args, const nlohmann::json& grant) const;
    [[nodiscard]] core::Result<nlohmann::json> copy_file(
        const nlohmann::json& args, const nlohmann::json& grant) const;
    [[nodiscard]] core::Result<nlohmann::json> move_file(
        const nlohmann::json& args, const nlohmann::json& grant) const;
    [[nodiscard]] core::Result<nlohmann::json> rename_file(
        const nlohmann::json& args, const nlohmann::json& grant) const;
    [[nodiscard]] core::Result<nlohmann::json> delete_file(
        const nlohmann::json& args, const nlohmann::json& grant) const;
    [[nodiscard]] core::Result<nlohmann::json> search_files(
        const nlohmann::json& args,
        const nlohmann::json& grant,
        const core::CancellationToken& cancel) const;
    [[nodiscard]] core::Result<nlohmann::json> get_metadata(
        const nlohmann::json& args, const nlohmann::json& grant) const;

private:
    PathValidator validator_;
    bool initialized_{false};
};

}  // namespace aegisos::filesystem
