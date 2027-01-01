#include "system/system_monitor.hpp"

#include <gtest/gtest.h>

namespace {

using namespace aegisos::system;

TEST(SystemMonitorTest, CollectsRealMetricsAndSystemInfo) {
    SystemMonitorService svc;
    ASSERT_TRUE(svc.initialize().is_ok());

    auto metrics = svc.get_metrics();
    ASSERT_TRUE(metrics.is_ok());
    EXPECT_GE(metrics.value()["cpu_percent"].get<double>(), 0.0);
    EXPECT_LE(metrics.value()["cpu_percent"].get<double>(), 100.0);
    EXPECT_GT(metrics.value()["memory"]["total_bytes"].get<std::uint64_t>(), 0u);
    EXPECT_FALSE(metrics.value()["disks"].empty());

    auto info = svc.get_system_info();
    ASSERT_TRUE(info.is_ok());
    EXPECT_EQ(info.value()["os"], "Windows");
    EXPECT_GT(info.value()["logical_processors"].get<std::uint32_t>(), 0u);
}

}  // namespace
