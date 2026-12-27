#include "native_task_queue.h"
#include "startup_waiter.h"
#include <future>
#include <iostream>
#include <memory>
#include <stdexcept>

namespace {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using flutter_vless::native::StartupWaiter;
using flutter_vless::preparation::Report;
using flutter_vless::preparation::Stage;
using flutter_vless::preparation::StartupCompletion;
using flutter_vless::preparation::StartupOutcome;

void Require(bool value, const char* reason) {
  if (!value) throw std::runtime_error(reason);
}

// Stop is deliberately queued behind Start, just as in the Flutter plugin.
void StopDuringStartup(bool waiting_for_route) {
  StartupWaiter waiter;
  std::promise<void> entered;
  std::promise<bool> accepted, subsequent;
  std::promise<void> stopped;
  auto completed = stopped.get_future();
  auto started = entered.get_future();
  NativeTaskQueue queue;
  queue.Submit([&] {
    if (waiting_for_route) {
      bool first = true;
      accepted.set_value(waiter.FindUnderlay(Clock::now() + 10s, [&]() -> std::optional<std::string> {
        if (first) { first = false; entered.set_value(); }
        return std::nullopt;
      }).has_value());
    } else {
      StartupCompletion startup;
      const std::atomic<bool> running{false};
      entered.set_value();
      accepted.set_value(waiter.Wait(startup, running, 10s, nullptr));
    }
  });
  Require(started.wait_for(3s) == std::future_status::ready, "Start did not run");
  auto stop = std::make_shared<StartupWaiter::StopRequest>(waiter);
  queue.Submit([&, stop = std::move(stop)] {
    stopped.set_value();
  });
  queue.Submit([&] {
    StartupCompletion startup;
    const std::atomic<bool> running{true};
    waiter.Finish(startup, true, Stage::start);
    subsequent.set_value(waiter.Wait(startup, running, 0ms, nullptr));
  });
  Require(completed.wait_for(3s) == std::future_status::ready, "Stop blocked behind a startup timeout");
  Require(!accepted.get_future().get(), "cancelled Start reported ready");
  Require(subsequent.get_future().get(), "queued Stop cancelled the next Start");
}
}  // namespace

int main() try {
  StartupWaiter waiter;
  StartupCompletion startup;
  StartupOutcome outcome;
  std::atomic<bool> running{true};
  Report report;
  report.CheckedFinal();
  waiter.Finish(startup, true, Stage::start, &report);
  Require(waiter.Wait(startup, running, 0ms, &outcome) && outcome.report &&
              outcome.report->Json()["scope"] == "runtimeFinal", "immediate result or report lost");
  running = false;
  Require(!waiter.Wait(startup, running, 0ms, &outcome) && !outcome.report,
          "lost worker still reported ready");
  running = true;
  StartupCompletion failed;
  waiter.Finish(failed, false, Stage::core_check);
  waiter.Finish(failed, true, Stage::start, &report);
  Require(!waiter.Wait(failed, running, 0ms, &outcome) && outcome.stage == Stage::core_check,
          "late completion overwrote the original failure");
  StartupCompletion incomplete;
  Require(!waiter.Wait(incomplete, running, 0ms, &outcome), "timeout fabricated readiness");
  {
    StartupWaiter::StopRequest first(waiter);
    { StartupWaiter::StopRequest second(waiter); }
    Require(!waiter.Wait(startup, running, 0ms, &outcome) && !outcome.report,
            "overlapping Stops readmitted a stale Start");
    bool queried = false;
    waiter.FindUnderlay(Clock::now() + 10s, [&] { queried = true; return std::optional<std::string>("eth"); });
    Require(!queried, "cancelled Start looked for a route");
  }
  unsigned calls = 0;
  auto lookup = [&]() -> std::optional<std::string> {
    if (++calls == 1) return std::nullopt;
    return "Ethernet";
  };
  Require(!waiter.FindUnderlay(Clock::now(), lookup) && calls == 1, "expired deadline polled again");
  Require(waiter.FindUnderlay(Clock::now(), lookup) == "Ethernet" && calls == 2,
          "ready route needed an extra retry");
  calls = 0;
  Require(waiter.FindUnderlay(Clock::now() + 3s, lookup) == "Ethernet" && calls == 2,
          "delayed first route required another Start");
  StopDuringStartup(true);
  StopDuringStartup(false);
  std::cout << "WINDOWS_STARTUP_WAITER_PASS=11\n";
} catch (const std::exception& error) {
  std::cerr << error.what() << '\n';
  return 1;
}
