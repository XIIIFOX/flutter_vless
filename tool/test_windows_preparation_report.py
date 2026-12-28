#!/usr/bin/env python3
"""Portable tests of actual Windows startup/result consumers; all service/UI boundaries are inert."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = ROOT / "packages/flutter_vless_windows/windows"


def extract(sources):
    def function(name, signature):
        text = sources[name]
        anchor = "\n" + signature
        if text.count(anchor) != 1:
            raise ValueError("Windows startup consumer boundary changed")
        body = text[text.index(anchor) + 1:]
        # These consumers are top-level functions with an unindented closing
        # brace. The runtime checks use a function-try-block on that line.
        end = re.search(r"(?m)^}(?: catch .*\})?$", body)
        if end is None:
            raise ValueError("Windows startup consumer boundary changed")
        return body[:end.end()] + "\n"

    manager = function("v2ray_manager.cpp", "bool V2rayManager::Start(")
    codec = "".join(function("flutter_vless_plugin.cpp", signature) for signature in (
        "flutter::EncodableValue StartupSuccessValue(",
        "flutter::EncodableValue StartupErrorValue(",
        "void CompleteStartup(",
    ))
    plugin = sources["flutter_vless_plugin.cpp"]
    begin = "        const auto cancelled = [this, generation_at_start = stop_generation_.load()] {"
    if plugin.count(begin) != 1:
        raise ValueError("Windows startup submission boundary changed")
    first = plugin.index(begin)
    last = plugin.index("\n        });", first) + len("\n        });")
    submission = plugin[first:last]
    if submission.count("CompleteStartup(*shared_result, ready, protecting, outcome);") != 1 or \
            plugin.count("    ++stop_generation_;") != 1:
        raise ValueError("Windows startup callback no longer owns its outcome")
    runtime = "".join(function("native_runtime.cpp", signature) for signature in (
        "static unsigned ManagedServiceBits(",
        "static bool ManagedServicesAllowed(",
        "bool CheckPreparedConfig(",
    ))
    vpn = function("vpn_service.cpp", "bool VpnService::Start(")
    before_bootstrap, separator, after_bootstrap = vpn.partition("  auto underlay = startup_waiter_.FindUnderlay(")
    authored = "  auto authored = xray_config::Parse(config);"
    authored_end = '  timing.Mark("authored_config");\n'
    if not separator or before_bootstrap.count(authored) != 1 or vpn.count("std::make_unique<native::ProtectedRuntime>()") != 1 \
            or before_bootstrap.count(authored_end) != 1 \
            or after_bootstrap.count("PrepareWorkerCandidate(*prepared, *managed_port, *runtime,") != 1:
        raise ValueError("Windows VPN authored/effective runtime ownership changed")
    protection = "!protection_.Inspect()"
    if before_bootstrap.count(protection) != 1 or before_bootstrap.index(protection) < before_bootstrap.index(authored_end):
        raise ValueError("Windows VPN traffic protection ownership acquired before authored validation")
    authored_body = before_bootstrap[before_bootstrap.index(authored):before_bootstrap.index(authored_end) + len(authored_end)]
    timers = "".join(function("flutter_vless_plugin.cpp", signature) for signature in (
        "void FlutterVlessPlugin::StartStatusTimer(",
        "void FlutterVlessPlugin::StopStatusTimer(",
    ))
    return manager, codec, submission, runtime, authored_body, timers


HEADER = r'''
#include "preparation_report.h"
#include "asset_location.h"
#include "xray_config.h"
#include "managed_service_capabilities.h"
#include "native_options.h"
#include "native_routing_spec.h"
#include "traffic_counters.h"
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <iostream>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
using Json = nlohmann::ordered_json;
using Report = flutter_vless::preparation::Report;
using Outcome = flutter_vless::preparation::StartupOutcome;
using Stage = flutter_vless::preparation::Stage;
using Root = flutter_vless::asset_location::Root;
using Intent = flutter_vless::native_routing::NativeRoutingIntent;
namespace fs = std::filesystem;
#ifndef _WIN32
using DWORD = unsigned long;
using HANDLE = void*;
constexpr DWORD WAIT_OBJECT_0 = 0;
#endif
struct NativeState { bool write = true, launch = true, wait = true, remove = true, capability_command = false; DWORD exit = 0;
  int capability_calls = 0, runtime_creations = 0, launches = 0;
  std::string written, capabilities; fs::path launched; } native_state;
namespace flutter_vless::native {
bool Command(const fs::path&, const std::vector<std::wstring>& args, std::string& output, unsigned timeout, const Root&) {
  if (args != std::vector<std::wstring>{L"native-services", L"capabilities"} || timeout != 3000)
    throw std::runtime_error("Unexpected managed capability command");
  ++native_state.capability_calls; output = native_state.capabilities; return native_state.capability_command;
}
DWORD WaitForSingleObject(HANDLE, unsigned) { return native_state.wait ? WAIT_OBJECT_0 : 258; }
bool GetExitCodeProcess(HANDLE, DWORD* code) { *code = native_state.exit; return true; }
enum class ConfigCheckStorage { currentUser, administrators };
struct ProcessHandle { intptr_t hProcess = 1; };
bool WritePrivateConfig(const std::string& config, fs::path& path) {
  if (!native_state.write) return false;
  native_state.written = config; path = "private-checked-file"; return true;
}
void RemovePrivateConfig(fs::path& path) { if (native_state.remove) path.clear(); }
struct RuntimeSnapshotTiming {};
struct ProtectedRuntime {
  bool Create(const fs::path&, bool, RuntimeSnapshotTiming*) const {
    ++native_state.runtime_creations; return true;
  }
  bool WriteConfig(const std::string& config, fs::path& path) const { return WritePrivateConfig(config, path); }
  fs::path Executable() const { return "private-owned-image"; }
};
std::unique_ptr<ProcessHandle> Launch(const fs::path&, const std::vector<std::wstring>& arguments, bool, const Root&) {
  native_state.launched = arguments.back(); ++native_state.launches;
  return native_state.launch ? std::make_unique<ProcessHandle>() : nullptr;
}
}

namespace flutter_vless {
struct DiagnosticsLog {
  static DiagnosticsLog& Instance() { static DiagnosticsLog log; return log; }
  void Append(const std::string&, const std::string&) {} void Reset() {}
};
}
struct FakeService {
  bool accept = true, legacy = false, proxy = false, protecting = false;
  Stage failure = Stage::core_check;
  bool Start(const std::string&, const flutter_vless::NativeOptions&, Root, std::optional<Intent>,
      std::function<void()> admitted, Outcome* outcome, Report changes) {
    if (!accept) { if (outcome) outcome->Fail(failure); return false; }
    if (admitted) admitted();
    if (!legacy && outcome) {
      if (proxy) changes.CheckedHost(); else changes.CheckedFinal();
      outcome->Succeed(changes);
    }
    return true;
  }
  bool Start(const std::string& config, Root assets, Outcome* outcome, Report changes, std::function<void()> admitted, bool) {
    return Start(config, {}, assets, std::nullopt, std::move(admitted), outcome, changes);
  }
};
class V2rayManager { public:
  static V2rayManager& GetInstance() { static V2rayManager manager; return manager; }
  std::atomic<bool> is_running_{false}, proxy_only_{false}; std::string current_config_;
  bool valid = true;
  std::unique_ptr<FakeService> proxy_service_ = std::make_unique<FakeService>();
  std::unique_ptr<FakeService> vpn_service_ = std::make_unique<FakeService>();
  bool Start(const std::string&, bool, const flutter_vless::NativeOptions& = {}, Root = {},
      std::optional<Intent> = {}, Outcome* = nullptr, Report = {}, bool = true);
  bool ValidateConfig(const std::string&, const Root&, Stage* failure) { if (failure) *failure = Stage::core_check; return valid; }
  bool IsRunning() const { return is_running_.load(); }
  bool IsProtecting() const { return vpn_service_->protecting; }
};
namespace flutter {
struct EncodableValue;
using EncodableList = std::vector<EncodableValue>;
using EncodableMap = std::map<EncodableValue, EncodableValue>;
struct EncodableValue {
  Json value;
  EncodableValue() = default;
  EncodableValue(std::nullptr_t) : value(nullptr) {}
  EncodableValue(int input) : value(input) {}
  EncodableValue(const char* input) : value(input) {}
  EncodableValue(const std::string& input) : value(input) {}
  EncodableValue(const EncodableList& input) : value(Json::array()) { for (const auto& item : input) value.push_back(item.value); }
  EncodableValue(const EncodableMap& input) : value(Json::object()) {
    for (const auto& item : input) value[item.first.value.get<std::string>()] = item.second.value;
  }
  bool operator<(const EncodableValue& other) const { return value.dump() < other.value.dump(); }
};
template<class T> struct MethodResult {
  Json success, details; std::string error;
  void Success(const T& value) { success = value.value; }
  void Error(const std::string& code, const std::string&, const T& value = {}) { error = code; details = value.value; }
};
}
class FlutterVlessPlugin { public:
  struct Queue { void Submit(const std::function<void()>& action) { action(); } } operations_;
  struct QuickProfile { std::string config; Root assets; std::optional<Intent> routing; };
  std::optional<QuickProfile> quick_profile_;
  std::atomic<std::uint64_t> quick_profile_generation_{0};
  std::atomic<std::uint64_t> stop_generation_{0};
  std::atomic<unsigned> options_generation_{0}; std::mutex lifecycle_mutex_; std::atomic<bool> is_running_{false};
  std::chrono::steady_clock::time_point start_time_;
  std::mutex status_mutex_, tick_mutex_;
  std::condition_variable status_changed_, tick_changed_;
  bool should_stop_ = false;
  unsigned ticks = 0;
  std::thread status_thread_;
  int64_t total_upload_ = 0, total_download_ = 0, upload_speed_ = 0, download_speed_ = 0;
  flutter_vless::traffic::Baseline upload_baseline_, download_baseline_;
  std::optional<std::chrono::steady_clock::time_point> last_traffic_sample_time_;
  ~FlutterVlessPlugin() { StopStatusTimer(); }
  void StartStatusTimer();
  void StopStatusTimer();
  void UpdateStatus() {
    { std::lock_guard<std::mutex> lock(tick_mutex_); ++ticks; }
    tick_changed_.notify_all();
  }
  bool WaitForTick(unsigned count) {
    std::unique_lock<std::mutex> lock(tick_mutex_);
    return tick_changed_.wait_for(lock, std::chrono::seconds(3), [&] { return ticks >= count; });
  }
  std::vector<std::function<void()>> callbacks;
  void LogMessage(const char*) {} void RefreshTray() {}
  void RunOnUIThread(const std::function<void()>& action) { callbacks.push_back(action); }
  void Submit(const std::string& config, bool proxy_only, Report preparation_changes,
      std::shared_ptr<flutter::MethodResult<flutter::EncodableValue>> shared_result);
};
'''

TESTS = r'''
void Require(bool value, const char* why) { if (!value) throw std::runtime_error(why); }
int main() try {
  auto& manager = V2rayManager::GetInstance(); FlutterVlessPlugin plugin;
  using Result = flutter::MethodResult<flutter::EncodableValue>;
  Report certificate; certificate.Add(flutter_vless::preparation::Change::certificate_refs_bound);
  Report address; address.Add(flutter_vless::preparation::Change::address_environment_bound);
  auto first = std::make_shared<Result>(), second = std::make_shared<Result>();
  plugin.Submit("secret-first-host.invalid", false, certificate, first);
  Require(plugin.WaitForTick(1), "first Start did not publish status");
  plugin.Submit("secret-second-token", false, address, second);
  Require(plugin.WaitForTick(2), "replacement lost its status thread");
  Require(plugin.callbacks.size() == 2, "actual submission lost one UI callback");
  plugin.callbacks[1](); plugin.callbacks[0](); plugin.callbacks.clear();
  Require(first->success["preparationReport"]["changes"] == Json::array({"certificate_refs_bound"})
      && second->success["preparationReport"]["changes"] == Json::array({"address_environment_bound"}),
      "delayed callbacks swapped per-call reports");
  Require(first->success["preparationReport"]["scope"] == "runtimeFinal"
      && first->success["preparationReport"]["coreCheck"] == "passed", "final candidate scope lost");
  const auto accepted = manager.current_config_;
  manager.vpn_service_->accept = false;
  auto rejected = std::make_shared<Result>(); plugin.Submit("rejected-private-canary", false, {}, rejected);
  plugin.callbacks.back()(); plugin.callbacks.clear();
  Require(manager.current_config_ == accepted && manager.is_running_, "preflight rejection published over old owner");
  {
    FlutterVlessPlugin recovering;
    manager.vpn_service_->protecting = true;
    recovering.Submit("first-worker-failure", false, {}, std::make_shared<Result>());
    Require(recovering.WaitForTick(1), "first protected failure cannot publish recovery");
    manager.vpn_service_->protecting = false;
  }
  auto late = std::make_shared<Result>();
  manager.vpn_service_->accept = true;
  plugin.Submit("stopped-before-reply", false, {}, late);
  manager.vpn_service_->accept = false;
  ++plugin.stop_generation_;
  plugin.callbacks.back()(); plugin.callbacks.clear();
  Require(late->error == "VPN_START_CANCELLED" && late->success.is_null(),
          "late Start reply overrode Stop");
  std::cout << "WINDOWS_STARTUP_STATUS_PASS=4\n";
  Require(rejected->error == "VPN_START_FAILED" && rejected->details == Json({{"stage","core-check"},{"version",1}})
      && rejected->success.is_null(), "preflight rejection leaked old successful report");
  manager.vpn_service_->failure = Stage::persist;
  auto persist = std::make_shared<Result>(); plugin.Submit("secret-path", false, {}, persist);
  plugin.callbacks.back()(); plugin.callbacks.clear();
  Require(persist->details["stage"] == "persist", "known private write failure lost stage");
  manager.vpn_service_->accept = true; manager.vpn_service_->legacy = true;
  auto legacy = std::make_shared<Result>(); plugin.Submit("legacy", false, {}, legacy);
  plugin.callbacks.back()(); plugin.callbacks.clear();
  Require(legacy->success["preparationReport"]["scope"] == "host"
      && legacy->success["preparationReport"]["coreCheck"] == "unavailable", "legacy fabricated Core acceptance");
  manager.is_running_ = false; manager.vpn_service_->legacy = false; manager.proxy_service_->proxy = true;
  auto proxy = std::make_shared<Result>(); plugin.Submit("proxy", true, {}, proxy);
  plugin.callbacks.back()(); plugin.callbacks.clear();
  Require(proxy->success["preparationReport"]["scope"] == "host"
      && proxy->success["preparationReport"]["coreCheck"] == "passed", "proxy claimed final-file identity");
  manager.valid = false;
  Outcome refused; Require(!manager.Start("raw-private-invalid", true, {}, {}, {}, &refused)
      && !refused.report && refused.Details()["stage"] == "core-check", "raw proxy check refusal fabricated report");
  manager.is_running_ = false;
  Require(manager.Start("raw-vpn-delegated", false), "manager performed a redundant VPN authored check");
  manager.vpn_service_->accept = false; manager.vpn_service_->failure = Stage::core_check;
  for (const auto* secret : {"secret", "canary", "invalid", "token", "path"})
    Require((first->success.dump() + second->success.dump() + rejected->details.dump() + persist->details.dump()).find(secret) == std::string::npos,
        "channel report disclosed caller content");
  Require(!manager.Start("legacy-bool", false), "source-compatible bool call ignored refusal");
  using namespace flutter_vless::native;
  ProtectedRuntime runtime; Stage failure = Stage::start; fs::path checked;
  Require(!CheckPreparedConfig("invalid-private-canary", runtime, checked, {}, &failure)
      && failure == Stage::prepare, "invalid final shape did not retain prepare stage");
  native_state.write = false;
  Require(!CheckPreparedConfig("{}", runtime, checked, {}, &failure)
      && failure == Stage::persist, "actual private write refusal lost persist stage");
  native_state.write = true; native_state.wait = false;
  Require(!CheckPreparedConfig("{}", runtime, checked, {}, &failure)
      && failure == Stage::core_check, "actual bounded checker failure lost core-check stage");
  native_state.wait = true; checked.clear();
  const std::string exact = "{ \"outbounds\": [] }\n";
  Require(CheckPreparedConfig(exact, runtime, checked, {}, &failure)
      && native_state.written == exact && native_state.launched == checked, "actual final check changed bytes or file");
  checked.clear();
  const std::string cloud = R"({"outbounds":[{"protocol":"vless","streamSettings":{"network":"xdrive","xdriveSettings":{"service":"s3","remoteFolder":"fixture","secrets":["fixture-access","fixture-secret"],"s3":{"endpoint":"https://storage.fixture.invalid","bucket":"fixture-bucket"}}}}]})";
  Require(!CheckPreparedConfig(cloud, runtime, checked, {}, &failure)
      && failure == Stage::prepare && checked.empty() && native_state.written == exact
      && native_state.capability_calls == 1, "unsupported managed runtime persisted private input");
  native_state.capability_command = true;
  native_state.capabilities = R"({"stage":"capabilities","code":0,"managed_service_lifetimes":3})";
  Require(!CheckPreparedConfig(cloud, runtime, checked, {}, &failure)
      && failure == Stage::prepare && checked.empty() && native_state.written == exact
      && native_state.capability_calls == 2, "older storage-only runtime persisted worker-owned cloud input");
  native_state.capabilities = R"({"stage":"capabilities","code":0,"managed_service_lifetimes":7})";
  Require(CheckPreparedConfig(cloud, runtime, checked, {}, &failure)
      && native_state.written == cloud, "actual managed preflight gate refused the matching runtime");
  const std::string authored = R"({"outbounds":[{"protocol":"freedom"}]})";
  native_state = {};
  Require(CheckVpnAuthoredThenEffective(authored, exact, &refused)
      && native_state.runtime_creations == 1 && native_state.launches == 2,
      "authored and effective checks did not share one protected runtime");
  native_state = {}; native_state.exit = 1;
  Require(!CheckVpnAuthoredThenEffective(authored, exact, &refused) && native_state.launches == 1
      && refused.Details()["stage"] == "core-check", "authored Core failure reached effective preflight");
  native_state = {}; native_state.remove = false;
  Require(!CheckVpnAuthoredThenEffective(authored, exact, &refused) && native_state.launches == 1
      && refused.Details()["stage"] == "persist", "retained authored file reached effective preflight");
  std::cout << "WINDOWS_PREPARATION_REPORT_CONSUMER_PASS=16\n";
} catch (const std::exception& error) { std::cerr << error.what() << '\n'; return 1; }
'''


def generated(sources):
    manager, codec, submission, runtime, authored, timers = extract(sources)
    return HEADER + "\nnamespace flutter_vless::native {\n" + runtime + "\n}\n" + manager + codec + timers + r'''
void FlutterVlessPlugin::Submit(const std::string& config, bool proxy_only, Report preparation_changes,
    std::shared_ptr<flutter::MethodResult<flutter::EncodableValue>> shared_result) {
  Root assets; std::optional<Intent> routing; flutter_vless::NativeOptions options;
  const bool use_system_proxy = proxy_only;
  const auto generation = options_generation_.load();
''' + submission + "\n}\n" + r'''
bool CheckVpnAuthoredThenEffective(const std::string& config, const std::string& effective, Outcome* outcome) {
  using namespace flutter_vless;
  struct StartupTiming {
    using Clock = std::chrono::steady_clock;
    void Mark(const char*) const {}
    void Record(const char*, Clock::time_point, Clock::time_point) const {}
    void RecordSnapshot(const native::RuntimeSnapshotTiming&) const {}
  } timing;
  const auto prepare_started = StartupTiming::Clock::now();
  const auto xray = std::optional<fs::path>{"bundled-xray"};
  const Root assets;
  const auto Event = [](const char*) {};
''' + authored + r'''
  fs::path effective_path;
  return native::CheckPreparedConfig(effective, *runtime, effective_path, assets, nullptr);
}
''' + TESTS


SOURCE_NAMES = ("v2ray_manager.cpp", "flutter_vless_plugin.cpp", "native_runtime.cpp", "vpn_service.cpp")


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        self.sources = {name: (WINDOWS / name).read_text() for name in SOURCE_NAMES}

    def test_actual_sources_generate(self):
        self.assertIn("WINDOWS_PREPARATION_REPORT_CONSUMER_PASS=16", generated(self.sources))

    def test_unrelated_adjacent_functions_are_excluded(self):
        result = generated(self.sources)
        self.assertIn("static unsigned ManagedServiceBits(", result)
        self.assertIn("bool CheckPreparedConfig(", result)
        for unrelated in ("InspectBundledCore(", "ValidateBundledProfile(",
                          "CoreCapabilitiesValue(", "ProfileCheckValue("):
            self.assertNotIn(unrelated, result)

    def test_missing_outcome_callback_refused(self):
        self.sources["flutter_vless_plugin.cpp"] = self.sources["flutter_vless_plugin.cpp"].replace(
            "CompleteStartup(*shared_result, ready, protecting, outcome);", "CompleteStartup(*shared_result, ready, protecting, {});")
        with self.assertRaises(ValueError):
            generated(self.sources)

    def test_changed_manager_boundary_refused(self):
        self.sources["v2ray_manager.cpp"] = self.sources["v2ray_manager.cpp"].replace("bool V2rayManager::Start(", "bool Other::Start(")
        with self.assertRaises(ValueError):
            generated(self.sources)

    def test_effective_check_requires_the_authored_runtime(self):
        self.sources["vpn_service.cpp"] = self.sources["vpn_service.cpp"].replace(
            "PrepareWorkerCandidate(*prepared, *managed_port, *runtime,",
            "PrepareWorkerCandidate(*prepared, *managed_port, *other_runtime,",
        )
        with self.assertRaises(ValueError):
            generated(self.sources)

    def test_invalid_authored_profile_cannot_acquire_traffic_protection(self):
        source = self.sources["vpn_service.cpp"]
        self.sources["vpn_service.cpp"] = source.replace("!protection_.Inspect()", "false", 1).replace(
            "if (!xray_config::Normalize(authored))", "if (!protection_.Inspect() || !xray_config::Normalize(authored))", 1,
        )
        with self.assertRaisesRegex(ValueError, "traffic protection ownership"):
            generated(self.sources)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--generate", type=Path)
    args = parser.parse_args()
    if args.generate:
        sources = {name: (WINDOWS / name).read_text() for name in SOURCE_NAMES}
        args.generate.parent.mkdir(parents=True, exist_ok=True)
        args.generate.write_text(generated(sources))
        hashes = {str((WINDOWS / name).relative_to(ROOT)): hashlib.sha256((WINDOWS / name).read_bytes()).hexdigest()
                  for name in (*sources, "preparation_report.h", "vpn_worker_candidate.h", "xray_config.h",
                               "managed_service_capabilities.h", "geodata_assets.h")}
        args.generate.with_suffix(".sources.json").write_text(json.dumps(hashes, indent=2) + "\n")
    else:
        unittest.main(argv=[__file__])
