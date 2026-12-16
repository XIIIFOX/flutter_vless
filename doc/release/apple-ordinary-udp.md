# UDP reply recovery in ordinary Apple Packet Tunnel builds

16 December 2026 · branch `fr/macos-connected-progress-cpu` · tested code `b1555d85`

## What failed

At `690c0941` and in the read-only `main` snapshot `7803fdd4`, the macOS and iOS
Example extensions use the library providers. Both packages selected the HEV
binary from Tun2SocksKit 5.15.0. Neither required the experimental Xray FIFO
or the grouped iOS diagnostic registry. A different failure in HEV can stop
replies on a single UDP association while its outgoing requests still work.

The macOS provider writes through a datagram bridge. The iOS provider gives
HEV the tunnel descriptor directly. When the packet output filled, a temporary
Darwin write error propagated through lwIP to HEV's UDP receive loop. The
loop kept a negative result for that direction and skipped it on subsequent
iterations. Activity in the other direction could keep the association alive.
An independent UDP association continued working. This evidence does not
establish why a whole VPN or an individual video session stopped.

## What ships in the test branch

* The [macOS](../../packages/flutter_vless_macos/macos/flutter_vless_macos/Package.swift)
  and [iOS](../../ios/flutter_vless/Package.swift) Swift packages select their
  own local HEV XCFrameworks by default. Both startup paths require the
  recovery capability. Xray selection, the normal 1500-byte MTU, the system
  network configuration and the Example subclasses are unchanged.
* The [build recipe](../../tool/build_apple_queue_hev.sh) exports HEV 2.15.0
  at `00c7eb9ad7ca381b0f1fee880abc1077fe9b93be` and its pinned submodules.
  It reuses the tested session buffers, packet validation, atomic counters
  and TCP_NODELAY patches. The iOS adapter is vendored from Tun2SocksKit
  5.15.0, revision `6cd93d0583db031d576ff1796f832f65f3aee06a`, with its
  license. Each package includes HEV notices and a SHA-256 inventory.
* [Darwin error handling](../../third_party/hev-macos-candidate/hev-udp-interrupted.patch)
  retries interrupted calls, handles EAGAIN and ENOBUFS on packet output
  and retires a broken UDP-in-UDP association on a permanent error.
  [Bounded recovery](../../third_party/hev-macos-candidate/hev-apple-udp-recovery.patch)
  reuses the current batch and yields outside the lwIP lock. The ten waits
  total 191 ms of requested sleep across the batch. At most 16 extra yields
  can finish interrupted waits. Actual elapsed time depends on scheduling.
  Shutdown is checked before resending. On the SOCKS uplink a send that
  committed zero datagrams can be retried once on ENOBUFS. HEV preserves a
  successful prefix without replaying it.
* If the output is still full when the budget expires, HEV can drop that
  datagram and read later replies. The fixed path adds no new packet queue.
  The original FIFO experiment remains opt-in. No release was published.

## Evidence and limits

The [black-box fixture](../../tool/fixtures/hev-udp/ordinary-queue.c) links the
unmodified archive under test, uses authenticated loopback SOCKS5 with two
independent associations and fills only the return direction of a 512 KiB
datagram socket pair. It verifies payloads, endpoints, the original control
connections and the absence of duplicate responses. Each pair of rows in
the [measurement table](evidence/apple-ordinary-udp-2026-12-16.csv) covers IPv4 and
IPv6. A control without pressure delivered every message in every build.

| Test | Held reply | Next replies | Neighbour replies |
| --- | ---: | ---: | ---: |
| macOS arm64, original 5.15.0 archive, 100 ms | 0/2 | 0/16 | 16/16 |
| iOS simulator, original HEV source, 100 ms | 0/2 | 0/16 | 16/16 |
| macOS arm64, default fixed library, 3 × 100 ms | 6/6 | 48/48 | 48/48 |
| iOS simulator arm64, default fixed library, 3 × 100 ms | 6/6 | 48/48 | 48/48 |
| macOS arm64, default fixed library, 350 ms | 0/2 | 16/16 | 16/16 |
| iOS simulator arm64, default fixed library, 350 ms | 0/2 | 16/16 | 16/16 |
| Actions Intel, original 5.15.0 archive, 100 ms | 0/2 | 0/16 | 16/16 |
| Actions Intel, default fixed library, 3 × 100 ms | 6/6 | 48/48 | 48/48 |
| Actions Intel, default fixed library, 350 ms | 0/2 | 16/16 | 16/16 |
| Actions Apple Silicon, original 5.15.0 archive, 100 ms | 0/2 | 0/16 | 16/16 |
| Actions Apple Silicon, default fixed library, 3 × 100 ms | 6/6 | 48/48 | 48/48 |
| Actions Apple Silicon, default fixed library, 350 ms | 0/2 | 16/16 | 16/16 |
| Actions iOS simulator, default fixed library, 3 × 100 ms | 6/6 | 48/48 | 48/48 |
| Actions iOS simulator, default fixed library, 350 ms | 0/2 | 16/16 | 16/16 |

On the local 100 ms runs, the reply arrived 26.99–31.00 ms after the queue
drained on macOS and 27.00–30.83 ms later on the simulator. The old
Tun2SocksKit simulator binary is a stub. Its negative control was built
from unpatched HEV at the revision above for arm64 iOS Simulator. The
physical iPhone extension was built and inspected, without device execution.

The [first Intel attempt](https://github.com/XIIIFOX/flutter_vless/actions/runs/49834235440/job/153550186404)
at `c4f8103f` recovered both associations, but dropped the two held replies.
It did not measure actual sleep duration. The [Intel repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49835202562/job/153553636579)
at `b1555d85` recorded 130.56–172.48 ms of actual hold for a requested
100 ms. This exceeds the previous nominal 127 ms wait budget. The repeat
also passed the 8 MiB TCP integrity check in each direction and the IPv6
TCP/UDP checks. The short integrity fixture measured 12.9 Mbit/s down and
73.1 Mbit/s up. It does not qualify the sustained 41.93 Mbit/s workload.

The [Apple Silicon and iOS simulator job](https://github.com/XIIIFOX/flutter_vless/actions/runs/49835202562/job/153553635734)
recorded 101.25–175.63 ms and 103.01–106.60 ms respectively for the
100 ms trials. It verified the 8 MiB payload in each direction on both
platforms. The short fixture measured 151.8/185.9 Mbit/s down/up on macOS
and 60.9/134.5 Mbit/s on the simulator. The job also linked the iPhone slice.
Across the three hosted environments the 350 ms trials actually held the
queues for 350.86–412.50 ms. All six held datagrams were lost, all 48
subsequent replies arrived and all six original associations survived.

Unsigned Release Example builds contained the recovery symbol on macOS
arm64, macOS x86_64 and iOS arm64. The static libraries Xcode selected
matched the corresponding package checksums. The macOS Swift suite ran
354 tests and the iOS simulator suite ran 330. Each skipped the optional
encrypted bootstrap smoke test and reported zero failures. All 62 cold
start checks and 22 deterministic error cases passed. A dry run of pub
packaging checked that both packages include their native libraries.

These tests exercise local forwarding with controlled pressure. They do
not measure real NetworkExtension scheduling, end-to-end video throughput,
CPU over an hour or an external server. No local VPN was started or stopped.

## Reproduction

Run `bash tool/build_apple_queue_hev.sh build/queue-rebuild` with Xcode and
a new output directory. An optional second argument names a recursive HEV
checkout containing the pinned objects. The script runs the deterministic
tests and builds separate macOS and iOS frameworks. Rebuilding with fresh
upstream checkouts matched all 13 entries in the two `Vendor/HEV-SHA256SUMS`
files, including the static archives, using the same Xcode toolchain.

Use CI scope `apple-ordinary-udp` to compare the original macOS archive,
run three strict 100 ms trials followed by the extended 350 ms recovery
test, and run packet bridge checks. For local checks, pass the path to
the selected static library to `bash tool/fixtures/hev-udp/ordinary-queue.sh`
with `control`, `stall` (old library), `lossless` or `recover`. For iOS
set `ORDINARY_SIMULATOR_UDID` to a disposable booted simulator and use the
simulator slice.
