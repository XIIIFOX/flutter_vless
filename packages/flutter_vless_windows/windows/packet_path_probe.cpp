#include "packet_path_probe.h"
#include <ws2tcpip.h>
#include <chrono>
#include <cstring>

namespace flutter_vless {
namespace {
using ProbeClock = std::chrono::steady_clock;
class ExchangeBudget {
 public:
  ExchangeBudget(const std::atomic<bool>& running, std::chrono::milliseconds duration,
      std::function<bool()> is_cancelled = {})
      : running_(running), deadline_(ProbeClock::now() + duration), is_cancelled_(std::move(is_cancelled)) {}
  bool CanContinue() const {
    return running_.load() && (!is_cancelled_ || !is_cancelled_()) && ProbeClock::now() < deadline_;
  }
  // Reserve the last second of the original 2250 ms for a fresh probe.
  bool RetryDue() const { return ProbeClock::now() + std::chrono::milliseconds(1000) >= deadline_; }
  long PollMilliseconds() const {
    const auto remaining = std::chrono::duration_cast<std::chrono::milliseconds>(deadline_ - ProbeClock::now()).count();
    return remaining >= 50 ? 50 : static_cast<long>(remaining > 0 ? remaining : 1);
  }
 private:
  const std::atomic<bool>& running_;
  ProbeClock::time_point deadline_;
  std::function<bool()> is_cancelled_;
};
enum class OpenResult { connected, silent, failed };

OpenResult Open(SOCKET client, const sockaddr* target, int size,
                const ExchangeBudget& budget, bool retry_silence) {
  u_long nonblocking = 1;
  if (ioctlsocket(client, FIONBIO, &nonblocking) != 0) return OpenResult::failed;
  if (connect(client, target, size) == 0) return OpenResult::connected;
  const int code = WSAGetLastError();
  if (code != WSAEWOULDBLOCK && code != WSAEINPROGRESS && code != WSAEINTR)
    return OpenResult::failed;
  // A lost SYN response can leave the socket pending after the ring
  // has drained. Reserve time for one new open in the original budget.
  while (budget.CanContinue()) {
    fd_set ready, errors;
    FD_ZERO(&ready); FD_SET(client, &ready);
    FD_ZERO(&errors); FD_SET(client, &errors);
    timeval wait{0, budget.PollMilliseconds() * 1000};
    const int count = select(0, nullptr, &ready, &errors, &wait);
    if (count > 0) {
      // Winsock reports asynchronous connect failures in exceptfds.
      int error = 0, length = sizeof(error);
      if (getsockopt(client, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&error), &length) != 0 ||
          error != 0 || FD_ISSET(client, &errors) || !FD_ISSET(client, &ready))
        return OpenResult::failed;
      return budget.CanContinue() ? OpenResult::connected : OpenResult::failed;
    }
    if (count < 0 && WSAGetLastError() != WSAEINTR) return OpenResult::failed;
    if (!count && retry_silence && budget.RetryDue()) return OpenResult::silent;
  }
  return OpenResult::failed;
}

bool WaitReady(SOCKET socket_, bool writing, const ExchangeBudget& budget, bool* silent = nullptr) {
  while (budget.CanContinue()) {
    fd_set ready; FD_ZERO(&ready); FD_SET(socket_, &ready);
    timeval wait{0, budget.PollMilliseconds() * 1000};
    const int count = select(0, writing ? nullptr : &ready, writing ? &ready : nullptr, nullptr, &wait);
    if (count > 0) return budget.CanContinue();
    if (count < 0 && WSAGetLastError() != WSAEINTR) return false;
    if (!count && silent && budget.RetryDue()) {
      *silent = true;
      return false;
    }
  }
  return false;
}
bool Send(SOCKET socket_, const std::string& bytes, const ExchangeBudget& budget) {
  size_t sent = 0;
  while (sent < bytes.size() && budget.CanContinue()) {
    if (!WaitReady(socket_, true, budget)) return false;
    int count = send(socket_, bytes.data() + sent, static_cast<int>(bytes.size() - sent), 0);
    if (count == SOCKET_ERROR && (WSAGetLastError() == WSAEWOULDBLOCK || WSAGetLastError() == WSAEINTR)) continue;
    if (count <= 0) return false;
    sent += count;
  }
  return sent == bytes.size() && budget.CanContinue();
}
bool Receive(SOCKET socket_, const std::string& expected, const ExchangeBudget& budget,
             bool* silent = nullptr) {
  std::string bytes(expected.size(), 0); size_t received = 0;
  while (received < bytes.size() && budget.CanContinue()) {
    if (!WaitReady(socket_, false, budget, received == 0 ? silent : nullptr)) return false;
    int count = recv(socket_, bytes.data() + received, static_cast<int>(bytes.size() - received), 0);
    if (count == SOCKET_ERROR && (WSAGetLastError() == WSAEWOULDBLOCK || WSAGetLastError() == WSAEINTR)) continue;
    if (count <= 0) return false;
    received += count;
  }
  return received == bytes.size() && budget.CanContinue() && bytes == expected;
}
}
PacketPathProbe::~PacketPathProbe() {
  running_.store(false);
  if (worker_.joinable()) worker_.join();
  if (listener_ != INVALID_SOCKET) closesocket(listener_);
  if (winsock_) WSACleanup();
}
bool PacketPathProbe::Start() {
  if (winsock_ || listener_ != INVALID_SOCKET || worker_.joinable()) return false;
  WSADATA data{};
  if (WSAStartup(MAKEWORD(2, 2), &data)) return false;
  winsock_ = true;
  auto refuse = [&] {
    running_.store(false); port_ = 0;
    if (listener_ != INVALID_SOCKET) { closesocket(listener_); listener_ = INVALID_SOCKET; }
    if (winsock_) { WSACleanup(); winsock_ = false; }
    return false;
  };
  challenge_ = native::RandomHex(32);
  if (challenge_.empty()) return refuse();
  for (unsigned attempt = 0; attempt < 32; ++attempt) {
    listener_ = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (listener_ == INVALID_SOCKET) return refuse();
    BOOL exclusive = TRUE;
    sockaddr_in local{}; local.sin_family = AF_INET;
    if (setsockopt(listener_, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, reinterpret_cast<char*>(&exclusive), sizeof(exclusive))
        || InetPtonA(AF_INET, "127.0.0.1", &local.sin_addr) != 1
        || bind(listener_, reinterpret_cast<sockaddr*>(&local), sizeof(local))) return refuse();
    int size = sizeof(local);
    if (getsockname(listener_, reinterpret_cast<sockaddr*>(&local), &size)) return refuse();
    const auto port = ntohs(local.sin_port);
    if (!port) return refuse();
    if (excluded_ports_.count(port)) {
      closesocket(listener_); listener_ = INVALID_SOCKET;
      continue;
    }
    if (listen(listener_, 4)) return refuse();
    // select can race an aborted connection; accept must never block Stop.
    u_long nonblocking = 1;
    if (ioctlsocket(listener_, FIONBIO, &nonblocking)) return refuse();
    port_ = port; running_.store(true);
    try { worker_ = std::thread(&PacketPathProbe::Serve, this); }
    catch (...) { return refuse(); }
    return true;
  }
  return refuse();
}
void PacketPathProbe::Serve() {
  while (running_.load()) {
    fd_set readable; FD_ZERO(&readable); FD_SET(listener_, &readable);
    timeval wait{0, 100000};
    if (select(0, &readable, nullptr, nullptr, &wait) <= 0) continue;
    SOCKET client = accept(listener_, nullptr, nullptr);
    if (client == INVALID_SOCKET) continue;
    u_long nonblocking = 1;
    if (ioctlsocket(client, FIONBIO, &nonblocking) == 0) {
      // One exchange budget, not a fresh timeout per partial challenge byte.
      const ExchangeBudget budget(running_, std::chrono::milliseconds(1500));
      if (Receive(client, challenge_, budget)) Send(client, challenge_ + "-ok", budget);
    }
    closesocket(client);
  }
}
bool PacketPathProbe::Configure(xray_config::Json& config, uint16_t managed_port,
    std::vector<int64_t>* generated_guards) const {
  if (!running_.load() || !config["inbounds"].is_array() || !config["outbounds"].is_array() || !config["routing"]["rules"].is_array()) return false;
  std::string managed_tag;
  for (const auto& inbound : config["inbounds"]) {
    if (inbound.value("protocol", "") != "socks" || inbound.value("listen", "") != "127.0.0.1" ||
        xray_config::Port(inbound) != managed_port) continue;
    if (!managed_tag.empty()) return false;
    managed_tag = inbound.value("tag", "");
    if (managed_tag.empty()) return false;
  }
  if (managed_tag.empty()) return false;
  const auto probe_tag = xray_config::UniqueTag(config, tag);
  config["outbounds"].push_back({{"tag", probe_tag}, {"protocol", "freedom"},
      {"settings", {{"redirect", "127.0.0.1:" + std::to_string(port_)}, {"domainStrategy", "ForceIPv4"}}}});
  config["routing"]["rules"].insert(config["routing"]["rules"].begin(), xray_config::Json{
      {"type", "field"}, {"inboundTag", xray_config::Json::array({managed_tag})},
      {"ip", xray_config::Json::array({std::string(address) + "/32", std::string(ipv6_address) + "/128"})},
      {"port", std::to_string(port_)}, {"network", "tcp"}, {"outboundTag", probe_tag}});
  if (generated_guards) *generated_guards = {0};
  return true;
}
bool PacketPathProbe::Check(const char* destination, const std::function<bool()>& is_cancelled,
    const char* expected_ipv6_source, const std::function<bool(Silence)>& can_retry) const {
  // Preserve the old nominal connect/send/receive allowance as one total.
  const ExchangeBudget budget(running_, std::chrono::milliseconds(2250), is_cancelled);
  if (!budget.CanContinue()) return false;
  const bool ipv6 = std::strchr(destination, ':') != nullptr;
  in6_addr expected{};
  if (ipv6 && (!expected_ipv6_source || InetPtonA(AF_INET6, expected_ipv6_source, &expected) != 1)) return false;
  const int family = ipv6 ? AF_INET6 : AF_INET;
  sockaddr_in target_v4{};
  sockaddr_in6 target_v6{};
  target_v4.sin_family = AF_INET;
  target_v4.sin_port = htons(port_);
  target_v6.sin6_family = AF_INET6;
  target_v6.sin6_port = htons(port_);
  const auto* target = ipv6 ? reinterpret_cast<const sockaddr*>(&target_v6)
                           : reinterpret_cast<const sockaddr*>(&target_v4);
  const int target_size = static_cast<int>(ipv6 ? sizeof(target_v6) : sizeof(target_v4));
  void* ip = ipv6 ? static_cast<void*>(&target_v6.sin6_addr) : static_cast<void*>(&target_v4.sin_addr);
  if (InetPtonA(family, destination, ip) != 1) return false;
  for (int attempt = 0; attempt < 2 && budget.CanContinue(); ++attempt) {
    const bool may_retry = attempt == 0 && !ipv6 && can_retry;
    const SOCKET client = socket(family, SOCK_STREAM, IPPROTO_TCP);
    if (client == INVALID_SOCKET) return false;
    const auto opened = Open(client, target, target_size, budget, may_retry);
    bool ok = opened == OpenResult::connected;
    if (ok && ipv6) {
      sockaddr_in6 local{};
      int size = sizeof(local);
      // Check the selected source before sending any challenge bytes.
      ok = getsockname(client, reinterpret_cast<sockaddr*>(&local), &size) == 0
          && size == static_cast<int>(sizeof(local)) && local.sin6_family == AF_INET6
          && std::memcmp(&local.sin6_addr, &expected, sizeof(expected)) == 0;
    }
    bool silent_reply = false;
    ok = ok && Send(client, challenge_, budget) &&
         Receive(client, challenge_ + "-ok", budget, may_retry ? &silent_reply : nullptr);
    closesocket(client);
    if (!may_retry || (opened != OpenResult::silent && !silent_reply)) return ok && budget.CanContinue();
    if (!budget.CanContinue() ||
        !can_retry(silent_reply ? Silence::awaiting_reply : Silence::opening)) return false;
  }
  return false;
}
}  // namespace flutter_vless
