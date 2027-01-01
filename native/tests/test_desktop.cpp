#include "desktop/desktop_service.hpp"

#include <gtest/gtest.h>

namespace {

using namespace aegisos::core;
using namespace aegisos::desktop;

TEST(DesktopServiceTest, ListsWindowsAndEnforcesAuthorization) {
    DesktopService svc;
    ASSERT_TRUE(svc.initialize().is_ok());

    auto list_res = svc.list_windows({{"limit", 20}});
    ASSERT_TRUE(list_res.is_ok());
    EXPECT_TRUE(list_res.value()["windows"].is_array());

    // Screenshot without approval must be denied
    auto denied_ss = svc.capture_screenshot(nlohmann::json::object(), nlohmann::json::object());
    EXPECT_TRUE(denied_ss.is_err());
    EXPECT_EQ(denied_ss.error().code, ErrorCode::PermissionDenied);

    // Input automation without approval must be denied
    CancellationSource cancel;
    auto denied_inp = svc.send_input_sequence(
        {{"actions", {{{"type", "mouse_scroll"}, {"delta", 0}}}}},
        nlohmann::json::object(),
        cancel.token());
    EXPECT_TRUE(denied_inp.is_err());
    EXPECT_EQ(denied_inp.error().code, ErrorCode::PermissionDenied);
}

}  // namespace
