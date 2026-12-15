# Cross-platform CPU and delivery checks, 15 December 2026

The [follow-up investigation](adaptive-queues-and-device-delivery.md) reproduces rapid TCP port reuse on Android, tests a bounded UDP queue on two Windows runners and measures the installed iPhone VPN extension.

These experiments use the test branch `fr/macos-connected-progress-cpu`. All production packages and platform defaults are unchanged. The earlier [Mac and cross-platform investigation](macos-spike-and-protocols.md) contains the Intel, Apple Silicon, simulator and desktop baseline. The [run manifest](evidence/device-ab-2026-12-15/manifest.json) identifies commits, conclusions and artifact digests.

The release target is below 50% of one logical CPU in every measured load interval, at the same offered rate and exact delivery. Nominal 5 MiB/s is 41.94304 Mbit/s. A successful transfer can still fail CPU, sampler coverage or progress. A missing sample stays missing. The following tables use MiB and percentages of one logical CPU. Peak values are maxima of the sampled intervals, generally about five seconds. Faster spikes can escape those windows. RSS, iOS physical footprint and Go runtime memory cover different allocations.

**Decision.** The combined CPU and delivery target remains open. Ten of 23 Actions runs passed. The other 13 include controls that reproduced failures, incomplete observations and unsuccessful candidates. All four Windows UDP comparisons failed at least one required gate. These counts describe the selected experiments and cannot estimate incident rates.

| Platform | Strongest positive result | Remaining issue |
| --- | --- | --- |
| iPhone 13 Pro Max | All 3,686,400 accepted UDP messages verified | The published workers and residual app work averaged 59.48% adjusted CPU. Every tested policy exceeded 50% in at least one window. |
| Android API 35 | The ten-minute XHTTP run verified 3,000 MiB with a 43.36% peak | Reconnect comparisons reached 62.48%. The separate short-connection matrix had 57 timeouts in 8,400 attempts. |
| Windows Server 2022 | In two matched Wintun comparisons the modified receive buffer reduced total UDP losses from 787 to five in 1,966,080 sends per arm | The five missing IDs were upstream of the calibrated counter. CPU time accounting was incomplete. |

## Physical iPhone 13 Pro Max

A separately signed arm64 test app used a private datagram socket pair, HEV from Tun2SocksKit 5.15.0 and Xray iOS 26.11.9-r2. The real device ran iOS 27.2.1. The test only reached its own loopback server and needed no system tunnel or VPN profile. It exercises the published device libraries on real hardware. A system Network Extension, radio, external server, internet path and real video player remain outside this measurement. The test app was removed after testing. Example 1.1.8 (139) was present before and after.

Each launch sent a setup request, then 245,760 UDP/IPv4 messages of 1,280 bytes in groups of eight over 60 seconds with the existing recovery policy. The client verified sequence, integrity and the two-second observation tail. The setup RTT measures the request after Xray startup. The foreground rule uses the [UIKit scene life cycle](https://developer.apple.com/documentation/technotes/tn3187-migrating-to-the-uikit-scene-based-life-cycle). Launch 14 became inactive during the observation tail at 61.56 seconds. It delivered all packets and was excluded from every aggregate. Launch 15 repeated the policy.

The [per-launch CSV](evidence/device-ab-2026-12-15/iphone.csv) includes process CPU, client- and sender-adjusted CPU, HEV, setup RTT, RSS, footprint and latency. The [numeric receipts](evidence/device-ab-2026-12-15/iphone.jsonl) include the five-second windows, intermediate Xray counts and diagnostic Go readings. Adjusted CPU equals process CPU minus sender and client thread CPU. It includes HEV, Xray, UI and any other remaining work. Each group below reports the arithmetic mean of per-launch adjusted CPU and the maximum over its individual windows.

| Binary and Go policy | Trials | CPU mean / max | Windows ≥50% | Peak RSS / footprint | Max gap ms | Worst p99 ms | GC cycles per run |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| Published | 1–4 | 59.48 / 68.58 | 40/48 | 56.27 / 19.10 | 48.11 | 1.44 | unavailable |
| Diagnostic, default 6, GC 10 | 5, 10, 16 | 53.05 / 68.80 | 25/36 | 56.47 / 18.83 | 64.30 | 1.34 | 214, 216, 213 |
| Diagnostic, 1, GC 10 | 6, 9 | 50.89 / 58.65 | 20/24 | 53.38 / 17.64 | 129.50 | 3.56 | 180, 180 |
| Diagnostic, 2, GC 10 | 7, 8 | 55.50 / 68.16 | 18/24 | 54.23 / 17.89 | 19.62 | 1.58 | 187, 187 |
| Diagnostic, default 6, GC 50 | 11, 15 | 60.51 / 73.70 | 19/24 | 55.67 / 18.41 | 25.33 | 1.05 | 213, 213 |
| Diagnostic, 1, GC 50 | 12, 13 | 40.14 / 58.97 | 13/24 | 53.64 / 17.72 | 17.43 | 1.50 | 182, 179 |

The [latency calculation](../../tool/fixtures/intel_attribution/udp_video.swift#L319) uses the first message of each group for p99 (30,720 samples per launch), timed from group start to verification. Maximum receive gap uses all successful verifications.

The delivery flag in each receipt is independent of the CPU findings in its issues list. All 15 accepted launches exceeded the CPU target in at least one window, with 135 of 180 windows at or above 50%. Together they delivered 3,686,400 of 3,686,400 messages. The two Xray counters reconciled with the payloads and verified IDs. No duplicates, corruption or out-of-order receipts occurred. Published launches 1 through 4 individually averaged 45.08%, 63.09%, 65.19% and 64.57% adjusted CPU. Their whole-process mean was 94.79%. A previous first-launch simulator loss did not reproduce across these device launches. This short test cannot rule out failures over an hour.

The diagnostic binary was rebuilt from [the release producer](https://github.com/XIIIFOX/flutter_vless/tree/369900f8f02dfcf28a0e7bec67778673638c6387) with Go 1.27.3. It reads [Go runtime metrics](https://pkg.go.dev/runtime/metrics) at the start and end of each interval. All diagnostic snapshots confirmed the requested GOMAXPROCS and GOGC values and the original 30 MiB soft limit. The GC CPU classes are internal estimates and cannot be subtracted from process CPU. The GC limiter never advanced during these runs. Moving GOGC from 10 to 50 at the default parallelism still gave 213 collections per minute. In runs 5 and 11 the live heaps after the first five seconds were about 1.71 MiB and the goals only moved from 2.71 to 2.78 MiB. The [Go GC guide](https://go.dev/doc/gc-guide) explains why the heap goal and allocation rate matter.

Across all 91 GOGC 10 snapshots the heap goal exceeded live bytes by exactly 1 MiB. With GOGC 50 the largest difference in 52 snapshots was 1.079 MiB. These results are consistent with the [minimum sweep distance](https://github.com/golang/go/blob/go1.27.3/src/runtime/mgc.go#L144-L147) and [trigger calculation](https://github.com/golang/go/blob/go1.27.3/src/runtime/mgcpacer.go#L1192-L1197) in Go 1.27.3. Cumulative allocation during each minute ranged from 169.86 to 171.72 MiB, while Go runtime memory reached 11.002 MiB at the sampled points.

A single Go execution slot reduced the peak measured in this sample but still exceeded the target. Runs 12 and 13 differed sharply at identical settings (22.28% and 58.00%). Between these two launches, the sender and client combined rose from 15.96% to 39.16% CPU and HEV rose from 6.58% to 16.88%. The mean of 40.14% describes just these two observations. Their setup RTTs were 18.74 and 19.16 ms, versus 2.17–4.64 ms in the other accepted runs. Every diagnostic thermal reading was nominal and Low Power Mode was off. The specific CPU cluster, frequency and cause of the variation are undetermined. [Apple's WWDC25 CPU Profiler guidance](https://developer.apple.com/videos/play/wwdc2025/308/) describes cycle-weighted profiling on asymmetric CPUs. The data do not establish a GC storm or thermal throttling. The 129.50 ms receive gap in trial 6 occurred with a maximum sender gap of only 7.31 ms. Its exact location on the receiving path remains unknown. Retain the mobile settings.

### Reproducing the iPhone run

Place the extracted XRay and HevSocks5Tunnel XCFrameworks in a new directory. The Xray ZIP SHA-256 is `21c204b77d1315a73137c273edcfc13c0fe77c20c825907280dbabba50d5fb0f`. The HEV ZIP SHA-256 is `ef446c24256f64f096606376d28a5835e1c168d62c8599887958e63027326e1e`. The [build script](../../tool/build_ios_udp_device.sh) also checks the actual arm64 libraries. The diagnostic build requires the producer commit in the local Git history.

```sh
bash tool/build_ios_udp_device.sh stock <input-directory>
bash tool/build_ios_udp_device.sh diagnostic <input-directory>
python3 -B tool/test_ios_udp_device.py
python3 -B tool/fixtures/ios_udp_device.py analyze <trial.log>
```

Sign the isolated app locally for the authorized device. Each launch uses a new `--fv-udp=trialN` argument. The diagnostic app also requires `--policy=stock`, `p1`, `p2`, `gc50` or `p1gc50`. Copy the app's `Documents/trialN.log` after completion. Analysis writes the JSON before returning a failing CPU gate. Keep signing materials and device inventories outside Git.

## Android API 35 on Actions

An x86_64 Pixel 6 emulator ran the real Android VPN service and published `26.11.9-protect2` workers pinned to consumer `f5ed9874`. An owned peer supplied one 900 MiB stream per trial. Each protocol used one emulator in 1500/4000/4000/1500 order with a new connection per phase. The test only changes the inner [VPN interface MTU](https://developer.android.com/reference/android/net/VpnService.Builder#setMtu(int)) and matching tun2socks input. It verifies the [actual interface MTU](https://developer.android.com/reference/java/net/NetworkInterface#getMTU()), interface generation and worker identity. CPU and summed RSS include the service daemon, Xray and tun2socks. The application and fixture peer run separately.

The [per-trial CSV](evidence/device-ab-2026-12-15/android-mtu.csv) keeps request-to-verification and full-operation speed, missing CPU coverage, packet size, RSS and progress. CPU is weighted by elapsed time. The maximum includes full-operation windows. When a worker observation is missing, neither adjacent interval is counted or bridged.

### Original Series

| Transport | 1500, first | 4000, second | 4000, third | 1500, fourth | Longest 1 MiB read and check |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Vision](https://github.com/XIIIFOX/flutter_vless/actions/runs/49568946782) | 34.09 / 36.76 | 32.99 / 34.78 | 32.78 / 34.97 | 33.92 / 36.76 | 316 ms |
| [WebSocket TLS](https://github.com/XIIIFOX/flutter_vless/actions/runs/49568936737) | 31.94 / 34.94 | 32.19 / 34.22 | 31.94 / 34.47 | 33.60 / 35.42 | 1,780 ms |
| [XHTTP H2 TLS](https://github.com/XIIIFOX/flutter_vless/actions/runs/49568956600) | 33.12 / 34.77 | 29.50 / 31.87 | 39.66 / 60.40 | 39.26 / 56.34 | 416 ms |

The cells show mean / peak CPU. The three jobs failed their original gates. All 12 phases verified 900 MiB each. The [Vision](evidence/device-ab-2026-12-15/mtu-49568946782.json), [WebSocket](evidence/device-ab-2026-12-15/mtu-49568936737.json) and [XHTTP](evidence/device-ab-2026-12-15/mtu-49568956600.json) replays preserve the missing observations and distinguish historical estimates from new timestamps.

* The original speed gate used full time through EOF and final checks. In Vision roughly 1.88 s elapsed after the last verified block. Logcat shows 169.981–170.036 s for the last 850 MiB across the three transports. These wall-clock checkpoints can estimate throughput. They do not prove precise body or EOF timing.
* Vision saw about 3% lower mean CPU in both comparisons. Tun2socks CPU fell by approximately 9%, while Xray CPU increased by approximately 8%. Reducing the number of TUN packets has a limited effect on the rest of the path.
* WebSocket phase 3 had one 1,780 ms block despite zero TUN errors and drops. Its original receipt lacks the offset of the slowest read. An emulator stall, client scheduling or a temporary delivery delay could all fit the data.
* XHTTP phase 3 lost a CPU sample 35.263 s into the request. The peak occurred in a separate, complete interval from 160.963 to 166.493 s, with 39.42% tun2socks, 20.80% Xray and 0.18% daemon. Seven of 30 usable intervals reached 50%. Four of 32 did so at MTU 1500 in phase 4. In both of these later phases the summed RSS rose above 220 MiB. An MTU change alone cannot account for this pattern.

### Timing repeat

The [revised test](../../tool/fixtures/android_mtu_ab.py) uses [Android monotonic elapsed time](https://developer.android.com/reference/android/os/SystemClock#elapsedRealtime()) at request start, body start, final verified payload and EOF. It records the largest 1 MiB block duration with offset, largest gap between positive application reads and the time inside the corresponding read call. It rejects a one-second pause, insufficient coverage, TUN errors or drops, CPU at or above 50%, or payload and request-to-verification rates below 99% of target. Full-operation speed stays visible as a separate measurement. No earlier failing run is reclassified as a pass.

| Transport | 1500, first | 4000, second | 4000, third | 1500, fourth | Body Mbit/s | EOF wait ms | Longest read gap ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Vision](https://github.com/XIIIFOX/flutter_vless/actions/runs/49574625645) | 15.32 / 17.14 | 15.22 / 16.92 | 15.10 / 16.92 | 15.82 / 17.11 | 41.936–41.938 | 1,929–1,938 | 178 |
| [WebSocket TLS](https://github.com/XIIIFOX/flutter_vless/actions/runs/49574611985) | 33.26 / 34.59 | 33.32 / 34.98 | 33.48 / 35.80 | 33.85 / 36.81 | 41.922–41.925 | 961–964 | 148 |
| [XHTTP H2 TLS](https://github.com/XIIIFOX/flutter_vless/actions/runs/49574648633) | 32.79 / 34.78 | 30.21 / 33.14 | 35.48 / 62.10 | 36.93 / 62.48 | 41.920–41.922 | 1,868–1,875 | 174 |

All 12 transfers verified 900 MiB each and had sufficient CPU and TUN coverage. The [Vision repeat](evidence/device-ab-2026-12-15/mtu-49574625645.json) ran at a different absolute CPU level, underscoring the need for comparisons on the same runner. The [WebSocket repeat](evidence/device-ab-2026-12-15/mtu-49574611985.json) took at most 465 ms per MiB. The [XHTTP repeat](evidence/device-ab-2026-12-15/mtu-49574648633.json) failed solely on CPU. It confirmed both the late peaks and a long EOF wait after the final verified block.

In the [XHTTP time series](evidence/device-ab-2026-12-15/android-xhttp-windows.csv), anonymous tun2socks RSS peaked at 8.38, 8.38, 41.37 and 45.00 MiB across the four repeat phases. In phase 3, the two intervals with CPU ≥50% and complete adjacent TUN readings had a median TX rate of 179.4 KiB/s versus 35.5 KiB/s in the 26 measured intervals below 40%. RX rose from 1,795 to 3,117 packets/s and TX from 696 to 2,003 packets/s. Missing TUN endpoints are left blank. The counters span all traffic at this interface, so the application responsible for the extra packets is unknown. Higher memory during a three-minute phase does not establish a leak.

### One continuous XHTTP connection

The [ten-minute XHTTP diagnostic](https://github.com/XIIIFOX/flutter_vless/actions/runs/49579278899) enabled tun2socks GC logging and sampled its memory maps. It verified 3,000 MiB in 602.544 s, averaging 41.766 Mbit/s through close. The 59 intervals between consecutive 50 MiB logcat checkpoints took 9.875–10.078 s each. The last 2,950 MiB averaged 41.941 Mbit/s on that clock. The completion log followed the last checkpoint by 1.834 s. These checkpoints cannot establish a per-MiB latency bound.

The [time series and GC counts](evidence/device-ab-2026-12-15/android-xhttp-600s.json) include all 111 complete CPU windows across 600.21 s of the request. Mean CPU was 38.82%, peak 43.36%, peak RSS 183.28 MiB. Excluding the last interval that includes part of the close gives 38.93% and the same peak. The first 2.184 s and final 0.150 s lack a complete interval. No TUN errors or drops were recorded. During 120.104 s of connected idle, the 21 complete intervals covered 110.37 s at 0.48% mean and 1.52% peak CPU.

Tun2socks recorded 83 [Go collections](https://pkg.go.dev/runtime#hdr-Environment_Variables) during the request and one in idle. The reported live heap was 1–3 MiB. The two stop-the-world phases summed to 49.993 ms over the loaded run, with a longest single pause of 7.2 ms. No GC event was logged in the highest CPU interval at 45.504–50.924 s. This covers tun2socks alone. The single sustained connection did not reproduce the late peaks observed when reconnecting consecutive streams on one emulator.

### XHTTP with and without other apps

The [scope comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/49580988234) held the emulator, installed test APK, published workers, MTU 1500 and peer constant. The first two connections warmed the emulator with all apps eligible. The next three alternated the [Android VPN application list](https://developer.android.com/develop/connectivity/vpn#per-app-vpn). An instrumented service in a disposable build reported the requested policy after establishing the interface. It did not trace the UID of each packet.

| Connection | Eligible apps | CPU mean / peak | Peak RSS MiB | Peak anonymous tun2socks MiB | Payload Mbit/s | Longest read gap ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | All | 43.73 / 47.98 | 182.47 | 11.50 | 41.911 | 186 |
| 2 | All | 45.58 / 47.85 | 180.57 | 9.75 | 41.895 | 289 |
| 3 | Test app | 41.90 / 49.35 | 181.88 | 10.38 | 41.909 | 262 |
| 4 | All | 45.38 / 48.26 | 181.07 | 10.38 | 41.912 | 172 |
| 5 | Test app | 45.85 / 48.81 | 179.36 | 9.38 | 41.915 | 201 |

All five [phases](evidence/device-ab-2026-12-15/android-xhttp-scope.csv) verified 900 MiB each. The [detailed results](evidence/device-ab-2026-12-15/android-xhttp-scope.json) contain 160 complete payload intervals, no missing observations and zero TUN errors and drops. Reading and checking a MiB took at most 487 ms. Waiting for EOF added 1,763–1,844 ms.

Neither the high traffic episode nor the anonymous memory growth from the previous two runs recurred, even with all apps included. Restricting eligibility produced the highest observed peak in this comparison, just 0.65 percentage point below 50%. There is no reliable CPU benefit from excluding apps. Keep the existing VPN coverage. The source of the earlier extra TUN packets remains open.

### Android UDP and packet sizes

The [first API 35 trial](https://github.com/XIIIFOX/flutter_vless/actions/runs/49573451048) sent 1,280-byte UDP/IPv6 payloads over the VPN at 4,096/s. Its boundary exchanges completed, but the [original failure receipt](evidence/device-ab-2026-12-15/android-udp-49573451048.json) lacks a final interface check because the delivery assertion fired first. Sender and receiver cumulative counts were equal through 59.7 s. All 229 missing messages remained missing after the drain. The exact lost IDs were unavailable in this version.

The [paired repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49577768542) retained the original failure, verified cleanup independently and then ran a second clean install on the same emulator. Each TUN passed eight requests and responses at 1,280 bytes and eight at its exact unfragmented IPv6 payload boundary (1,452 or 3,952 bytes). The [paired receipts](evidence/device-ab-2026-12-15/android-udp-49577768542.json) include start and end interface identity, byte and packet deltas, missing ranges, CPU intervals and memory.

| Trial | Received / 245,760 | Lost | Mbit/s | Mean / peak CPU | Peak RSS MiB | Longest gap ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Initial 4000 | 245,531 | 229 | 41.85 | 21.15 / 22.54 | 179.15 | 31.56 |
| Paired 1500 | 245,753 | 7 | 41.94 | 18.19 / 18.98 | 181.60 | 15.78 |
| Paired 4000 | 245,760 | 0 | 41.94 | 18.17 / 18.67 | 178.90 | 17.40 |

The seven missing IDs (7,449–7,455) occurred around 1.82 s of nominal offered load. Loss occurred at different times with both MTUs. There is no demonstrated reliability advantage for either one. The test covers a controlled local path. It does not establish production path MTU behavior across cellular and Wi-Fi networks.

The separate [ARM64 emulator microbenchmark](../../tool/fixtures/android_udp_copy/README.md) compared the [pinned tun2socks reader](https://github.com/xjasonlyu/tun2socks/blob/57550350c847c469aaa26a4748f4e51b6629ee7b/proxy/socks5.go#L159-L188) with one change to the input length passed to the UDP decoder. For IPv6 at 1,280 bytes the median fell from 797.70 to 58.99 ns per operation. The predicted difference is only about 3 ms of CPU time per second at this rate. The test omits the OS, network and service costs. This UDP code path does not address the XHTTP TCP spike.

## Windows Server 2022 on Actions

Each comparison uses one runner, Wintun and an isolated UDP source. The 60-second test sends 245,760 payloads of 1,280 bytes per trial at 4,096/s. IPv4 and IPv6 each run in ABBA order. Each arm totals 983,040 datagrams, with no changes to the original catch-up policy. The [trial table](evidence/device-ab-2026-12-15/windows-udp.csv) retains raw CPU, zero-tick flags, cycles, peak summed worker RSS, speed, delay and loss. Process CPU and cycles refer to Xray and tun2socks. The sender, verifier and OS are outside those process totals.

Across the comparisons, some intervals returned unchanged process times despite positive cycle counts in both workers. Per [Microsoft's QueryProcessCycleTime guidance](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryprocesscycletime), we compare cycles directly and never convert them to CPU seconds. The raw percentages cannot certify a sub-50% peak in those trials. Compare paired arms on one host only.

| Experiment | Arm | Cycles per verified message | Lost before / after Xray counter | Received Mbit/s minimum | Peak RSS MiB | Max gap ms | Windows with zero CPU in ≥1 worker |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Published workers](https://github.com/XIIIFOX/flutter_vless/actions/runs/49568966683) | Default | 116,885 | 21 / 297 | 41.92 | 68.79 | 180.34 | 17/48 |
| Same | GOMAXPROCS=1 | 80,476 | 58 / 185 | 41.92 | 64.27 | 174.84 | 21/48 |
| [Rebuilt tun2socks](https://github.com/XIIIFOX/flutter_vless/actions/runs/49572348737) | Original copy | 84,645 | 178 / 291 | 41.89 | 68.02 | 147.84 | 20/48 |
| Same | Copy only received bytes | 79,836 | 68 / 409 | 41.91 | 67.53 | 170.25 | 21/48 |

The calibrated Xray `udp-origin` counter is an aggregate boundary. The count difference does not identify which socket or queue dropped an individual ID. In these two jobs all missing IDs were sent within 100 ms of sender resumption. Such clustering is consistent with a recovery burst overflowing a queue. It does not prove a runner-only cause. [Microsoft's packet loss diagnostics](https://learn.microsoft.com/en-us/troubleshoot/windows-client/networking/diagnose-packet-loss) distinguish component-level drops from end-to-end symptoms.

* [Published worker receipts](evidence/device-ab-2026-12-15/windows-49568966683.json) show a 31.15% reduction in cycles per verified message, with both workers inheriting the requested environment. The effective internal value was not queried. [Go's scheduler documentation](https://go.dev/blog/container-aware-gomaxprocs) explains what the setting controls. The default lost 318 of 31,225 packets sent within the resumption windows and the single-slot arm lost 243 of 22,968 (1.02% and 1.06%). The p99 measured on the first message in each group increased from 0.295–0.443 ms to 0.744–0.843 ms. The smaller total loss is inconclusive.
* [Copy receipts](evidence/device-ab-2026-12-15/windows-49572348737.json) use two matched builds from [the same source revision](https://github.com/xjasonlyu/tun2socks/blob/4127937ea7c450a5230b273f406c9410acec2be7/proxy/socks5.go#L159-L177) with Go 1.23.1, published Xray and Wintun. The rebuilt control hash differs from the release executable. The only experimental source edit restricted the SOCKS decoder to the bytes read. Tun2socks cycles per verified packet fell from 40,784 to 35,364. Combined cycles fell by 5.68%. Losses were 469 and 477. This is a CPU improvement candidate with no demonstrated reliability gain.


### Receive queue experiment

The [Windows-only fixture](../../tool/windows/udp_receive_fixture_windows.go.in) requests 512 KiB on one UDP socket in tun2socks that receives from the local SOCKS proxy. The experiment uses matching builds from the pinned source, keeping the original decoder in both arms. The unmodified control has a different hash from the published executable. Each modified process examines the socket through [Winsock getsockopt](https://learn.microsoft.com/en-us/windows/win32/api/winsock2/nf-winsock2-getsockopt) before and after the request. The control has no readback hook.

| Actions run | Receive queue | Lost before / after Xray counter | Sent in recovery windows | Cycles / delivered | Minimum Mbit/s | Peak summed RSS MiB | Max gap ms | Windows with ≥1 zero tick count |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [First](https://github.com/XIIIFOX/flutter_vless/actions/runs/49577751957) | Default | 8 / 330 | 32,712 | 84,383 | 41.92 | 69.80 | 152.23 | 17/48 |
| Same | 512 KiB | 0 / 0 | 27,636 | 80,472 | 41.94 | 67.87 | 154.61 | 16/48 |
| [Repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49581682703/attempts/2) | Default | 0 / 449 | 29,286 | 118,725 | 41.89 | 67.86 | 178.65 | 7/48 |
| Same | 512 KiB | 5 / 0 | 33,748 | 118,082 | 41.94 | 66.27 | 186.25 | 7/48 |

The [first comparison](evidence/device-ab-2026-12-15/windows-49577751957.json) delivered all 983,040 messages at 512 KiB. The control lost 338 of 983,040. Both sets saw sender pauses of at least 100 ms, five in the control and seven at 512 KiB. The return from a send call is a user-space timestamp. It cannot locate a queue overflow.

The [recovery table](evidence/device-ab-2026-12-15/windows-udp-recovery.csv) tests a narrower explanation. For consecutive sender pauses of at least 10 ms, take the difference in the first packet IDs after each pause. The corresponding span starts at the first send return after the earlier pause and ends at the last send return before the later pause. This omits partial runs at the two ends of the trial. We inspected runs of 256–263 datagrams in at most 11 ms, based on groups of eight, a 32-group recovery limit and possible alignment within a group. This is an exploratory filter chosen after the first run. All 338 missing IDs in the first control were in six of 63 such bursts. The modified arm sustained 61 such bursts, but did not encounter any at or below 3.5 ms. Five bursts that fast accounted for 165 lost IDs in the control.

The [first attempt at the repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49581682703/attempts/1) stopped before Wintun load because required native privilege test output was incomplete. The next runner passed the same prerequisites. The [second comparison](evidence/device-ab-2026-12-15/windows-49581682703.json) observed nine sender pauses of at least 100 ms in each arm. Of 56 dense control bursts, two lasted at most 3.5 ms. The corresponding counts were 61 and one in the modified arm. The control lost 362 packets in dense bursts and 87 elsewhere. The modified arm lost five IPv6 IDs, 147,963–147,967, in one burst starting after a sender pause. Its calibrated counter was short by five and matched the final verified count.

All eight readbacks confirmed 128 → 512 KiB on the modified socket. For 1,966,080 sends per arm across the two comparisons, total loss fell from 787 to five. The aggregate deficit after the Xray counter fell from 779 to zero. Before that counter it changed from eight to five. The two arms had similar exposure to the 100 ms recovery windows, 61,998 and 61,384 sends, with different burst timings. These results support a downstream receive queue contribution. They do not identify the point of the remaining loss, establish zero loss or certify CPU headroom. In the repeat, the two modified IPv4 trials with complete CPU ticks peaked at 30.00% and 30.63%. Both modified IPv6 trials have gaps in CPU accounting.

A 256-message burst carries 320 KiB of payload alone. The larger queue can absorb more of such a burst while the reader is delayed. A 384 KiB increase per socket represents 48 MiB of extra configured capacity at 128 sockets and 375 MiB at 1,000. These figures describe capacity. Process RSS does not quantify the kernel allocation. Keep this setting experimental and check a bounded allocation strategy under concurrent flows before any distribution change.

## Short TCP connections

Each transport runs three bursts of 200 connections, ten per second for twenty seconds. Direct controls are excluded from VPN totals. Every successful connection verifies the request and reply bodies. The [series table](evidence/device-ab-2026-12-15/tcp-churn.csv) includes each phase, measured duration, mean and peak CPU, RSS and median socket lifetime. The Android churn workflow uses `b7ae98ff` and a tun2socks GC diagnostic overlay. Its process CPU covers daemon, Xray and tun2socks. The Windows churn results sum runtime_probe, Xray and tun2socks. Those jobs do not have the extra cycle co-measurement from the UDP comparison.

| Actions run | Verified / attempted | Peak reported CPU | Peak summed RSS MiB | Outcome |
| --- | ---: | ---: | ---: | --- |
| [Windows 1](https://github.com/XIIIFOX/flutter_vless/actions/runs/49568933240) | 1,800 / 1,800 | 19.06 | 95.87 | All three transports |
| [Windows 2](https://github.com/XIIIFOX/flutter_vless/actions/runs/49572338526) | 1,800 / 1,800 | 18.12 | 94.66 | All three |
| [Windows 3](https://github.com/XIIIFOX/flutter_vless/actions/runs/49577729357) | 1,800 / 1,800 | 15.00 | 92.86 | All three |
| [Android 1](https://github.com/XIIIFOX/flutter_vless/actions/runs/49568933282) | 1,800 / 1,800 | 14.37 | 172.74 | All three |
| [Android 2](https://github.com/XIIIFOX/flutter_vless/actions/runs/49573425402) | 1,800 / 1,800 | 13.64 | 171.48 | All three |
| [Android 3](https://github.com/XIIIFOX/flutter_vless/actions/runs/49574588113) | 1,180 / 1,200 | 13.86 | 171.57 | 20 WebSocket connect failures. XHTTP preflight lacked validated Wi-Fi. |
| [Android WebSocket timing](https://github.com/XIIIFOX/flutter_vless/actions/runs/49577507925) | 600 / 600 | 14.66 | 172.68 | Separate observed repeat |
| [Android 4](https://github.com/XIIIFOX/flutter_vless/actions/runs/49577729465) | 1,781 / 1,800 | 14.44 | 172.66 | 3 WebSocket and 16 XHTTP connect failures |
| [Android 5](https://github.com/XIIIFOX/flutter_vless/actions/runs/49580984481) | 1,782 / 1,800 | 13.50 | 173.21 | 11 Vision and 7 XHTTP connect failures |

In [Android 3](evidence/device-ab-2026-12-15/churn-49574588113.json) the failed WebSocket attempts started 10.201–17.200 s into burst one. The client timed out at [Socket.connect](https://developer.android.com/reference/java/net/Socket#connect(java.net.SocketAddress,int)) after approximately eight seconds, before TLS. The origin saw 180 handshakes for that phase. The next two bursts and the direct control passed. The other 51 attempts in the affected period established local TCP in 0–2 ms. CPU was moderate, so these selective timeouts do not look like a total VPN outage.

The [observed WebSocket repeat](evidence/device-ab-2026-12-15/android-ws-timing-49577507925.json) saw all 600 request and response handshakes on the controlled emulator path, with no retransmissions or observer drops. Its preflight also pins the guest Wi-Fi connection. This clean run cannot retroactively locate the losses. In [Android 4](evidence/device-ab-2026-12-15/churn-49577729465.json), three WebSocket attempts failed in burst one and 16 XHTTP attempts failed in burst two. Each failed at connect. XHTTP uses a reused outer stream so a one-to-one mapping of inner sockets to outer connections is invalid.

[Android 5](evidence/device-ab-2026-12-15/churn-49580984481.json) adds Vision in burst one and XHTTP in burst three. In the five standard Android jobs, VPN delivery was 2,989/3,000 for Vision, 2,977/3,000 for WebSocket and 2,377/2,400 for XHTTP. The 8,343/8,400 total counts only started test phases and excludes the additional WebSocket timing job. All 57 failures were eight-second connection timeouts. Direct checks on the same Android emulators passed 2,800/2,800. Windows delivered 5,400/5,400 VPN exchanges.

The [five affected bursts](evidence/device-ab-2026-12-15/android-connect-timeouts.json) overlap 154 other connections that began between the first and last failed starts in their burst and connected in 0–3 ms. The 57 timeouts lasted 8,000–8,009 ms. From the first failed start through the last timeout in each burst we found two tun2socks GC events in total, with pause pairs of 0.158 and 0.022 ms. No sampled TUN error or drop was recorded. The first affected burst lacks full TUN coverage. The recorded pauses in tun2socks were too short to explain an eight-second stall. There is no simultaneous trace of the Android TCP stack or all Xray threads for the failed IDs.

The [pinned tun2socks TCP path](https://github.com/xjasonlyu/tun2socks/blob/57550350c847c469aaa26a4748f4e51b6629ee7b/core/tcp.go#L61-L76) establishes the guest TCP endpoint before proxy dialing. The evidence points to the inner path between guest TCP, the VPN interface and tun2socks. It cannot identify the failing component without a matching failed guest trace. Preserve the eight-second deadline and the complete 200-ID requirement.

## What remains before changing defaults

* On iOS, measure a signed Network Extension under the same load with separate process accounting. Compare CPU cycles, wakeups and delivery over a longer period before selecting any Go policy.
* On Android, keep both the uninterrupted transfer and the reconnect series. A matching failed guest handshake trace across the three transports is the most useful next measurement. Compare the two sides of the local VPN path without changing underlay selection between controls. The decoder copy change only affects UDP.
* On Windows, stress multiple concurrent UDP flows, track system memory and measure CPU with reliable scheduling data. Retain the separate counters before and after the Xray boundary. Keep the original pacing, complete delivery criterion and CPU coverage checks.

The [manifest](evidence/device-ab-2026-12-15/manifest.json) covers 23 Actions runs and 39 verified test archives. Failing gates remain visible. Only the test branch contains these experiments. The production kernels, release metadata, user profiles and Mac VPN settings are unchanged.
