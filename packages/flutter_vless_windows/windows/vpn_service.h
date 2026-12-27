#ifndef VPN_SERVICE_H_
#define VPN_SERVICE_H_

#include <string>
#include <memory>
#include <atomic>
#include <thread>
#include <mutex>
#include <filesystem>
#include <optional>
#include <vector>
#include <map>

#include <condition_variable>
#include "traffic_protection.h"
#include "native_options.h"
#include "protected_runtime.h"
#include "startup_waiter.h"
#include "packet_path_probe.h"
#include "vpn_worker_candidate.h"
#include "native_routing_spec.h"
#include "traffic_counters.h"
#include "proxy_service.h" // For ProcessHandle and helper functions

namespace fs = std::filesystem;

/**
 * @brief Manages the VPN connection lifecycle using Xray and Tun2Socks.
 * 
 * @details Architecture:
 * This service orchestrates a full VPN connection on Windows by combining two core components:
 * 1. **Xray Core**: Handles the VLESS protocol, encryption, and routing. It runs as a SOCKS5 proxy locally.
 * 2. **Tun2Socks**: Creates a virtual TUN interface (Layer 3) and redirects all traffic from it to the Xray SOCKS5 proxy.
 * 
 * @details Key Responsibilities:
 * - **Process Management**: Starts and stops Xray and Tun2Socks processes.
 * - **Configuration Injection**: Modifies the Xray config to inject API, DNS, and Routing rules required for VPN mode.
 * - **Network Configuration**: Configures the Windows TUN interface (IP, DNS, Routes) using Windows APIs and a trusted system utility.
 * - **Traffic Statistics**: Periodically queries the Xray API to retrieve upload/download traffic stats.
 * - **Routing Management**: Sets up split tunneling (bypassing the VPN server IP) to prevent routing loops.
 */
class VpnService {
 public:
  VpnService();
  ~VpnService();

  /**
   * @brief Starts the VPN service.
   * 
   * @param config The raw Xray configuration JSON string.
   * @return true if both Xray and Tun2Socks started successfully, false otherwise.
   * 
   * @details Workflow:
   * 1. Injects necessary VPN configuration (API, DNS, Routing) into the config.
   * 2. Starts Xray process with the modified config.
   * 3. Detects the SOCKS port Xray is listening on.
   * 4. Starts Tun2Socks pointing to that SOCKS port.
   * 5. Configures the OS network interface and routes.
   */
  bool Start(const std::string& config, const flutter_vless::NativeOptions& options = {},
      flutter_vless::asset_location::Root assets = std::nullopt,
      std::optional<flutter_vless::native_routing::NativeRoutingIntent> routing = std::nullopt,
      std::function<void()> admitted = {},
      flutter_vless::preparation::StartupOutcome* outcome = nullptr, flutter_vless::preparation::Report changes = {});

  /**
   * @brief Stops the VPN service and cleans up resources.
   * 
   * @details
   * - Terminates Xray and Tun2Socks processes.
   * - Cleans up temporary configuration files.
   * - Resets traffic statistics.
   * - Removes this session's capture routes before stopping Tun2Socks.
   */
  void Stop();
  auto RequestStop() {
    return std::make_shared<flutter_vless::native::StartupWaiter::StopRequest>(startup_waiter_);
  }
  void Shutdown();

  /**
   * @brief Checks if the VPN service is currently running.
   * @return true if the service is active.
   */
  bool IsRunning() const;

  /**
   * @brief Retrieves the current cumulative traffic statistics.
   * 
   * @param[out] upload Total bytes uploaded since connection start.
   * @param[out] download Total bytes downloaded since connection start.
   * 
   * @note Thread-safe.
   */
  void GetTrafficStats(int64_t& upload, int64_t& download);
  flutter_vless::traffic::Sample GetTrafficSample();
  std::string GetBalancerSelections();
  void DisableBalancerSelections();

 private:
  void RunVpn(std::shared_ptr<flutter_vless::preparation::StartupCompletion> startup);
  bool StartWorkers(flutter_vless::preparation::Report* report = nullptr, flutter_vless::preparation::Stage* failure = nullptr);
  using WorkerCandidate = flutter_vless::native::VpnWorkerCandidate<flutter_vless::PacketPathProbe>;
  std::unique_ptr<WorkerCandidate> PrepareWorkerCandidate(const std::string& base,
      uint16_t managed_port, flutter_vless::native::ProtectedRuntime& runtime,
      const flutter_vless::asset_location::Root& assets,
      const std::optional<flutter_vless::native_routing::NativeRoutingIntent>& routing,
      const flutter_vless::xray_config::VpnRoutingProvenance& provenance, const std::string& auth_user,
      const flutter_vless::Ipv6TcpScope* retained_scope = nullptr,
      flutter_vless::preparation::Report changes = {}, flutter_vless::preparation::Stage* failure = nullptr,
      std::chrono::steady_clock::time_point underlay_deadline = {});
  void StopWorkers();
  bool RetireIPv4Address();
  bool RetireIPv6Address();
  void StopSession(bool release_protection);
  void UpdateTrafficStats();
  void UpdateBalancerSelections();
  std::atomic<bool> requested_{false};
  std::atomic<bool> ready_{false};
  std::thread vpn_thread_;
  flutter_vless::native::StartupWaiter startup_waiter_;
  std::mutex state_mutex_;
  std::condition_variable state_changed_;
  std::unique_ptr<ProcessHandle> xray_process_;
  std::unique_ptr<ProcessHandle> tun2socks_process_;
  fs::path xray_executable_path_;
  fs::path tun2socks_executable_path_;
  fs::path tun_config_path_;
  std::string current_config_;
  flutter_vless::asset_location::Root asset_directory_;
  flutter_vless::NativeOptions options_;
  std::map<std::string, std::string> bootstrap_cache_;
  std::string username_, password_;
  // Used only by the VPN worker to detect an underlay change independently of
  // the local TUN probe, which remains healthy when a physical adapter changes.
  std::string underlay_name_;
  UINT64 underlay_luid_ = 0;
  ADDRESS_FAMILY underlay_family_ = AF_INET;
  std::optional<flutter_vless::Ipv6TcpScope> ipv6_tcp_scope_;
  uint16_t socks_port_ = 0;
  // Zero means no library-owned statistics API for this session.
  uint16_t api_port_ = 0;
  flutter_vless::TrafficProtection protection_;
  std::unique_ptr<flutter_vless::native::ProtectedRuntime> private_runtime_;
  std::unique_ptr<WorkerCandidate> pending_candidate_;
  std::unique_ptr<WorkerCandidate> worker_candidate_;
  std::optional<flutter_vless::native_routing::NativeRoutingIntent> routing_intent_;
  flutter_vless::xray_config::VpnRoutingProvenance routing_provenance_;
  std::vector<MIB_IPFORWARD_ROW2> capture_routes_;
  std::optional<MIB_UNICASTIPADDRESS_ROW> ipv4_address_;
  std::optional<MIB_UNICASTIPADDRESS_ROW> ipv6_address_;
  std::mutex stats_mutex_;
  flutter_vless::traffic::Sample traffic_sample_;
  enum class BalancerPipe { none, starting, active, unavailable };
  BalancerPipe balancer_pipe_ = BalancerPipe::none; // VPN worker only.
  std::atomic<bool> record_balancer_selections_{false};
  std::mutex balancer_mutex_;
  std::string balancer_selections_;
 public:
  bool IsProtecting() const { return protection_.Active(); }
};
#endif
