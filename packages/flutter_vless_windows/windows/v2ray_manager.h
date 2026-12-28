#ifndef V2RAY_MANAGER_H_
#define V2RAY_MANAGER_H_

#include <string>
#include <memory>
#include <thread>
#include <atomic>
#include <mutex>
#include <optional>
#include <filesystem>
#include <chrono>
#include <future>
#include <map>
#include <cstdint>

#include "proxy_service.h"
#include "vpn_service.h"

namespace fs = std::filesystem;

class V2rayManager {
 public:
  static V2rayManager& GetInstance();

  bool Start(const std::string& config, bool proxy_only, const flutter_vless::NativeOptions& options = {},
      flutter_vless::asset_location::Root assets = std::nullopt,
      std::optional<flutter_vless::native_routing::NativeRoutingIntent> routing = std::nullopt,
      flutter_vless::preparation::StartupOutcome* outcome = nullptr,
      flutter_vless::preparation::Report changes = {}, bool use_system_proxy = true);
  void Stop();
  auto RequestStop() {
    // A Start can still be validating its candidate before its mode is known.
    return std::make_pair(proxy_service_->RequestStop(), vpn_service_->RequestStop());
  }
  void Shutdown();
  bool IsRunning() const;
  bool IsProtecting() const;
  bool IsProxyOnly() const { return proxy_only_.load(); }
  uint16_t LocalProxyPort() const {
    return is_running_.load() && IsProxyOnly() && proxy_service_ ? proxy_service_->LocalPort() : 0;
  }

  // Stats
  void GetTrafficStats(int64_t& upload, int64_t& download);
  flutter_vless::traffic::Sample GetTrafficSample();
  
  // Delay measurement
  std::future<int> GetServerDelayAsync(const std::string& config, const std::string& url);
  int GetServerDelay(const std::string& config, const std::string& url);
  int GetConnectedServerDelay(const std::string& url);
  
  // Version
  std::string GetCoreVersion();

  // Bounded stdout/stderr from the current or most recent native session.
  std::string GetProviderDebugSnapshot();
  std::string GetBalancerSelections();
  void DisableBalancerSelections();

 private:
  V2rayManager();
  ~V2rayManager();

  V2rayManager(const V2rayManager&) = delete;
  V2rayManager& operator=(const V2rayManager&) = delete;

  // Helper methods
  void RunV2ray();
  bool ValidateConfig(const std::string& config, const flutter_vless::asset_location::Root& assets,
      flutter_vless::preparation::Stage* failure = nullptr);
  std::string ModifyConfigForWindows(const std::string& config, bool proxy_only);
  
  // Thread synchronization and state
  std::atomic<bool> is_running_{false};
  std::thread v2ray_thread_;
  std::string current_config_;
  std::atomic<bool> proxy_only_{false};
  
  // Service delegates
  std::unique_ptr<ProxyService> proxy_service_;
  std::unique_ptr<VpnService> vpn_service_;
};

#endif  // V2RAY_MANAGER_H_
