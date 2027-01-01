#pragma once

#include <atomic>
#include <functional>
#include <memory>
#include <mutex>
#include <vector>

namespace aegisos::core {

class CancellationState {
public:
    void cancel() noexcept {
        bool expected = false;
        if (cancelled_.compare_exchange_strong(expected, true, std::memory_order_acq_rel)) {
            std::vector<std::function<void()>> callbacks;
            {
                std::lock_guard<std::mutex> lock(mutex_);
                callbacks.swap(callbacks_);
            }
            for (auto& cb : callbacks) {
                try {
                    if (cb) cb();
                } catch (...) {
                    // Cancellation callbacks must not propagate exceptions.
                }
            }
        }
    }

    [[nodiscard]] bool is_cancelled() const noexcept {
        return cancelled_.load(std::memory_order_acquire);
    }

    void on_cancel(std::function<void()> callback) {
        if (!callback) return;
        bool already_cancelled = false;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            if (cancelled_.load(std::memory_order_acquire)) {
                already_cancelled = true;
            } else {
                callbacks_.push_back(std::move(callback));
            }
        }
        if (already_cancelled) {
            try {
                callback();
            } catch (...) {
            }
        }
    }

private:
    std::atomic<bool> cancelled_{false};
    std::mutex mutex_;
    std::vector<std::function<void()>> callbacks_;
};

class CancellationToken {
public:
    CancellationToken() = default;
    explicit CancellationToken(std::shared_ptr<CancellationState> state)
        : state_(std::move(state)) {}

    [[nodiscard]] bool is_cancelled() const noexcept {
        return state_ && state_->is_cancelled();
    }

    [[nodiscard]] bool can_be_cancelled() const noexcept {
        return static_cast<bool>(state_);
    }

    void on_cancel(std::function<void()> callback) const {
        if (state_) {
            state_->on_cancel(std::move(callback));
        }
    }

private:
    std::shared_ptr<CancellationState> state_;
};

class CancellationSource {
public:
    CancellationSource() : state_(std::make_shared<CancellationState>()) {}

    [[nodiscard]] CancellationToken token() const noexcept {
        return CancellationToken(state_);
    }

    void cancel() noexcept {
        if (state_) {
            state_->cancel();
        }
    }

    [[nodiscard]] bool is_cancelled() const noexcept {
        return state_ && state_->is_cancelled();
    }

private:
    std::shared_ptr<CancellationState> state_;
};

}  // namespace aegisos::core
