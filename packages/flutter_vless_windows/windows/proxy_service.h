#ifndef PROXY_SERVICE_H_
#define PROXY_SERVICE_H_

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
#include <vector>
#include <cstdint>
#include <condition_variable>
#include <functional>
#include "asset_location.h"
#include "preparation_report.h"
#include "startup_waiter.h"
#include "traffic_counters.h"

namespace fs = std::filesystem;

// Forward declarations
struct ProcessHandle;
struct ApiClient;
class V2rayManager; // Forward declaration for friend relationship if needed

/**
 * @brief Service class responsible for handling Proxy mode operations.
 * 
 * @details
 * This class encapsulates all logic related to running Xray in Proxy mode,
 * including process management, system proxy configuration, and statistics retrieval.
 * It is designed to be used by V2rayManager.
 */
class ProxyService {
 public:
  ProxyService();
  ~ProxyService();

  // Non-copyable, movable
  ProxyService(const ProxyService&) = delete;
  ProxyService& operator=(const ProxyService&) = delete;
  ProxyService(ProxyService&&) = default;
  ProxyService& operator=(ProxyService&&) = default;

  /**
   * @brief Starts the proxy service.
   * @param config The Xray configuration JSON.
   * @return true if started successfully, false otherwise.
   */
  bool Start(const std::string& config, flutter_vless::asset_location::Root assets = std::nullopt,
      flutter_vless::preparation::StartupOutcome* outcome = nullptr, flutter_vless::preparation::Report changes = {}, std::function<void()> admitted = {},
      bool use_system_proxy = true);

  /**
   * @brief Stops the proxy service.
   */
  void Stop();
  auto RequestStop() {
    return std::make_shared<flutter_vless::native::StartupWaiter::StopRequest>(startup_waiter_);
  }

  /**
   * @brief Checks if the service is running.
   */
  bool IsRunning() const;
  uint16_t LocalPort() const {
    return IsRunning() && !startup_waiter_.StopPending() ? local_port_.load() : 0;
  }

  /**
   * @brief Gets current traffic statistics.
   */
  void GetTrafficStats(int64_t& upload, int64_t& download);
  flutter_vless::traffic::Sample GetTrafficSample();

  /**
   * @brief Measures delay to a target URL.
   */
  int GetServerDelay(const std::string& url);

  /**
   * @brief Measures delay using a temporary Xray process (stateless).
   */
  int MeasureDelayStateless(const std::string& config, const std::string& url);

  /**
   * @brief Gets the Xray core version.
   */
  std::string GetCoreVersion();

 private:
  friend struct ApiClient;

  void RunV2ray(std::shared_ptr<flutter_vless::preparation::StartupCompletion> startup, bool use_system_proxy);
  bool StartXrayProcess(const std::string& config_path);
  void StopXrayProcess();
  bool WriteConfigToFile(const std::string& config, fs::path& config_path);
  
  // API communication
  bool InitializeApiClient();
  void UpdateTrafficStats();
  
  // Port helpers
  bool IsPortFree(uint16_t port);
  uint16_t FindFreePort();
  bool ReplacePortsInConfigFile(const fs::path& config_path);
  std::optional<std::string> DetectApiAddressInConfig(const fs::path& config_path);
  
  // Helper methods
  std::optional<fs::path> FindXrayExecutable();
  std::optional<fs::path> FindXrayAssets(const fs::path& executable_path);
  bool ValidateConfig(const std::string& config);
  void CleanupTempFiles();
  
  // System Proxy methods
  bool SetSystemProxy(const std::string& proxy_address, uint16_t proxy_port);
  bool ClearSystemProxy();

  // Thread synchronization and state
  std::atomic<bool> is_running_{false};
  std::atomic<bool> ready_{false};
  std::atomic<uint16_t> local_port_{0};
  flutter_vless::native::StartupWaiter startup_waiter_;
  bool proxy_snapshot_ = false;
  unsigned long saved_proxy_flags_ = 0;
  std::wstring saved_proxy_server_, saved_proxy_bypass_, saved_proxy_pac_;
  std::thread v2ray_thread_;
  std::thread stats_thread_;
  std::string current_config_;
  flutter_vless::asset_location::Root asset_directory_;
  
  // Traffic statistics
  std::mutex stats_mutex_;
  flutter_vless::traffic::Sample traffic_sample_;
  
  // Process management
  std::unique_ptr<ProcessHandle> xray_process_;
  std::unique_ptr<ApiClient> api_client_;
  
  // Configuration and paths
  fs::path temp_config_path_;
  fs::path xray_executable_path_;
  // Empty when the source supplies API settings; never query a caller endpoint.
  std::string api_address_;
  std::chrono::steady_clock::time_point start_time_;
  
  // Proxy settings buffers
  std::vector<char> proxy_server_buf_;
  std::vector<char> proxy_bypass_buf_;
};

// Process handle wrapper (moved from v2ray_manager.h)
struct ProcessHandle {
  std::uintptr_t hJob = 0;
  std::uintptr_t hProcess = 0;
  std::uintptr_t hThread = 0;
  std::uintptr_t hStdOutRead = 0;
  std::uintptr_t hStdErrRead = 0;
  std::uintptr_t hStdInWrite = 0;

  ProcessHandle();
  ~ProcessHandle();
  void Close();
  bool IsRunning() const;
};

// ApiClient (moved from v2ray_manager.h)
struct ApiClient {
  std::string api_address_;
  int api_port_ = 0;
  
  bool GetStats(flutter_vless::traffic::Stats& stats);
  int MeasureDelay(const std::string& url);
  std::string GetVersion();
  
 private:
  bool RunXrayApiCommand(const std::string& args, std::string& output);
  ProxyService* service_ = nullptr; // Changed from manager_
  friend class ProxyService;
};

#endif  // PROXY_SERVICE_H_
