# Android TCP reuse, Windows queue limits and physical iPhone VPN

The [next comparison](udp-attribution-and-xray.md) adds Xray to the Android
test, measures HEV and Xray threads separately on the phone and compares
Windows process CPU with independent scheduler intervals.

15 December 2026 · test branch `fr/macos-connected-progress-cpu`

**Release gate remains open.** The Android TCP fix passed the isolated emulator reproducer. Windows still has upstream UDP loss and excessive reported CPU. On the iPhone the three TCP transfers met the target, while UDP exceeded it. Only experiments, test tooling and evidence changed. Existing packages retain the old behavior.

The [manifest](evidence/adaptive-2026-12-15/manifest.json) records six Actions runs, attempts, commits and SHA-256 digests of 13 downloaded artifacts. Two runs passed. The tables include unsuccessful tests. The [earlier measurements](device-udp-and-worker-comparison.md) cover other transports, the standalone iPhone harness and Android XHTTP CPU spikes. The goal is exact application delivery, sustained 5 MiB/s (41.94304 Mbit/s) and CPU below 50% of one logical core in every measured interval. TCP delivery is checked at the application layer. The checks cannot rule out every packet retransmission. Intervals can miss shorter CPU peaks. Different rows cover different processes.

## Android short TCP connections

### Failure on the distributed forwarder

The API 35 x86_64 emulator uses the Android VPN service, the consumer pins at `b7ae98ff`, a diagnostic GC overlay and the same three 20-second waves of 200 TLS exchanges at 10 starts/s. The eight-second connect timeout stays in force. Direct controls are separate. The [Kotlin fixture](../../packages/flutter_vless_android/android/src/androidTest/kotlin/com/github/tfox/flutter_vless/xray/service/OwnedTcpChurn.kt) records the local endpoint after connecting. For a pending connect, the sampler can read the address via a duplicate descriptor using [ParcelFileDescriptor](https://developer.android.com/reference/android/os/ParcelFileDescriptor#fromSocket(java.net.Socket)) and [getsockname](https://developer.android.com/reference/android/system/Os#getsockname(java.io.FileDescriptor)). The [observer](../../tool/fixtures/android_churn_syn.c) reads only a fixed header prefix for the fixture target on tun0. The [matcher](../../tool/android_churn_guest_syn.py) distinguishes TCP handshakes by port, time and sequence. A missing observation stays unknown. The observer may itself affect scheduling.

| Actions | Vision | WebSocket | XHTTP H2 | Peak CPU / RSS of workers |
| --- | ---: | ---: | ---: | ---: |
| [First](https://github.com/XIIIFOX/flutter_vless/actions/runs/49613651033) | 600/600 | 600/600 | 600/600 | 11.81% / 172.44 MiB |
| [Repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49616098409) | SDK setup failed twice | 595/600 | 600/600 | 19.07% / 172.94 MiB |
| [Uptime alignment](https://github.com/XIIIFOX/flutter_vless/actions/runs/49616696144) | 595/600 | 600/600 | 585/600 | 18.55% / 172.84 MiB |

The Vision emulator archive failed to install before boot. Only that job was retried. The third run targeted 322 seconds of guest uptime after normal VPN warmup. Vision and WebSocket placed 200 first-wave starts inside 320–350 s. XHTTP started late and placed 92 there. Its 15 failures were in wave three outside that interval. The [wave table](evidence/adaptive-2026-12-15/android-connections.csv) includes handshake coverage, retransmissions and successful latency. The [resource table](evidence/adaptive-2026-12-15/tcp-churn.csv) records actual sampled seconds for the daemon, Xray and tun2socks on Android. Partial windows are excluded.

The [port reuse analysis](evidence/adaptive-2026-12-15/android-reuse.json) accounts for all 4,800 attempts across eight completed transport workloads. All 4,720 first observations of a port and all 55 later reuses after 76.015–181.737 s succeeded. **All 25 reuses after 8.747–16.524 s timed out** in 8.005–8.010 s. Intervals start at the prior application's completion. The 60 s split is a grouping threshold. No TCP state duration was measured this way. For the 25 failures, the observer saw 175 SYN packets including 150 retransmissions, no SYN-ACK and no capture drops. One guest connection need not correspond to one outer connection, particularly on XHTTP. These new observations cannot reconstruct the missing local endpoints in the 57 older failures.

### Where the SYN stops

In the pinned [gVisor receive path](https://github.com/google/gvisor/blob/1f30edfbb5d4/pkg/tcpip/transport/tcp/rcv.go#L586), a sufficiently new SYN can reopen a tuple during TIME_WAIT. [The next step](https://github.com/google/gvisor/blob/1f30edfbb5d4/pkg/tcpip/transport/tcp/connect.go#L1447-L1490) looks for a listener. [tun2socks](https://github.com/xjasonlyu/tun2socks/blob/57550350c847/core/tcp.go#L46-L79) uses a transparent TCP forwarder with no such listening socket. A new SYN can then go unanswered until the old state expires, before Xray or TLS. A two-stack test in memory confirmed the server endpoint was in TIME_WAIT and the client port was free.

The [candidate patch](../../third_party/tun2socks-native/android/gvisor-forwarder-timewait.patch) offers qualifying new SYNs to the original forwarder after listener lookup fails. It keeps the old timeout, sequence checks, timestamp checks where negotiated and the in-flight limit. It reserves admission before handing off and releases the previous endpoint before dispatch. Ordinary listening sockets keep their existing path. See [RFC 9293 §3.5.2](https://www.rfc-editor.org/rfc/rfc9293.html#section-3.5.2) and [RFC 6191](https://www.rfc-editor.org/rfc/rfc6191.html). Production review should still cover sequence wraparound, delayed duplicates after handoff, failure to complete a new handshake and high concurrency.

The [offline regression](../../tool/fixtures/tcp_tuple_reuse/README.md) repeats five ports after nine seconds. The original timed out on 5/5, while the patched stack finished 5/5 on the first SYN. New ports, exact old duplicates and all ten admission cases passed. The host race-detector comparison passed. A separate forced two-CPU race run failed on a control exchange and another stressed run saw a repeated SYN-ACK. No race report was emitted. Those instrumented stress tests remain inconclusive.

### Android ARM64 test through VpnService

A [separate debug APK](../../tool/fixtures/tcp_tuple_reuse/android/README.md) on a disposable ARM64 API 35 emulator used Android's TCP client, [VpnService](https://developer.android.com/reference/android/net/VpnService), a real TUN descriptor and a local SOCKS5 peer that initiates close. Only the fixture UID and one destination were routed. This isolates the forwarder from Xray. It also reproduces the failure with the actual published ARM64 binary. Explicitly binding twenty port pairs in each wave creates a repeatable case even on an emulator without the original timing pattern. The second use starts ten seconds after the first. Each connection verifies a distinct 16-byte echo and EOF.

The published worker reports Go 1.25.4 and a modified source tree at 57550350c847. Both comparison workers use the same clean upstream source, a fixture-only file-descriptor adapter, Go 1.26.3, NDK 28.2 and the same compiler flags. Only the candidate changes gVisor. Rebuilding the APK from the checked-in builder reproduced all three worker hashes. The fresh APK also restricts its launch activity to shell callers holding the required permission.

| Trial | Verified | Repeated ports verified | Longest successful connect ms | CPU mean / max | Peak RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Published initial | 180/200 | 0/20 | 4 | missing | missing |
| Clean source A | 180/200 | 0/20 | 8 | 0.95 / 1.43% | 14.00 |
| Patched B | 600/600 | 60/60 | 62 | 1.01 / 2.88% | 16.63 |
| Published repeat | 180/200 | 0/20 | 3 | 1.06 / 1.90% | 13.38 |
| Patched B, rebuilt APK | 600/600 | 60/60 | 5 | 1.36 / 1.90% | 20.13 |

A measurement command failed during the initial published run. The exchange receipts were intact. In both published trials and in the unmodified rebuild **every** repeated port timed out after 8.001–8.010 seconds. Each B trial ran three consecutive waves with disjoint port sets. For a matched sample size, its first wave alone had 200/200 successful connections including all 20 reused ports. The patched arm's additional waves add concurrent TIME_WAIT entries. Comparing its final RSS directly to a single wave could overstate the difference.

The [worker CSV](evidence/adaptive-2026-12-15/arm64-worker.csv) and [time series](evidence/adaptive-2026-12-15/arm64-worker.json) cover only the tun2socks process. CPU and RSS use guest /proc observations about two seconds apart at 100 ticks/s and 4 KiB pages. The endpoints were read sequentially. The sampler omits unsampled startup and shutdown. None of these percentages certify total VPN CPU with Xray.

Each separate bulk test verified 4,800 patterned 64 KiB blocks and EOF. All seven trials delivered 300 MiB each. Early published and candidate runs saw 201 ms and 187 ms maximum block times. Other work, including a build during the candidate run, could have affected the host. The rebuilt APK then repeated a matched experiment without a concurrent build.

| 60 s repeat | Mbit/s | Worker CPU mean / max | Peak RSS MiB | Max block ms |
| --- | ---: | ---: | ---: | ---: |
| A | 41.9402 | 2.81 / 3.37% | 19.63 | 18 |
| B | 41.9409 | 2.74 / 3.37% | 19.63 | 31 |
| B | 41.9396 | 2.56 / 3.32% | 19.63 | 18 |
| A | 41.9409 | 2.56 / 2.90% | 19.38 | 17 |

There is no measurable sustained throughput penalty in this sample. The longest B block still exceeded A. An actual packaged candidate with the consumer's full worker changes, all ABIs and the original Vision, WebSocket and XHTTP matrix remains necessary before a default change. Apple uses HEV in these tests and does not share this gVisor forwarder.

## Windows Wintun under load

The [Server 2022 run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49613539008) and [Server 2025 run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49615101106) each tested eight one-minute phases through Wintun and an owned VLESS peer. Each IP family ran A, B, B, A on one runner with the same Xray, Wintun and sender. Both tun2socks workers were built from `4127937ea7c4` using Go 1.23.1. The control hash differs from the distributed executable. A uses the default queue. B adds only the [experimental queue policy](../../tool/windows/udp_adaptive_fixture_windows.go.in) to the owned UDP flows. No copy optimization was included.

In all eight B phases the 32nd received datagram within 100 ms triggered an increase from 128 to 512 KiB, verified with [Winsock getsockopt](https://learn.microsoft.com/en-us/windows/win32/api/winsock2/nf-winsock2-getsockopt). The additional process-wide budget was 8 MiB. In each of two loopback waves per server, 64 concurrent sockets verified 16,384 messages. Exactly 21 grew, 43 remained at their default and all credit returned on close. The largest extra configured capacity was 7.875 MiB. This checks socket accounting separately from Wintun. Worker RSS cannot measure all kernel memory.

| Server / arm | Missing / 983,040 | Before / after counter | Min Mbit/s | Max gap ms | Raw CPU peak | Incomplete windows / 48 | Peak RSS MiB | Cycles / verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2022 A | 348 | 117 / 231 | 41.918 | 206.74 | 20.00% | 10 | 67.72 | 119,798 |
| 2022 B | 0 | 0 / 0 | 41.943 | 187.30 | 11.56% | 17 | 68.76 | 118,496 |
| 2025 A | 945 | 180 / 765 | 41.843 | 212.44 | 97.19% | 5 | 74.44 | 176,839 |
| 2025 B | 10 | 10 / 0 | 41.941 | 184.97 | 102.50% | 3 | 72.73 | 174,375 |

The [per-phase CSV](evidence/adaptive-2026-12-15/windows-udp.csv) includes sent and missing packets close to sender resumptions. The [2022](evidence/adaptive-2026-12-15/windows-49613539008.json) and [2025](evidence/adaptive-2026-12-15/windows-49615101106.json) receipts include per-worker timing, cycles, sequence gaps and cleanup. The calibrated Xray downlink byte counter counts 1,290 bytes per IPv4 datagram and 1,302 per IPv6 datagram. The deficit **after** it went from 996 to zero across both machines. The deficit **before** it went from 297 to ten. These are aggregate boundaries. Neither the exact dropping socket nor a cause inside Xray follows from those counts.

All control losses occurred within 100 ms of resuming after a sender pause. There were 103,319 sends in these periods on A and 63,640 on B. The [dense burst table](evidence/adaptive-2026-12-15/windows-udp-recovery.csv) shows 73 versus 34 groups of 256–263 datagrams sent in at most 11 ms between pauses. Unequal exposure limits the comparison. The ten missing B datagrams were consecutive IPv6 IDs 240846–240855 at 58.801–58.802 s, about 497 ms after the preceding pause. Enlarging the downstream queue cannot restore datagrams absent at the earlier counter.

In some five-second windows a worker accumulated [process cycles](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryprocesscycletime) without a CPU time increment. The table counts a window as incomplete if **either** worker showed that anomaly. The [Microsoft guidance on clock cycles](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-querythreadcycletime) precludes inferring execution time from a fixed CPU frequency. Server 2022 has no fully observed adaptive trial. On Server 2025, the three adaptive trials with both counters advancing throughout show 36/36 windows above 50%. The 102.5% peak at 5–10 s comprises 2.797 s Xray and 2.328 s tun2socks over five wall seconds. It precedes the loss by almost 49 s. Control CPU also ran high. Per-message cycles differ far less than raw CPU percentages. These runners cannot establish a CPU improvement, a regression from the buffer alone or a universal platform cost.

In the separate [Windows TCP test](https://github.com/XIIIFOX/flutter_vless/actions/runs/49613538505), Vision, WebSocket and XHTTP verified 600/600 exchanges each, across three waves per transport. Reported peak CPU was 22.81% and peak RSS 95.16 MiB including the runtime probe. This workload has no simultaneous cycle cross-check and does not deliberately reuse a source port. Windows uses a different tun2socks revision. Neither this run nor the Android fix qualifies Windows rapid tuple reuse.

## iPhone 13 Pro Max, real Network Extension

The wired device ran iOS 27.2.1. A signed Release build of Example 154 started the installed [NEPacketTunnelProvider](https://developer.apple.com/documentation/networkextension/nepackettunnelprovider). The test used the pre-existing dedicated disabled test profile, one /32 destination and an on-device peer. No WAN, radio path or external video service was measured. The sender and verifier ran in the application. CPU and physical footprint below come from the separate extension process, including Xray, HEV and the provider. Each load retained a single PID and generation, and the tunnel disconnected after each trial. The device was left running ordinary Release 155 with no active test provider. No uninstall was needed.

The [fixture](../../tool/fixtures/ios-owned-profile-154-udp-delta.patch) uses the verified published iOS Xray 26.11.9-r2 and Tun2SocksKit 5.15.0. The dependency selection in the isolated build was explicit. This does not establish the version resolved by a clean checkout of another branch. CPU is elapsed process CPU divided by elapsed wall time. The table shows mean and maximum of forwarding windows, about five seconds each, from the [sample series](evidence/adaptive-2026-12-15/iphone-network-extension.json). The [CSV](evidence/adaptive-2026-12-15/iphone-network-extension.csv) also gives the entire process sampling period, full windows inside payload delivery, the first ten such windows, tail and load-only throughput. An interval crossing a readiness transition does not count as a forwarding interval.

| Published iOS runtime | Verified | Mbit/s to last payload / through end | CPU mean / max | ≥50% | Peak footprint MiB | Max application gap ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| TCP Vision TLS | 900 MiB | 41.942 / 41.481 | 21.56 / 22.44% | 0/35 | 13.69 | 34.12 |
| TCP WebSocket TLS | 900 MiB | 41.942 / 41.709 | 33.68 / 34.88% | 0/35 | 13.91 | 31.85 |
| TCP XHTTP H2 TLS | 900 MiB | 41.936 / 41.474 | 30.88 / 32.45% | 0/35 | 14.22 | 34.02 |
| UDP WebSocket TLS | 300 MiB | 41.943 / 41.943 | 82.27 / 84.27% | 11/11 | 14.20 | 17.59 |

Each TCP stream took about 180 seconds plus 1.00–2.00 s for EOF. A 50 MiB smoke test is separate. UDP used 4,096 × 1,280-byte datagrams per second in groups of eight over 60 seconds. It had a separate two-second drain for late packets. The client verified all 245,760 packets without corruption, duplication or reordering. No forwarding interval had zero inbound bytes. These runs do not establish hour-long stability.

For the first ten full five-second windows the WebSocket TCP and UDP CPU means were 33.82% and 83.02%. The measured HEV rates in both directions were 5,273 and 4,096 packets/s respectively. Transport, write sizes, packet processing and wakeup frequency matter. The counts alone cannot attribute the gap to HEV, GC or Xray.

### Go settings, independent diagnostic build

The [policy overlay](../../tool/fixtures/ios-owned-profile-154-go-delta.patch) runs the same UDP workload on a diagnostic rebuild from [the release producer](https://github.com/XIIIFOX/flutter_vless/tree/369900f8f02dfcf28a0e7bec67778673638c6387) with Go 1.27.3. The extension reported the actual GOMAXPROCS, GOGC and 30 MiB memory limit both before and after each load. Each row transferred 300 MiB at 41.94 Mbit/s. Combined with the published run, 1,720,320/1,720,320 UDP datagrams were verified.

| Order | GOMAXPROCS / GOGC | Forwarding CPU mean / peak | ≥50% | GC cycles | Allocated MiB | Peak footprint MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 6 / 10 | 81.30 / 83.99% | 11/11 | 196 | 160.53 | 14.66 |
| 2 | 1 / 10 | 71.70 / 73.32% | 11/11 | 165 | 159.10 | 13.33 |
| 3 | 1 / 50 | 60.78 / 73.62% | 9/11 | 150 | 159.06 | 13.63 |
| 4 | 1 / 50 | 72.17 / 73.58% | 11/11 | 148 | 159.01 | 13.66 |
| 5 | 1 / 10 | 63.62 / 73.52% | 8/11 | 165 | 159.08 | 13.78 |
| 6 | 6 / 10 | 48.13 / 82.08% | 5/11 | 195 | 160.00 | 14.85 |

Allocations are cumulative between [runtime readings](https://pkg.go.dev/runtime/metrics), including setup and drain. No GC limiter event appeared. Fewer collections did not reliably lower peak CPU below 50%. The two default runs had almost the same GC counts and very different average CPU. This is insufficient to identify GC as the cause. Keep mobile defaults. The next measurement should separate HEV thread CPU from provider CPU and compare the same UDP sender with and without the outer WebSocket path. [Apple's CPU Profiler guidance](https://developer.apple.com/videos/play/wwdc2025/308/) is relevant when comparing cores at varying frequencies.

Four early setup failures appear in the JSON. One smoke test tried to decode an unused LAN input. Two UDP launches observed an inactive foreground scene. One diagnostic launch requested Go metrics immediately upon NE connection, before a valid readiness sample. The loopback fixture now uses the existing disabled test manager, waits for an active scene and bounds the pre-load metrics check within the startup deadline. No traffic timeout was extended. To rebuild in a disposable copy, apply the 142, 146-delta and 154-udp-delta patches in that order. Enable `FLUTTER_VLESS_IOS_RESOURCE_DIAGNOSTICS`, `FLUTTER_VLESS_IOS_OWNED_PERF_RUNNER` and `FLUTTER_VLESS_IOS_LOOPBACK_FIXTURE`. For the policy comparison only, apply 154-go-delta, add `FLUTTER_VLESS_IOS_UDP_GO_AB` and use the diagnostic SDK generated by the [device build helper](../../tool/build_ios_udp_device.sh). A signed development profile and a dedicated owned VPN manager are required.
