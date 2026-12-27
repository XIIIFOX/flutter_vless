#pragma once
#include "preparation_report.h"
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <optional>
#include <string>

namespace flutter_vless::native {
// Start and Stop own the same serial queue. Wake Start as soon as Stop is
// requested, leaving worker joins and any WFP release to the queued Stop.
class StartupWaiter {
 public:
  class StopRequest {
   public:
    explicit StopRequest(StartupWaiter& owner) : owner_(owner) {
      {
        std::lock_guard<std::mutex> lock(owner_.mutex_);
        ++owner_.pending_stops_;
      }
      owner_.changed_.notify_all();
    }
    ~StopRequest() { --owner_.pending_stops_; }
    StopRequest(const StopRequest&) = delete;
    StopRequest& operator=(const StopRequest&) = delete;

   private:
    StartupWaiter& owner_;
  };

  bool StopPending() const { return pending_stops_.load() != 0; }

  // The first default route can appear after login or network bring-up.
  // Never sleep on a ready network or keep waiting after an explicit Stop.
  template <class Lookup>
  std::optional<std::string> FindUnderlay(std::chrono::steady_clock::time_point deadline, Lookup lookup) {
    while (!StopPending()) {
      auto name = lookup();
      if (StopPending()) break;
      if (name) return name;
      const auto now = std::chrono::steady_clock::now();
      if (now >= deadline) break;
      const auto next = now + std::chrono::milliseconds(100);
      std::unique_lock<std::mutex> lock(mutex_);
      changed_.wait_until(lock, next < deadline ? next : deadline, [this] { return StopPending(); });
    }
    return std::nullopt;
  }

  void Finish(preparation::StartupCompletion& startup, bool ready, preparation::Stage stage,
              const preparation::Report* report = nullptr) {
    {
      std::lock_guard<std::mutex> lock(mutex_);
      if (startup.finished) return;
      startup.ready = ready;
      startup.stage = stage;
      if (report) startup.report = *report;
      startup.finished = true;
    }
    changed_.notify_all();
  }

  bool Wait(const preparation::StartupCompletion& startup, const std::atomic<bool>& running,
            std::chrono::milliseconds timeout, preparation::StartupOutcome* outcome) {
    std::unique_lock<std::mutex> lock(mutex_);
    changed_.wait_for(lock, timeout, [&] { return startup.finished || StopPending(); });
    const bool ready = !StopPending() && startup.finished && startup.ready && running.load();
    if (outcome) {
      if (ready) outcome->Succeed(startup.report);
      else outcome->Fail(startup.stage);
    }
    return ready;
  }

 private:
  std::atomic<unsigned> pending_stops_{0};
  std::mutex mutex_;
  std::condition_variable changed_;
};
}  // namespace flutter_vless::native
