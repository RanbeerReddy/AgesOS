#include "process/process_service.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Windows.h>
#include <gtest/gtest.h>

namespace {

using namespace aegisos::core;
using namespace aegisos::process;

TEST(ProcessServiceTest, ListsAndInspectsCurrentProcess) {
    ProcessService svc;
    ASSERT_TRUE(svc.initialize().is_ok());

    auto list_res = svc.list_processes({{"limit", 50}});
    ASSERT_TRUE(list_res.is_ok());
    EXPECT_GT(list_res.value()["count"].get<std::size_t>(), 0u);

    const DWORD self_pid = GetCurrentProcessId();
    auto details_res = svc.get_process_details({{"pid", self_pid}});
    ASSERT_TRUE(details_res.is_ok());
    EXPECT_TRUE(details_res.value()["running"].get<bool>());
    EXPECT_GT(details_res.value()["rss_bytes"].get<std::uint64_t>(), 0u);
}

TEST(ProcessServiceTest, LaunchRequiresApprovalAndCapturesOutput) {
    ProcessService svc;
    ASSERT_TRUE(svc.initialize().is_ok());
    CancellationSource cancel;

    // Without approval -> PermissionDenied
    auto denied = svc.launch_process(
        {{"executable", "cmd.exe"}, {"args", {"/c", "echo", "hi"}}},
        nlohmann::json::object(),
        cancel.token());
    EXPECT_TRUE(denied.is_err());
    EXPECT_EQ(denied.error().code, ErrorCode::PermissionDenied);

    // With approval -> launches and captures stdout
    auto ok = svc.launch_process(
        {
            {"executable", "cmd.exe"},
            {"args", {"/c", "echo", "aegisos_ok"}},
            {"approved", true},
            {"wait", true}
        },
        nlohmann::json::object(),
        cancel.token());
    ASSERT_TRUE(ok.is_ok());
    EXPECT_EQ(ok.value()["exit_code"].get<DWORD>(), 0u);
    EXPECT_NE(ok.value()["stdout"].get<std::string>().find("aegisos_ok"), std::string::npos);
}

TEST(ProcessServiceTest, BlocksTerminatingProtectedProcessesAndUnapproved) {
    ProcessService svc;
    ASSERT_TRUE(svc.initialize().is_ok());

    // Cannot terminate self even if approved
    auto self_term = svc.terminate_process(
        {{"pid", GetCurrentProcessId()}, {"approved", true}},
        nlohmann::json::object());
    EXPECT_TRUE(self_term.is_err());
    EXPECT_EQ(self_term.error().code, ErrorCode::PermissionDenied);

    // Cannot terminate unmanaged process without approval
    auto unapproved = svc.terminate_process(
        {{"pid", 4}},
        nlohmann::json::object());
    EXPECT_TRUE(unapproved.is_err());
    EXPECT_EQ(unapproved.error().code, ErrorCode::PermissionDenied);
}

}  // namespace
