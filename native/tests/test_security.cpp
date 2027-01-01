#include "security/capability_validator.hpp"

#include <gtest/gtest.h>
#include <chrono>

namespace {

using namespace aegisos::core;
using namespace aegisos::ipc;
using namespace aegisos::security;

std::int64_t future_epoch(int seconds = 120) {
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch())
               .count() +
           seconds;
}

TEST(CapabilityValidatorTest, AllowsValidGrantAndEnforcesSingleUseAndRevocation) {
    CapabilityValidator validator(true);

    IpcRequest req;
    req.request_id = "r1";
    req.operation = "filesystem.read_file";
    req.capability_grant = {
        {"grant_id", "g-1"},
        {"capabilities", {"filesystem.read"}},
        {"expires_at", future_epoch(60)},
        {"single_use", true}
    };

    EXPECT_TRUE(validator.authorize(req).is_ok());
    // Replay of single-use grant must fail
    auto replay = validator.authorize(req);
    EXPECT_TRUE(replay.is_err());
    EXPECT_EQ(replay.error().code, ErrorCode::PermissionDenied);

    // Revoked multi-use grant must fail
    IpcRequest req2;
    req2.request_id = "r2";
    req2.operation = "process.list";
    req2.capability_grant = {
        {"grant_id", "g-2"},
        {"capabilities", {"process.list"}},
        {"expires_at", future_epoch(60)},
        {"single_use", false}
    };
    EXPECT_TRUE(validator.authorize(req2).is_ok());
    validator.revoke_grant("g-2");
    auto after_revoke = validator.authorize(req2);
    EXPECT_TRUE(after_revoke.is_err());
    EXPECT_EQ(after_revoke.error().code, ErrorCode::PermissionDenied);
}

TEST(CapabilityValidatorTest, RejectsMissingExpiredAndWrongCapability) {
    CapabilityValidator validator(true);

    IpcRequest missing;
    missing.request_id = "r-miss";
    missing.operation = "filesystem.delete_file";
    EXPECT_TRUE(validator.authorize(missing).is_err());

    IpcRequest expired;
    expired.request_id = "r-exp";
    expired.operation = "filesystem.read_file";
    expired.capability_grant = {
        {"grant_id", "g-exp"},
        {"capabilities", {"filesystem.read"}},
        {"expires_at", future_epoch(-10)}
    };
    EXPECT_TRUE(validator.authorize(expired).is_err());

    IpcRequest wrong_cap;
    wrong_cap.request_id = "r-wrong";
    wrong_cap.operation = "filesystem.delete_file";
    wrong_cap.capability_grant = {
        {"grant_id", "g-wrong"},
        {"capabilities", {"filesystem.read"}},
        {"expires_at", future_epoch(60)}
    };
    EXPECT_TRUE(validator.authorize(wrong_cap).is_err());
}

TEST(CapabilityValidatorTest, DispatcherBlocksUnauthorizedRequests) {
    OperationDispatcher dispatcher;
    CapabilityValidator validator(true);
    dispatcher.set_authorizer([&validator](const IpcRequest& r) {
        return validator.authorize(r);
    });
    dispatcher.register_handler(
        "filesystem.read_file",
        [](const IpcRequest&, const CancellationToken&) {
            return Result<nlohmann::json>::ok({{"ok", true}});
        });

    IpcRequest req;
    req.request_id = "r-disp";
    req.operation = "filesystem.read_file";

    CancellationSource cancel;
    auto resp = dispatcher.dispatch(req, cancel.token());
    EXPECT_FALSE(resp.success);
    ASSERT_TRUE(resp.error.has_value());
    EXPECT_EQ(resp.error->code, ErrorCode::PermissionDenied);
}

}  // namespace
