# UDP CPU attribution and Android TCP port reuse

The release target is still open. These are development experiments in
`fr/macos-connected-progress-cpu`. No SDK, APK, Windows executable or plugin
default was published. See the [earlier controls](adaptive-queues-and-device-delivery.md)
and [transport matrix](macos-spike-and-protocols.md).

Each bulk transfer sends 300 MiB over 60 seconds, targeting 41.94304 Mbit/s.
A result needs exact delivery, sustained speed and less than 50% of a logical
core in every measured interval. Report incomplete counters separately. An
interval average cannot exclude shorter peaks. Repeated one-minute sessions
measure restarts and variability. The hour-long growth, stall and mixed TCP
churn checks remain separate. No local Mac network settings were involved.

## Android with the Xray client

Two disposable API 35 ARM64 emulators ran a real VpnService with the
published Xray 26.11.9-protect2 client, an owned VLESS/WebSocket peer without
TLS and the selected tun2socks worker. Compare the published worker, a clean
rebuild and a rebuild with the eligible TCP tuple reuse change. The latter
two isolate the change. The [fixture and hashes](../../tool/fixtures/tcp_tuple_reuse/android/README.md)
document both runs and the one overlapping host build.

| Worker | Reused ports succeeded | 300 MiB streams | Mbit/s mean | Client + tun CPU mean / max 1 s | Peak simultaneous RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Published | 0/140 | 1 | 41.9382 | 4.02 / 6.00% | 58.38 |
| Rebuilt control | 0/360 | 4 | 41.9376 | 4.19 / 10.01% | 58.63 |
| Patched | 360/360 | 4 | 41.9383 | 3.65 / 8.00% | 59.23 |

Every new-port attempt succeeded. The patch completed all 3,600 short TCP
exchanges including EOF. The slowest reused-port payload on the second
emulator arrived within 19 ms. The subsequent median 1,001 ms wait was for
EOF. There was no corresponding gap in continuous payload. The four patched
streams verified 1,200 MiB. Maximum block waits were 73 ms patched and 64 ms
on the corresponding controls. Bulk means use the samples closest to 60 s,
with actual elapsed time. The server and Java harness are excluded. This
supports the TCP fix on this path. One patched run peaked above both controls
on the second emulator. The small sample cannot establish a CPU improvement
or cover Android UDP, packaged ABIs, Vision or XHTTP.

* First series — [trials](evidence/udp-attribution-2026-12-15/android-ws-trials.csv), [waves](evidence/udp-attribution-2026-12-15/android-ws-waves.csv), [intervals](evidence/udp-attribution-2026-12-15/android-ws-windows.csv).
* Repeat — [trials](evidence/udp-attribution-2026-12-16/android-ws-trials.csv), [waves](evidence/udp-attribution-2026-12-16/android-ws-waves.csv), [intervals](evidence/udp-attribution-2026-12-16/android-ws-windows.csv).

## Physical iPhone 13 Pro Max

A signed Release fixture (156) ran the installed packet tunnel on iOS 27.2.1.
Only the dedicated test manager and 198.18.0.10/32 were used. Each trial
started a fresh provider. The app held the owned origin and peer on the
phone. CPU excludes that app, the cellular radio and a remote server. HEV
and the tagged Xray SDK both ran in the extension. There were 4,096 numbered
1,280-byte payloads per second in groups of eight. Setup and the two-second
drain are outside the forwarding throughput denominator.

[Trials](evidence/udp-attribution-2026-12-16/iphone-udp.csv) and
[intervals](evidence/udp-attribution-2026-12-16/iphone-windows.csv) include
only completed measurements. The first local control s02 failed at startup
(code 5, disconnect code 1) before sending any traffic. The manager was
disconnected and disabled. A configuration with only a freedom outbound
lacked the proxy endpoint needed for DNS setup. The corrected control keeps
a VLESS endpoint and routes only the owned UDP target to the local origin
through Xray freedom. No s03 transfer was run.

The per-window CSV also reports the transfer rate over the whole 100 ms
bins inside each CPU interval. The rates have their own denominator.
A full-trial delivery result includes all 245,760 packets regardless of
whether the interval CPU breakdown was complete.

### CPU attribution and limits

Each entry is the mean of the per-trial CPU percentages. Peaks and footprint
are the largest observed values. CPU is percentage of one logical core.
Each trial has roughly 55 seconds of complete five-second intervals inside
the transfer. The 60-second delivery check includes the edges. No peak is
subtracted or divided by the hardware core count.

| Trials | UDP port and policy | Extension | Xray threads | HEV thread | Kernel across extension | Peak CPU | Peak footprint MiB | Max gap ms | GC cycles, max |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| s01 / s04 | 18080 stock | 72.68 | 55.98 | 16.67 | 51.20 | 83.79 | 14.70 | 17.37 | 196 |
| s05 / s08 | 18080 p1gc200 | 71.69 | 52.93 | 18.72 | 51.21 | 73.86 | 18.41 | 21.21 | 28 |
| s06 / s07 | 18080 p1 | 72.03 | 53.46 | 18.53 | 50.48 | 74.03 | 13.81 | 17.33 | 165 |
| s09 / s12 | 18080 stock | 82.06 | 63.16 | 18.86 | 58.02 | 84.78 | 14.74 | 17.12 | 195 |
| s10 / s11 | 18080 local | 73.03 | 54.25 | 18.73 | 53.95 | 75.00 | 14.13 | 17.27 | 210 |
| s13 / s16 | 443 stock | 82.27 | 63.63 | 18.59 | 58.25 | 86.27 | 14.35 | 28.10 | 194 |
| s14 / s15 | 443 p1gc200 | 72.03 | 52.75 | 19.24 | 51.45 | 74.35 | 18.50 | 17.19 | 28 |
| s17 / s20 | 18080 p1 | 71.44 | 53.03 | 18.37 | 50.09 | 73.60 | 13.58 | 18.07 | 165 |
| s18 / s19 | 18080 peer | 65.91 | 48.23 | 17.62 | 44.87 | 67.49 | 13.69 | 17.34 | 165 |
| s21 / s24 | 18080 peer, r2 | 65.08 | 47.61 | 17.44 | 44.45 | 67.36 | 13.63 | 17.59 | 166 |
| s22 / s23 | 18080 peer, drain | 62.50 | 46.78 | 15.70 | 42.27 | 64.12 | 13.44 | 18.95 | 165 |
| s25 / s28 | 18080 peer, adapter | 63.73 | 47.57 | 16.14 | 42.87 | 64.85 | 13.91 | 17.53 | 166 |
| s26 / s27 | 18080 queue | 52.55 | 40.92 | 11.60 | 32.53 | 55.01 | 13.67 | 17.57 | 166 |
| s29 / s32 | 18080 until empty | 53.63 | 41.75 | 11.82 | 33.30 | 54.74 | 13.69 | 18.53 | 166 |
| s30 / s31 | 443 until empty | 53.71 | 41.41 | 12.27 | 33.14 | 55.75 | 13.89 | 18.15 | 166 |

All 30 transfers delivered exactly 7,372,800 datagrams (9,437,184,000 bytes).
No duplicate, corruption, reordering or unsent packet was recorded. The
slowest transfer was 41.9383 Mbit/s and the longest receive gap was 28.10 ms.
**324 of 330 complete CPU windows were at or above 50%.** The first ring
saved 11.18 percentage points relative to its same-build peer control.
The later wakeup policy did not improve the average in the repeat.
None of the configurations met the full target.

The provider reads process user and kernel CPU with getrusage. It identifies
the HEV run thread directly and matches a private creation-time marker on
Go-owned threads. Per-thread user plus system deltas come from Mach thread
info. Xray totals include its Go runtime, socket operations and any native
work on those threads. Thread names and IDs are omitted from the export.
The difference from process CPU stays in `other`. Exited threads can leave
unobserved work and samples are staggered. Kernel CPU is a breakdown of the
same time and must never be added again. Thread totals estimate ownership. Use [Apple CPU Profiler](https://developer.apple.com/videos/play/wwdc2025/308/)
for stack-level follow-up. Read [Go runtime metrics](https://pkg.go.dev/runtime/metrics)
separately. GC estimates include setup and drain, and cannot be subtracted
from OS CPU time.

* Stock read back GOMAXPROCS 6 and GOGC 10. p1 changes parallelism to 1.
  p1gc200 also changes GOGC to 200. All used a 30 MiB soft Go limit.
  Reducing collections from 165 to 28 at fixed parallelism saved only
  0.34 percentage points in this sample and increased peak footprint by
  4.60 MiB. There is no case here for shipping the GC change.
* s04 contained four intervals where HEV and Xray CPU both fell sharply
  without throughput loss. This explains the spread between the two stock
  pairs. CPU frequency and core placement were not instrumented.
* s09–s12 interleave the full path with local delivery. Bypassing the
  VLESS/WebSocket/TLS leg saved about 9 percentage points in this comparison.
  Even local delivery remained above the target. It replaces that leg with a
  different UDP socket path, so the difference cannot be assigned to TLS alone.
* Port 443 exercises the VLESS UDP port exception in the pinned
  `proxy/vless/outbound/outbound.go` mux condition. These numbered UDP
  packets do not implement QUIC. The configured port is in the receipt.
* s17–s20 used a second SDK. The [peer experiment](../../tool/fixtures/ios_owned_profile/connected_peer.py)
  keeps authentication and pins only the already verified local UDP pair.
  Both peer trials recorded one successful connection and 245,761 writes
  including the setup response. System time on the Go threads averaged
  35.32% on p1 and 30.67% on peer. Total extension CPU fell by 5.53 points.
  These numbers include the cost of the new counters. A connected UDP
  socket can report different errors. Do not apply this to external sockets.
* s21–s24 link two [HEV builds](../../tool/fixtures/ios_owned_profile/build_hev_pair.sh)
  from the same five pinned revisions. Both use the same r2 changes and
  the peer SDK. Only `hev-socks5-session-udp.o` differs. The drain variant
  reads additional ready datagrams before yielding, with the original
  upper bound and backpressure. Every signed build's extension link map
  identified exactly one intended HEV archive. Neither is the stock library.
* s25–s28 keep the same queue-capable diagnostic SDK and the
  [HEV receive adapter](../../tool/fixtures/ios_owned_profile/hev_queue.py).
  In the peer control the ring never registers. In the queue arm the first
  setup reply still uses the connected UDP path. The first regular datagram
  of each batch then wakes HEV via the same connected socket. The
  [bounded ring](../../tool/fixtures/ios_owned_profile/udp_queue.c) holds
  up to 128 later SOCKS5 datagrams. The receiver must match the connected
  loopback pair and the complete native head before draining any entries.
  Counters separate kernel sends, enqueues, successful dequeues and errors.
  A fallback or accounting mismatch fails the experiment. The ring carried
  319,971 of 491,520 packets, with no overflow or discrepancy. One s27 poll
  missed a thread. Both adjacent intervals have partial attribution. The
  process CPU values remain intact. s26 alone peaked at 53.20%.
* s29–s32 delay rearming a real UDP wakeup until HEV polls an empty ring.
  After a successful read HEV must poll again before waiting for I/O.
  No timer, additional wait, change in payload, rate or sender burst size
  is used. The two middle trials use port 443. Only the outer two directly
  compare against the original queue on port 18080.
* **The ring is for a single association in a fresh process.** It does not
  provide lifetime tracking or isolation across simultaneous sessions. An
  implementation for general use would need per-association ownership, a
  memory budget, fairness, teardown and descriptor reuse tests, and checks
  under backpressure. Keep it out of packaged libraries.

### Reproducing the iOS tests

Work in a disposable source copy built from the test branch. Apply the
[142](../../tool/fixtures/ios-owned-profile-142.patch),
[146](../../tool/fixtures/ios-owned-profile-146-delta.patch),
[154 UDP](../../tool/fixtures/ios-owned-profile-154-udp-delta.patch),
[154 Go](../../tool/fixtures/ios-owned-profile-154-go-delta.patch) and
[156](../../tool/fixtures/ios-owned-profile-156-attribution-delta.patch)
patches in order. All five applied cleanly and reproduced the three final
Swift sources byte for byte. Enable the four conditions from the
[154 setup](adaptive-queues-and-device-delivery.md) in both targets.
Add `FLUTTER_VLESS_IOS_UDP_443` for s13–s16 and s30–s31. Build the diagnostic
libraries from the repository root with this command.

```sh
bash tool/fixtures/ios_owned_profile/build_udp_attribution_sdk.sh "$OUT" --with-queue
```

The [helper](../../tool/fixtures/ios_owned_profile/build_udp_attribution_sdk.sh)
uses producer `369900f8`, Xray v26.11.9 and an isolated Go 1.27.3 copy with
a checked runtime source hash. Install the selected `XRay.xcframework` in
the disposable iOS build only. Use the same architecture and Tun2SocksKit
dependency as the 154 fixture for s01–s20. Use the metrics SDK through
s16, the peer SDK for s17–s24 and the queue SDK for s25–s28. For s29–s32
repeat with `--until-empty` in a fresh directory. The device arm64 static library hashes observed
here were as follows.

| SDK | SHA-256 |
| --- | --- |
| metrics | `d60f41a63e82019f11c71a291221246a45f7f1a1b7b9d1c8d9b9f3cec043537f` |
| peer | `ee0e792d996fef5a3e951172868790681e981bea33ef52df610f389eb5c1351f` |
| queue | `d2a16de4b5ef5c4c7214dc2e9975c8f99f2e6bcf9acacd0fb7a660c396bd9345` |
| until-empty | `25e1e461ec6604afe0b1239c1adf13b54b699e91baa85eb66e990bd8345b8a24` |
| HEV control | `379517a7670443416ad8b5ea3cdf0319f6df1a9243cdfc418e85957f0bf68a21` |
| HEV drain | `acc79bf5fa9b5f6e39607bbb0b459f5171a60bfd4c203eb1f8aa4c18579304c5` |
| HEV adapter | `3722db7ff21b09862e35838de034a51d4c8b5b14457419ef8d9f7b8d8faf90bc` |

Build the HEV control and drain variants using the pinned Git objects and
the arguments in `build_hev_pair.sh`. Pass the resulting drain source and a
fresh directory to `hev_queue.py` for the adapter build. Supply the selected
static archive to the XrayTunnel target before the ordinary HEV linker flag,
generate the link map and fail if it contains objects from another HEV
archive. The queue build must contain `fv_udp_push`, `fv_udp_seen` and
`fv_udp_pop`. The external build label in each private directory's
`hev.txt` comes from this selection (`kit515`, `r2`, `drain`, `queue-adapter`,
`until-empty`). The last two use the same HEV adapter with different SDKs.

Start from a disabled owned test manager, with permission for the device
VPN. Run the preflight, prepare fresh one-use [loopback TLS inputs](../../tool/fixtures/ios_owned_profile/prepare_owned_tls.py)
and use the `loopback-udp` phase, `ws-tls` transport and explicit
`--flutter-vless-owned-udp-policy=ARM`. Never use an ordinary profile.
Check teardown between trials and restore the ordinary Release app over the
fixture. For each completed trial, export only the app's receipt and provider
CSV to a private numbered directory. Run the [offline verifier](../../tool/fixtures/ios_owned_profile/report_udp_cpu.py)
with an output directory followed by the numbered directories. It writes
the tables and exits nonzero if any target fails.

## Windows through Actions

These are real Wintun transfers in isolated Windows x64 jobs. The
[artifact manifest](evidence/udp-attribution-2026-12-16/windows-manifest.json)
records run links, revisions and verified SHA-256 digests.
[Per-trial results](evidence/udp-attribution-2026-12-16/windows-udp.csv)
and [per-worker windows](evidence/udp-attribution-2026-12-16/windows-intervals.csv)
retain raw process CPU, including suspect readings.

The workers are published Xray 26.11.9-r2 and one test build of tun2socks
at `4127937ea7c4` per job. It grows the receive queue at 32 datagrams in
100 ms. Both arms read back 128 to 512 KiB on that socket. Each complete
job runs eight one-minute phases, A B B A separately for IPv4 and IPv6.
The origin in the UDP load uses the owned SOCKS relay. The fixture also
requires an HTTP transfer through the VLESS peer before starting that load.

* **Queue** changes only Xray's UDP receive request. B requests 512 KiB
  on the dedicated SOCKS outbound. `customSockopt` targets UDP and matches
  UDP4 on this underlay. The pre/post observations confirm that the peer
  belongs to Xray. A separate [Winsock capacity check](https://learn.microsoft.com/en-us/windows/win32/api/winsock2/nf-winsock2-getsockopt)
  succeeds. The published executable does not expose a readback for its
  own socket. The actual receive queue size there is unknown.
* **Phase** keeps the request on both arms. B shifts group send deadlines by
  up to 0.977 ms without changing payload, rate or the number of groups.
  The observed phase matched the expected shift in all eight trials. This
  is a timing diagnostic. Changing a laboratory sender cannot fix remote
  traffic arriving in a user session.
* **Parallelism** also requests 512 KiB on both arms. B supplies
  `GOMAXPROCS=1` to both workers. The environment is checked. Neither
  binary reports the effective runtime value here.

The first two attempts
([2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/49648743115),
[2022](https://github.com/XIIIFOX/flutter_vless/actions/runs/49648749819))
stopped at a pre-load fixture guard. The Go test now admits exactly one
eligible experiment. In [2025 queue](https://github.com/XIIIFOX/flutter_vless/actions/runs/49650008474)
the third startup reached the tunnel ready state but timed out while
waiting for HTTP headers within the original five seconds. Only the two
preceding transfers count. The setup failure did not provide an origin
receipt. Later scheduler jobs retain the HTTP stage and origin timestamps
even on failure. No timeout or packet threshold was relaxed.

Each row combines the specified arm within one job. The identifier links
to the full run. CPU shows the mean of trial means and the largest
five-second reading. A missing process tick with positive cycles in either
worker invalidates that interval. Lost packets are split at the calibrated
Xray downlink byte counter. Those boundaries cannot identify the exact
socket that dropped a packet. Unsent packets are listed separately.

| Run | Server, factor and arm | Trials | Unsent | Missing before / after | Min Mbit/s | Max gap ms | Raw CPU mean / peak % | Incomplete windows | Scheduled peak % | RSS MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [08474](https://github.com/XIIIFOX/flutter_vless/actions/runs/49650008474) | 2025 queue A | 2 | 0 | 55 / 0 | 41.934 | 141.70 | 31.91 / 77.81 | 4/24 | — | 71.55 |
| [15500](https://github.com/XIIIFOX/flutter_vless/actions/runs/49650015500) | 2025 phase A | 4 | 0 | 0 / 0 | 41.943 | 194.79 | 30.04 / 68.75 | 13/48 | — | 73.95 |
| [15500](https://github.com/XIIIFOX/flutter_vless/actions/runs/49650015500) | 2025 phase B | 4 | 0 | 0 / 0 | 41.943 | 210.80 | 18.03 / 35.94 | 0/48 | — | 80.22 |
| [23188](https://github.com/XIIIFOX/flutter_vless/actions/runs/49650023188) | 2025 parallelism A | 4 | 288 | 0 / 0 | 41.891 | 202.71 | 6.71 / 23.12 | 11/48 | — | 77.18 |
| [23188](https://github.com/XIIIFOX/flutter_vless/actions/runs/49650023188) | 2025 parallelism B | 4 | 0 | 0 / 0 | 41.943 | 141.50 | 22.68 / 52.19 | 9/48 | — | 71.55 |
| [31135](https://github.com/XIIIFOX/flutter_vless/actions/runs/49650031135) | 2022 queue A | 4 | 0 | 2 / 0 | 41.943 | 152.32 | 2.00 / 13.48 | 18/48 | — | 69.42 |
| [31135](https://github.com/XIIIFOX/flutter_vless/actions/runs/49650031135) | 2022 queue B | 4 | 0 | 0 / 0 | 41.943 | 135.74 | 10.08 / 40.31 | 13/48 | — | 66.97 |
| [64875](https://github.com/XIIIFOX/flutter_vless/actions/runs/49652564875) | 2025 queue A | 4 | 280 | 19 / 0 | 41.796 | 143.07 | 21.65 / 59.06 | 9/48 | — | 73.86 |
| [64875](https://github.com/XIIIFOX/flutter_vless/actions/runs/49652564875) | 2025 queue B | 4 | 0 | 0 / 0 | 41.943 | 188.37 | 5.28 / 21.88 | 6/48 | — | 75.78 |
| [24580](https://github.com/XIIIFOX/flutter_vless/actions/runs/49652824580) | 2022 queue A | 4 | 0 | 47 / 0 | 41.935 | 167.62 | 20.55 / 66.25 | 0/48 | 45.61 | 70.07 |
| [24580](https://github.com/XIIIFOX/flutter_vless/actions/runs/49652824580) | 2022 queue B | 4 | 0 | 0 / 0 | 41.943 | 246.02 | 28.41 / 94.06 | 0/48 | 46.27 | 67.97 |
| [15006](https://github.com/XIIIFOX/flutter_vless/actions/runs/49652815006) | 2025 parallelism A | 4 | 0 | 0 / 0 | 41.943 | 197.06 | 26.37 / 105.625 | 4/48 | 33.70 | 72.64 |
| [15006](https://github.com/XIIIFOX/flutter_vless/actions/runs/49652815006) | 2025 parallelism B | 4 | 0 | 0 / 0 | 41.943 | 226.59 | 24.28 / 82.19 | 9/48 | 29.58 | 79.32 |

Two complete queue comparisons without the scheduler probe sent every
planned packet in B and verified all 1,966,080 at 41.943 Mbit/s. A lost
21 before the counter and the sender left 280 unsent in one 2025 trial.
All 21 losses were within 100 ms of a sender resumption. B still had
19 incomplete CPU intervals in 96. This comparison supports further
testing of the queue change. There is no basis to guarantee zero loss.
In the parallelism job, A also left 288 packets unsent. The fixture
stops offering new groups at 60 seconds even if a pause cut into its
time budget. The unsent packets count against speed and completeness.

### Interpreting Windows CPU

The process gate uses user + kernel CPU time for the two workers. QPC checks
the elapsed-time denominator. For the first four jobs changing that denominator
moved individual readings by less than 0.10 percentage point. Under the
same steady schedule in the phase test, the process reading ranged from
0 to 68.75%. Yet cycles per verified datagram in those 48 intervals ranged
from 116,327 to 126,947. Shifting the phase removed the zero readings.
For the parallelism comparison, B reduced cycles per sampled verified
datagram from 120,786 to 84,849 but still had a 52.19% raw peak. Do not infer
CPU seconds from [process cycles](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryprocesscycletime).

The [scheduler observer](../../tool/windows/scheduling_probe/README.md)
sums scheduled thread intervals of the two owned processes across the
runner's virtual CPUs using [context switches](https://learn.microsoft.com/en-us/windows/win32/etw/cswitch).
Each measurement uses the same 13 QPC boundaries as the process samples.
Interrupts and VM descheduling may be included. Partial coverage, missing
switches and event loss are disqualifying. The observer retains numeric
totals and writes no trace file. It leaves the original gates intact.

To repeat, dispatch `windows-runtime.yml` on the test branch with
`validation=wintun-transports`, `runtime_source=published`, a single explicit
Windows runner, `udp_downlink=true`, `udp_origin_ab=true` and the desired
`origin_factor`. Add `udp_schedule=true` for the extra measurement. Extract
the matching `windows-wintun-udp-origin-ab` archive after verifying the
manifest digest. The [exporter](../../tool/windows/report_udp_origin.py)
accepts an output directory and one or more
`run_number,year,path/to/ab-results.json` arguments. It keeps completed
trials when a later setup failed and returns nonzero on incomplete or
failed runs.

All 192 scheduler intervals were valid and below 50%. There were no lost
scheduler events. The process counters exceeded or reached 50% in 46 of
the same windows. The following comparisons use matched intervals. The
last column reports the scheduler reading at the time of the **process**
peak, which usually differs from the scheduler peak.

| Run and arm | Mean scheduled Xray | Mean scheduled tun | Mean sum | Scheduled peak | Raw process peak | Scheduled at raw peak |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2022 queue A | 21.31% | 19.37% | 40.68% | 45.61% | 66.25% | 41.54% |
| 2022 queue B | 21.26% | 20.06% | 41.33% | 46.27% | 94.06% | 42.18% |
| 2025 parallelism A | 15.18% | 15.49% | 30.67% | 33.70% | 105.625% | 30.12% |
| 2025 parallelism B | 12.39% | 10.04% | 22.43% | 29.58% | 82.19% | 23.57% |

This strongly implicates process time accounting on these runners for the
reported spikes. None of those peaks was corroborated by the scheduler.
It does not explain lost data. In the 2022 scheduler run A lost 47 more
datagrams before the Xray counter and B lost none. Across all three complete
queue comparisons B delivered 2,949,120/2,949,120. A lost 68 and did not
send 280. Including the interrupted experiment, all 123 missing packets
were in the first 100 ms after a sender resumption. This association
cannot identify the underlying cause of each pause.

**All seven measured jobs remain red.** They include failed controls,
incomplete process readings or over-threshold raw CPU. Fifteen of 50
completed trials passed every original check. On 2025, the single-P
variant reduced mean scheduled time by 8.24 points in the matched job.
Both scheduler B arms delivered all 983,040 of their respective packets
at 41.943 Mbit/s. Different runner types and different factors prevent
ranking the two B arms against each other. These are one-minute UDP
trials on hosted machines. Any new acceptance rule needs an independent
repeat, extended runs and packaging checks.

### Scope of the checks

Local checks passed for the five attribution tests, seven Android report
tests and 133 Windows fixture tests. Both ring modes passed concurrent
loopback tests with address and undefined-behavior sanitizers. They covered
8,192 replies per address pairing with a separate producer thread, both
IPv4 and IPv4-mapped receivers, plus overflow, corruption and peer mismatch.
The HEV build pair passed the UDP regressions and differed in one object.
The adapter test exercised a real head and seven queued datagrams through
the HEV parser with mocked system calls. The connected Go socket tests
verified eight associations, including dynamically learned ports.

The measured CPU costs justify work on the local UDP boundary. An ordinary
release needs parity tests with multiple independently authenticated flows,
concurrent TCP and UDP, network changes, idle timeouts and warm one-hour
runs before any optimization is promoted. The Android emulator is gone.
The physical iPhone has the ordinary signed Release 155 again with the
existing app container. No Mac VPN settings were changed.
