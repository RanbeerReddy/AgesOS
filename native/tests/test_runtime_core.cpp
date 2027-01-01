#include "core/cancellation.hpp"
#include "core/config.hpp"
#include "core/error.hpp"
#include "core/logger.hpp"
#include "core/runtime.hpp"

#include <gtest/gtest.h>
#include <atomic>
#include <stdexcept>
#include <vector>

namespace {

using namespace aegisos::core;

class MockService : public INativeService {
public:
    MockService(std::string name,
                bool fail_init = false,
                bool throw_init = false,
                bool throw_health = false,
                std::vector<std::string>* shutdown_order = nullptr)
        : name_(std::move(name)),
          fail_init_(fail_init),
          throw_init_(throw_init),
          throw_health_(throw_health),
          shutdown_order_(shutdown_order) {}

    std::string name() const override { return name_; }

    Result<void> initialize() override {
        if (throw_init_) {
            throw std::runtime_error("boom on init");
        }
        if (fail_init_) {
            return Result<void>::err(ErrorCode::ServiceFailed, "init failed");
        }
        running_ = true;
        return Result<void>::ok();
    }

    void shutdown() noexcept override {
        running_ = false;
        if (shutdown_order_) {
            shutdown_order_->push_back(name_);
        }
    }

    ServiceHealth health_check() const override {
        if (throw_health_) {
            throw std::runtime_error("boom on health");
        }
        return ServiceHealth{
            name_,
            running_ ? ServiceState::Running : ServiceState::Stopped,
            running_,
            running_ ? "ok" : "stopped",
            {{"mock", true}}
        };
    }

private:
    std::string name_;
    bool fail_init_;
    bool throw_init_;
    bool throw_health_;
    bool running_{false};
    std::vector<std::string>* shutdown_order_;
};

TEST(RuntimeConfigTest, DefaultConfigIsValid) {
    RuntimeConfig cfg;
    EXPECT_TRUE(cfg.validate().is_ok());
}

TEST(RuntimeConfigTest, InvalidConfigRejected) {
    RuntimeConfig cfg;
    cfg.pipe_name = "";
    auto res = cfg.validate();
    EXPECT_TRUE(res.is_err());
    EXPECT_EQ(res.error().code, ErrorCode::InvalidConfig);
}

TEST(RuntimeConfigTest, JsonRoundTrip) {
    RuntimeConfig cfg;
    cfg.log_level = "debug";
    cfg.max_concurrent_requests = 8;
    cfg.approved_directories = {R"(C:\Users\Example\Projects)"};

    auto parsed = RuntimeConfig::from_json(cfg.to_json());
    ASSERT_TRUE(parsed.is_ok());
    EXPECT_EQ(parsed.value().log_level, "debug");
    EXPECT_EQ(parsed.value().max_concurrent_requests, 8u);
    ASSERT_EQ(parsed.value().approved_directories.size(), 1u);
}

TEST(CancellationTest, TokenReflectsCancellationAndInvokesCallbacks) {
    CancellationSource source;
    auto token = source.token();
    EXPECT_FALSE(token.is_cancelled());

    std::atomic<int> calls{0};
    token.on_cancel([&]() { calls.fetch_add(1); });

    source.cancel();
    EXPECT_TRUE(token.is_cancelled());
    EXPECT_EQ(calls.load(), 1);

    // Late registration invokes immediately.
    token.on_cancel([&]() { calls.fetch_add(1); });
    EXPECT_EQ(calls.load(), 2);
}

TEST(NativeRuntimeTest, LifecycleAndReverseShutdownOrder) {
    RuntimeConfig cfg;
    cfg.log_to_console = false;
    NativeRuntime runtime(cfg);

    std::vector<std::string> shutdown_order;
    ASSERT_TRUE(runtime.register_service(
        std::make_shared<MockService>("first", false, false, false, &shutdown_order)).is_ok());
    ASSERT_TRUE(runtime.register_service(
        std::make_shared<MockService>("second", false, false, false, &shutdown_order)).is_ok());

    ASSERT_TRUE(runtime.initialize().is_ok());
    EXPECT_EQ(runtime.state(), RuntimeState::Running);

    auto report = runtime.health_report();
    EXPECT_EQ(report["runtime_state"], "RUNNING");
    ASSERT_EQ(report["services"].size(), 2u);
    EXPECT_TRUE(report["services"][0]["healthy"].get<bool>());

    runtime.shutdown();
    EXPECT_EQ(runtime.state(), RuntimeState::Stopped);
    EXPECT_TRUE(runtime.cancellation_token().is_cancelled());
    ASSERT_EQ(shutdown_order.size(), 2u);
    EXPECT_EQ(shutdown_order[0], "second");
    EXPECT_EQ(shutdown_order[1], "first");
}

TEST(NativeRuntimeTest, FailingServiceIsolatesFailureAndDegradesRuntime) {
    RuntimeConfig cfg;
    cfg.log_to_console = false;
    NativeRuntime runtime(cfg);

    ASSERT_TRUE(runtime.register_service(std::make_shared<MockService>("healthy")).is_ok());
    ASSERT_TRUE(runtime.register_service(std::make_shared<MockService>("failing", true)).is_ok());
    ASSERT_TRUE(runtime.register_service(std::make_shared<MockService>("throwing", false, true)).is_ok());

    ASSERT_TRUE(runtime.initialize().is_ok());
    EXPECT_EQ(runtime.state(), RuntimeState::Degraded);

    auto report = runtime.health_report();
    EXPECT_EQ(report["runtime_state"], "DEGRADED");
    EXPECT_TRUE(report["services"][0]["healthy"].get<bool>());
    EXPECT_FALSE(report["services"][1]["healthy"].get<bool>());
    EXPECT_FALSE(report["services"][2]["healthy"].get<bool>());

    runtime.shutdown();
}

TEST(NativeRuntimeTest, RejectsDuplicateAndNullServices) {
    NativeRuntime runtime;
    EXPECT_TRUE(runtime.register_service(nullptr).is_err());
    EXPECT_TRUE(runtime.register_service(std::make_shared<MockService>("dup")).is_ok());
    auto dup = runtime.register_service(std::make_shared<MockService>("dup"));
    EXPECT_TRUE(dup.is_err());
    EXPECT_EQ(dup.error().code, ErrorCode::AlreadyExists);
}

}  // namespace
