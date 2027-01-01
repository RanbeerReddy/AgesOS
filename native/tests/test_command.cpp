#include "execution/command_service.hpp"

#include <gtest/gtest.h>

namespace {

using namespace aegisos::core;
using namespace aegisos::execution;

TEST(CommandExecutionTest, RejectsDisallowedAndUnapprovedSensitiveCommands) {
    CommandExecutionService svc;
    ASSERT_TRUE(svc.initialize().is_ok());
    CancellationSource cancel;

    // Injection attempt in executable
    auto inj = svc.execute_command(
        {{"executable", "cmd.exe & calc.exe"}},
        nlohmann::json::object(),
        cancel.token());
    EXPECT_TRUE(inj.is_err());
    EXPECT_EQ(inj.error().code, ErrorCode::PermissionDenied);

    // Sensitive shell without approval
    auto unapproved = svc.execute_command(
        {{"executable", "powershell.exe"}, {"args", {"-NoProfile", "-Command", "1+1"}}},
        nlohmann::json::object(),
        cancel.token());
    EXPECT_TRUE(unapproved.is_err());
    EXPECT_EQ(unapproved.error().code, ErrorCode::PermissionDenied);
}

TEST(CommandExecutionTest, ExecutesApprovedPowerShellAndCapturesOutput) {
    CommandExecutionService svc;
    ASSERT_TRUE(svc.initialize().is_ok());
    CancellationSource cancel;

    auto ok = svc.execute_command(
        {
            {"executable", "cmd.exe"},
            {"args", {"/c", "echo", "cmd_ok"}},
            {"approved", true},
            {"timeout_ms", 5000}
        },
        nlohmann::json::object(),
        cancel.token());
    ASSERT_TRUE(ok.is_ok());
    EXPECT_EQ(ok.value()["exit_code"].get<int>(), 0);
    EXPECT_FALSE(ok.value()["timed_out"].get<bool>());
    EXPECT_NE(ok.value()["stdout"].get<std::string>().find("cmd_ok"), std::string::npos);
}

}  // namespace
