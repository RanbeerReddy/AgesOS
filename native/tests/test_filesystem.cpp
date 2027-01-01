#include "filesystem/filesystem_service.hpp"

#include <gtest/gtest.h>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <string>

namespace {

using namespace aegisos::core;
using namespace aegisos::filesystem;
namespace fs = std::filesystem;

class FilesystemTest : public ::testing::Test {
protected:
    void SetUp() override {
        auto base = fs::temp_directory_path() / "aegisos_fs_test_root";
        fs::remove_all(base);
        approved_dir_ = base / "approved";
        outside_dir_ = base / "approved_outside";
        fs::create_directories(approved_dir_);
        fs::create_directories(outside_dir_);

        std::ofstream ofs(outside_dir_ / "secret.txt");
        ofs << "top-secret";
    }

    void TearDown() override {
        auto base = fs::temp_directory_path() / "aegisos_fs_test_root";
        std::error_code ec;
        fs::remove_all(base, ec);
    }

    fs::path approved_dir_;
    fs::path outside_dir_;
};

TEST_F(FilesystemTest, CrudSearchAndMetadataWithinApprovedDir) {
    FilesystemService svc({approved_dir_.string()});
    ASSERT_TRUE(svc.initialize().is_ok());

    CancellationSource cancel;
    const nlohmann::json grant = nlohmann::json::object();

    const std::string file_a = (approved_dir_ / "hello.py").string();
    auto create_res = svc.create_file(
        {{"path", file_a}, {"content", "print('hi')\n"}}, grant);
    ASSERT_TRUE(create_res.is_ok());

    auto read_res = svc.read_file({{"path", file_a}}, grant);
    ASSERT_TRUE(read_res.is_ok());
    EXPECT_EQ(read_res.value()["content"], "print('hi')\n");

    auto meta_res = svc.get_metadata({{"path", file_a}}, grant);
    ASSERT_TRUE(meta_res.is_ok());
    EXPECT_TRUE(meta_res.value()["is_file"].get<bool>());
    EXPECT_EQ(meta_res.value()["size_bytes"].get<std::size_t>(), 12u);

    auto search_res = svc.search_files(
        {{"root", approved_dir_.string()}, {"pattern", "*.py"}}, grant, cancel.token());
    ASSERT_TRUE(search_res.is_ok());
    EXPECT_EQ(search_res.value()["count"].get<std::size_t>(), 1u);

    const std::string file_b = (approved_dir_ / "copy.py").string();
    ASSERT_TRUE(svc.copy_file({{"source", file_a}, {"destination", file_b}}, grant).is_ok());
    ASSERT_TRUE(svc.rename_file({{"path", file_b}, {"new_name", "renamed.py"}}, grant).is_ok());

    // Delete without approval must fail
    const std::string renamed = (approved_dir_ / "renamed.py").string();
    auto unapproved_del = svc.delete_file({{"path", renamed}}, grant);
    EXPECT_TRUE(unapproved_del.is_err());
    EXPECT_EQ(unapproved_del.error().code, ErrorCode::PermissionDenied);

    // Delete with approval succeeds
    auto approved_del = svc.delete_file({{"path", renamed}, {"approved", true}}, grant);
    EXPECT_TRUE(approved_del.is_ok());
}

TEST_F(FilesystemTest, BlocksTraversalAndSiblingPrefixEscape) {
    FilesystemService svc({approved_dir_.string()});
    ASSERT_TRUE(svc.initialize().is_ok());

    const nlohmann::json grant = nlohmann::json::object();

    // Traversal via ..
    const std::string traversal = (approved_dir_ / ".." / "approved_outside" / "secret.txt").string();
    auto res1 = svc.read_file({{"path", traversal}}, grant);
    EXPECT_TRUE(res1.is_err());
    EXPECT_EQ(res1.error().code, ErrorCode::PermissionDenied);

    // Sibling prefix bypass (approved vs approved_outside)
    const std::string sibling = (outside_dir_ / "secret.txt").string();
    auto res2 = svc.read_file({{"path", sibling}}, grant);
    EXPECT_TRUE(res2.is_err());
    EXPECT_EQ(res2.error().code, ErrorCode::PermissionDenied);

    // Relative path rejected
    auto res3 = svc.read_file({{"path", "relative.txt"}}, grant);
    EXPECT_TRUE(res3.is_err());
    EXPECT_EQ(res3.error().code, ErrorCode::InvalidPath);
}

}  // namespace
