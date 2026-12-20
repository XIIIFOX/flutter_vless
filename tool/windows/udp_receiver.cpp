// Test client only. One nonblocking recv at a time on the original connected
// socket. No posted receives, extra datagram queue or worker socket tuning.
#include <winsock2.h>
#include <windows.h>
#include <cstdint>
#include <cstring>

namespace {
constexpr int size = 1280, rate = 4096, prefix = 20;
struct Progress {
  volatile LONG ready, cancel, verified;
  LONG corrupt, duplicates, reordered;
  std::int64_t last, gap, gap_end, longest_turn;
};
static_assert(sizeof(Progress) == 56);

std::int64_t tick() {
  LARGE_INTEGER n{};
  QueryPerformanceCounter(&n);
  return n.QuadPart;
}
}  // namespace

// The caller owns all buffers until this function returns. Only the first
// three LONGs are shared while running. Keep one slot for malformed lengths.
extern "C" __declspec(dllexport) int drain_udp(
    SOCKET fd, Progress* p, std::int64_t start, int seconds,
    const char* nonce, const char* tails, unsigned char* seen, LONG* bins) {
  LARGE_INTEGER hz{};
  if (!QueryPerformanceFrequency(&hz) || seconds < 1 || seconds > 3600 ||
      !p || !nonce || !tails || !seen || !bins || fd == INVALID_SOCKET) {
    return WSAEINVAL;
  }
  const auto end = start + (seconds + 2) * hz.QuadPart;
  const auto planned = static_cast<std::uint32_t>(seconds * rate);
  char packet[65535];
  std::uint32_t highest = 0;
  LONG good = 0;
  p->last = start;
  auto previous = start;
  InterlockedExchange(&p->ready, 1);
  while (!InterlockedCompareExchange(&p->cancel, 0, 0)) {
    const auto now = tick();
    if (now >= end) break;
    if (now - previous > p->longest_turn) p->longest_turn = now - previous;
    previous = now;
    const int count = recv(fd, packet, static_cast<int>(sizeof(packet)), 0);
    if (count == SOCKET_ERROR) {
      const int error = WSAGetLastError();
      if (error != WSAEWOULDBLOCK) return error;
      fd_set read_set;
      FD_ZERO(&read_set);
      FD_SET(fd, &read_set);
      timeval wait{0, 25000};
      if (select(0, &read_set, nullptr, nullptr, &wait) == SOCKET_ERROR) {
        return WSAGetLastError();
      }
      continue;
    }
    const auto arrival = tick();
    if (count != size || arrival < start || arrival >= end) {
      ++p->corrupt;
      continue;
    }
    std::uint32_t id;
    std::memcpy(&id, packet, sizeof(id));
    id = ntohl(id);
    if (id >= planned || std::memcmp(packet + 4, nonce, 16) != 0 ||
        std::memcmp(packet + prefix, tails + (id & 255) * (size - prefix), size - prefix) != 0) {
      ++p->corrupt;
      continue;
    }
    if (seen[id]) {
      ++p->duplicates;
      continue;
    }
    seen[id] = 1;
    if (id < highest) ++p->reordered;
    if (id > highest) highest = id;
    if (arrival - p->last > p->gap) {
      p->gap = arrival - p->last;
      p->gap_end = arrival - start;
    }
    p->last = arrival;
    ++bins[(arrival - start) * 10 / hz.QuadPart];
    InterlockedExchange(&p->verified, ++good);
  }
  return 0;
}
