# Sustained UDP and simultaneous iPhone flows

This work uses `fr/macos-connected-progress-cpu`. All binaries described
here are private measurement builds or existing published dependencies.
The [earlier controls](udp-attribution-and-xray.md) describe the packet
format and the CPU accounting. An interval at or above 50% of one core,
a pause of one second or longer, missing bytes or inadequate coverage
prevents an overall pass. A short run cannot qualify an hour of load.

## Windows

[2022 IPv4](https://github.com/XIIIFOX/flutter_vless/actions/runs/49657760979)
and [2025 IPv6](https://github.com/XIIIFOX/flutter_vless/actions/runs/49657770313)
use commit `655412bf`. These jobs test different family and OS combinations.
They cannot isolate an effect of Windows version or IP family.

The dedicated `windows-runtime.yml` workflow uses `validation=wintun-transports`,
published runtime, UDP downlink, origin comparison, `origin_factor=parallelism`,
scheduler capture and `udp_duration=hour-ipv4` or `hour-ipv6`. The two
`pilot-*` modes last 180 seconds. Only the candidate is tested here. It
runs public Xray r2 and an adaptive test build of tun2socks with GOMAXPROCS
set to 1 in each process's environment. Winsock confirms the tun2socks
receive buffer. The request to Xray for 512 KiB has no in-process readback.

[The sustained fixture](../../tool/windows/runtime_udp_sustained.py) schedules
14,745,600 replies of 1,280 bytes in an hour through the owned Wintun adapter
and the loopback SOCKS relay. The same two workers also carry three series
of 200 short TCP connections over VLESS/WebSocket/TLS starting at 20, 40
and 55 minutes. Each series starts ten connections per second for 20 seconds.
Each exchange checks 5,120 request bytes, 8,192 response bytes, an origin
receipt, EOF and adapter identity. A failed wave remains visible while UDP
continues. The fixture asks the existing Xray StatsService for Go counters
once per minute and around each wave, then measures recovery after idle.
The UDP origin counts a calibration packet separately. The hourly target
is exactly 18,874,368,000 useful bytes with no duplication or reordering.

Count both Xray and tun2socks. Preserve process time, query cycles and
[scheduled time](../../tool/windows/scheduling_probe/README.md) independently
in each of the 720 five-second windows. Reject lost ETW events, incorrect
boundaries and incomplete coverage. A tail received after the final sample
counts toward final delivery but fails sampled coverage. The service, local
peer, generator, Python's packet history and the ETW reader are outside
both worker memory and CPU totals. TCP adds work on top of UDP.

## Physical iPhone fixture 157

Apply the [previous five patches](udp-attribution-and-xray.md#reproducing-the-ios-tests)
and then [the flow delta](../../tool/fixtures/ios-owned-profile-157-flows-delta.patch)
in a clean, disposable source copy. Use the same four compilation conditions.
Build the test SDK with
`bash tool/fixtures/ios_owned_profile/build_udp_attribution_sdk.sh "$OUT" --channels`.
The SDK uses a private connected-peer tree and runs the Go race and native
channel tests before binding. Generate the HEV control and drain source as
in the preceding experiments, then run
`python3 -B tool/fixtures/ios_owned_profile/hev_channels.py "$DRAIN/source" "$ADAPTER"`.
Use `$OUT/channels/XRay.xcframework` and only the channel HEV archive
for the test extension. Verify both signatures and the extension link map.

| Build input | SHA-256 observed |
| --- | --- |
| Device Xray static library | `4756a3fa67739ca097cfa9c2dde7cb3e3b400d1ec51bf82158a0cb9242b177dd` |
| HEV device archive | `c94ab19d92f336c45b5a2cfa593ade4441be9f057a2ea5d0aa33c1ace50275e0` |
| Signed 157 extension executable | `2eb4c9c679b7ccbb2c4cbe82a0a0b4fc70acc6d4964964cab506a0282b2bd82c` |

The procedure uses only the dedicated local profile on an available phone,
with fresh TLS inputs and the preflight described in the earlier tests.
The UDP flag `--owned-udp-flows=1`, `4` or `8` selects distinct
utun-scoped sockets. Each must return its own random challenge and prove
a distinct loopback port. Groups of eight messages rotate among the clients.
The total rate stays at 4,096 packets per second. A minute gives 245,760,
61,440 or 30,720 data messages per client respectively. Verify each ID,
byte, client, per-client order and pause independently. The `peer` control
uses the same HEV adapter with no TX queue and still pays for its RX checks.
Use `queue` for the channel arm. Record `channels` in the private trial's
`hev.txt` and pass the numbered directories to `report_udp_cpu.py`.
Restore the ordinary Release app over the diagnostic app after testing.

### Lifetime and measurements

The [C registry](../../tool/fixtures/ios_owned_profile/udp_channels.c)
pairs loopback endpoints only after HEV's successful SOCKS authentication
and connected UDP association. Go registers inside RawConn.Control and
C owns a duplicate until the association closes. Per-generation tokens
prevent a reused descriptor number from receiving old data. The first
reply is a real UDP proof. A native packet wakes an idle receiver. Subsequent
frames can use bounded storage while a batch drains. A single synthetic
empty read ends a drain, and further readiness goes to the socket.
The shared pool allows 256 frames up to 1,536 bytes, 128 frames per pair
and 16 pairs. Storage measured 420,000 bytes including the lock on arm64.

A full queue disables the shortcut for that generation. Older data drains
first. A mismatched native head invalidates the pending data. Discards,
fallbacks, stale tokens, incorrect active counts and unbalanced enqueue
and dequeue totals all fail the queue check. Count one native proof per
flow in addition to the data. A successful software test alone gives no
device CPU or battery result.

Host checks cover 32,768 concurrent data packets, 1,024 EV_CLEAR wakeups
with 8,192 packets, ring saturation, descriptor reuse and concurrent close.
The C harness passed 25 repeated runs, ASan/UBSan and TSan. The Go bridge
passed four race-enabled repetitions with eight concurrent channels and
a connected-socket control. The Swift verification test exercised all
245,760 packet IDs for each flow count. The updated CPU reporter reproduced
the existing fields of all 30 earlier [phone rows](evidence/udp-attribution-2026-12-16/iphone-udp.csv).

### Immediate wait after the last packet

The HEV receiver used to count a partially filled batch as progress after
the queue had already become empty. It yielded once more, tried both sockets
again and only then waited. The [optional wait experiment](../../tool/fixtures/ios_owned_profile/hev_channels_wait.py)
requires a confirmed empty queue, functioning event subscriptions, a live
session and no pending upload, pressure or exhausted batch budget. The
SOCKS control connection is still checked before sleep. An incoming packet
starts with a real socket event once the lock has marked this receiver idle.

In the local test with the real scheduler and kqueue and a simulated lwIP
delivery, 1,024 separate arrivals triggered the following operation counts.

| Test build | Active yields | UDP reads | Control reads | Waits |
| --- | ---: | ---: | ---: | ---: |
| 157, channels | 1,024 | 2,049 | 2,049 | 1,024 |
| 158, channels-wait | 0 | 1,025 | 1,025 | 1,024 |

The test covers wakeups before and after the wait, simultaneous control
traffic, pressure, cancellation and rearming. The 15 scenarios passed,
including 50 repetitions. This demonstrates fewer socket operations on
the host. It cannot establish CPU savings on iOS. To reproduce, feed
`$ADAPTER/source` to `hev_channels_wait.py` with a fresh output directory.
Keep the same SDK and Swift sources. The archive used to sign 158 had
SHA-256 `641f00850f811bd17f63e5abebf1b0f948313d8f2f8951a93a442119099234a3`.
The corresponding extension executable was
`ec64b545d3450e0ab00337af96da3e9ba1a5db1ba5b8a1a096b5a945942fda2d`.
Use the external HEV label `channels-wait`.

### Rejected uTLS read-ahead experiment

The [isolated receiver](../../tool/fixtures/ios_owned_profile/utls_probe/README.md)
compares the pinned uTLS reader with a 16 KiB initial ciphertext buffer.
The loopback server runs in another process. The WebSocket/TLS 1.3 reader
and verifier run on the arm64 host. No HEV, extension or phone CPU is
included. Each arm delivered 327,680 ordered payloads in eight ten-second
samples across two builds. [All 16 measurements](evidence/sustained-2026-12-16/utls-host.csv)
are retained.

| Buffer | Average TCP reads per 10 s | Reads taking ≥100 µs | CPU, first build | CPU, rebuild | CPU across both | Mbit/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 17,502 | 5,094 | 2.872% | 2.633% | 2.752% | 41.954 |
| 16 KiB | 12,557 | 5,065 | 2.763% | 3.002% | 2.882% | 41.955 |

The larger buffer reduced calls to the underlying TCP reader by 28.25%.
Calls that took at least 100 µs remained almost unchanged. The sign of
the CPU difference reversed on the second build. Keep the existing TLS
behavior. A Go Read may entail more than one kernel operation.
