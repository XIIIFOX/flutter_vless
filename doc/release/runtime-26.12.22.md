# Xray 26.12.22 qualification

The [upstream release](https://github.com/XTLS/Xray-core/releases/tag/v26.12.22)
comes from `cb0b20ee851d7fd68a903756b0c6ae3cd6486349`. The four public
SDKs were built from [main at 05b40410](https://github.com/XIIIFOX/flutter_vless/pull/32)
and the ordinary Example consumes them in [main at 4a3691ef](https://github.com/XIIIFOX/flutter_vless/pull/37).
The release provenance section links the platform manifests and consumer builds.

## Release measurements on 26 December 2026

All 17 full hours delivered the complete requested application payload.
**Intel #2 and #3 failed the continuity check** with gaps of 1.181 s
and 1.167 s. Both verified reconnects and stayed below 50% tunnel CPU.
The iPhone passed delivery but exceeded the 35% mean CPU review threshold.
The Failed column counts missing packets or failed requests. It does
not include timing violations. The macOS section records all attempts.
See [minute-by-minute CPU and memory](evidence/26.12.22/minutes.csv).
Each minute groups observations by the ending sample, using their actual
widths to weight CPU. Windows and macOS use the scheduled sample index
to avoid moving a boundary sample between minutes due to timer jitter.
Memory in this file is the median of each group. Use the same platform,
process scope and sampling period when comparing builds.

| Platform | Workload | CPU mean / p99 / max % | ≥50 / samples | Peak ~5 s % | MiB first → last / max | Mbit/s | Failed | Max ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Windows 2022 | [TCP proxy](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941852203) | 2.02 / 7.81 / 13.84 | 0 / 3600 | 5.62 | 25.20 → 16.10 / 26.59 | 41.9300 | 0 | 63.00 |
| Windows 2022 | [TCP vpn](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941852203) | 7.39 / 18.45 / 26.56 | 0 / 3600 | 13.44 | 97.60 → 73.59 / 105.02 | 41.9300 | 0 | 78.00 |
| Windows 2025 | [TCP proxy](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941852203) | 0.97 / 6.15 / 9.23 | 0 / 3600 | 3.44 | 26.74 → 15.94 / 29.04 | 41.9300 | 0 | 47.00 |
| Windows 2025 | [TCP vpn](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941852203) | 6.52 / 15.62 / 24.61 | 0 / 3600 | 12.46 | 100.89 → 75.16 / 105.60 | 41.9300 | 0 | 172.00 |
| Windows 2022 | [IPv6 UDP steady 2 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941859110) | 18.82 / 40.61 / 51.57 | 2 / 3600 | 34.69 | 83.41 → 44.14 / 85.98 | 41.9430 | 0 | 15.98 |
| Windows 2022 | [IPv6 UDP steady 8 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941859110) | 22.53 / 45.33 / 57.83 | 10 / 3600 | 43.44 | 83.25 → 45.16 / 85.03 | 41.9430 | 0 | 16.93 |
| Windows 2025 | [IPv6 UDP steady 2 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941859110) | 26.10 / 45.33 / 70.29 | 15 / 3600 | 41.88 | 88.39 → 48.69 / 91.27 | 41.9430 | 0 | 71.88 |
| Windows 2025 | [IPv6 UDP steady 8 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941859110) | 26.49 / 45.32 / 57.81 | 13 / 3600 | 39.37 | 87.67 → 47.10 / 89.56 | 41.9430 | 0 | 94.00 |
| Windows 2022 | [IPv6 UDP mixed 2 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941855779) | 13.73 / 31.24 / 45.32 | 0 / 3600 | 26.56 | 83.18 → 46.95 / 85.86 | 41.9430 | 0 | 226.09 |
| Windows 2022 | [IPv6 UDP mixed 8 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941855779) | 26.29 / 45.32 / 54.70 | 7 / 3600 | 38.75 | 83.57 → 47.36 / 91.56 | 41.9430 | 0 | 299.34 |
| Windows 2025 | [IPv6 UDP mixed 2 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941855779) | 21.09 / 39.06 / 65.42 | 2 / 3600 | 38.25 | 87.99 → 51.20 / 90.77 | 41.9430 | 0 | 341.25 |
| Windows 2025 | [IPv6 UDP mixed 8 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941855779) | 27.02 / 46.90 / 57.81 | 16 / 3600 | 40.94 | 88.16 → 48.30 / 96.17 | 41.9430 | 0 | 321.34 |
| Android 35 arm64 | [Release TCP + churn](evidence/26.12.22/android-hour.json) | 6.09 / 12.00 / 33.02 | 0 / 3575 | 20.63 | 49.75 → 65.75 / 65.75 | 41.9426 | 0 | 488.00 |
| iPhone 13 Pro Max | [WS/TLS UDP](evidence/26.12.22/ios-controls.csv) | 38.33 / 41.20 / 45.04 | 0 / 3511 | 42.17 | 14.47 → 16.20 / 17.41 | 41.9430 | 0 | 44.99 |
| macOS Intel #2 | [utun TCP](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956254294/job/160665297802) | 30.21 / 44.54 / 47.59 | 0 / 720 | 47.59 | 24.43 → 27.14 / 27.19 | 41.9427 | 0 | 1181.18 |
| macOS Intel #3 | [utun TCP](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956254294/job/160690252985) | 20.89 / 32.15 / 46.66 | 0 / 720 | 46.66 | 24.50 → 27.05 / 27.07 | 41.9428 | 0 | 1167.43 |
| macOS Apple Silicon | [utun TCP](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956254294/job/160639170553) | 12.13 / 17.15 / 17.68 | 0 / 720 | 17.68 | 34.20 → 35.78 / 35.88 | 41.9431 | 0 | 400.61 |

The [CSV](evidence/26.12.22/hours.csv) gives the measured duration, verified and requested bytes, scope and consumer for each row. CPU percentages refer to one logical core. For TCP on Windows the target is exactly 41.930 Mbit/s. Other tests use 5 MiB/s (41.94304 Mbit/s) before pacing and measurement overhead. These are controlled loads. No throughput ceiling or public Internet speed can be inferred.

- Max ms is the slowest TCP request on Windows, the largest UDP interarrival gap on Windows or iOS, the largest interval between verified 1 MiB blocks on Android, and the longest verified progress gap on macOS. A timed-out request or a missing UDP datagram counts as a failure.
- Windows memory is the combined working set of the tunnel workers, or Xray alone in SOCKS mode. Android uses Xray and tun2socks RSS. iOS uses the extension's physical footprint. macOS includes the entire test process, including the client and origin threads. First and last values use 60 samples on Windows, Android and iOS or 12 macOS samples. Android and iOS use medians, desktop rows use means.
- Windows, iOS and Android sample around once per second. The five-sample column uses sliding windows on those platforms. macOS samples consecutive five-second windows and cannot exclude shorter peaks. See the [acceptance criteria](performance-acceptance.md).

### Windows Server 2022 and 2025

The [TCP phases](evidence/26.12.22/windows-tcp.csv) cover 15 s idle, 3,600 s load, 300 s cool-down, 180 s repeat and 300 s final idle per job. Each hour verified 18,000 requests of 1,048,250 bytes. All four repeated loads also passed. After cool-down and the repeat, the final minute averaged 14.54–14.86 MiB RSS in SOCKS mode and 29.99–32.69 MiB in VPN mode. During each hour the highest sampled Xray Go allocation was at most 6.42 MiB. The cumulative pause delta between the first and last Go samples was at most 50.03 ms. These measurements show recovery in this test. They cannot exclude slower growth over multiple hours or allocations in the helper process.

All eight [IPv6 UDP runs](evidence/26.12.22/windows-udp.csv) used the same live Xray SHA-256 `b91586a41b30c025300482467aa252db980a0e85e1781a6de21f0140c8d1bfc5`. The Wintun pressure build was compared with the checked-in setup archive. The live helper SHA-256 was `751fe98cc544fb0db5501533240f376e4b0a38304ed195f7d78f3968a646a4a7`. The 2 and 8 MiB settings refer to the measurement receiver. Each run delivered 14,745,600 datagrams in order on one association with no corrupt, duplicate, unsent or missing packets, and no full receiver samples.

[65 of 28,800 one-second observations](evidence/26.12.22/windows-udp-peaks.csv) reached 50%. The 70.29% maximum on Server 2025 included 46.86% in tun2socks and 23.43% in Xray. Even at that peak the receiver verified 4,104 datagrams during the interval. Five-second peaks stayed at or below 43.44%. The counters do not determine the reason for the short peaks.

Each mixed test ran 120 auxiliary TCP and 120 UDP exchanges. The largest UDP gap in each trial overlapped a deliberate 2,100 ms TCP read hold. These gaps ranged from 226.09 to 341.25 ms. In the [previous 2022 mixed test with an 8 MiB receiver](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/windows-udp-native.md) 282,633 packets were missing and the maximum gap was 1,669.62 ms. The corresponding new test delivered every packet and measured 299.34 ms. Multiple components and hosts changed between these trials. The two results establish end-to-end behavior only.

The six consecutive [ten-minute groups](evidence/26.12.22/windows-udp-trends.csv)
contained 14, 10, 9, 11, 10 and 11 high samples across all eight hours.
Each high interval delivered 4,008–4,144 packets. The longest high streak
was under 2.1 s. Wintun reported no drops or errors. CPU fields are on
the one-core scale, including the user and system components. Cycle counts
are per verified datagram and include concurrent work in mixed runs.

The steady Server 2022 run with a 2 MiB receiver changed from 12.66% mean
CPU in minutes 1–10 to 22.71% in minutes 51–60. Both workers used more
cycles per packet. The 8 MiB run had a decrease followed by an increase.
The four Server 2025 runs had less than one percentage point between
the corresponding ten-minute means. These counters do not isolate host
scheduling from changes in the cost of processing packets.

### Android API 35, arm64 emulator

The clean APK was built from `b7ae91d5` with a separate Gradle cache. The installed Release 166 APK SHA-256 was `e3b74d8ce7953a88ecd89f9dab034f9e17019c52e3f80781c64cab17a5e87105`. The AAR digest was `f755dbe74097763381259ab5b6adcad45ba01ea32b4bd4c4ec45d83dc4eb6743`. The guest fetched the public manifest over HTTPS before testing. The initial AVD could not discover a DNS resolver. Only that AVD was restarted with an explicit resolver. The UI driver used Android accessibility to set and read back the generated profile because key-by-key input truncated it.

The four [connection checks](evidence/26.12.22/android-routes.csv) confirmed A twice, B twice, A/B alternation across eight round-robin requests and a separate main path. The transfer used VLESS over WebSocket and TLS to a controlled peer, with [36 waves](evidence/26.12.22/android-waves.csv) of 200 TCP exchanges in 20 s each. All 7,200 exchanges including 720 deliberate source-port reuses passed. Connect p99 was 8 ms, maximum 50 ms. The last response byte arrived within 459 ms, with a maximum of 1,458 ms including connection close. After 181 s idle another verified response took 342 ms to the last byte. The same worker processes survived.

| Android scope | Mean / p99 / max % | Intervals ≥50% | Peak five samples % |
| --- | ---: | ---: | ---: |
| Xray | 2.14 / 5.00 / 16.98 | 0 | 8.45 |
| tun2socks | 3.94 / 7.00 / 18.81 | 0 | 12.18 |
| Workers + daemon and exited children | 7.04 / 13.86 / 37.74 | 0 | 22.99 |
| Example UI process | 2.17 / 5.00 / 74.53 | 1 | 22.79 |

See the [minute summaries](evidence/26.12.22/android-minutes.csv) and [time series](evidence/26.12.22/android-samples.csv). The 1.06 s interval ending at 1,307.48 s contained the UI peak and the 33.02% combined worker peak. Five verified blocks arrived during that interval. A separate iOS build was running on the host. There is no stack trace to distinguish UI, guest scheduling or host contention. The worker RSS median was 63.25 MiB during minutes 10–20 and 65.75 MiB in the last minute, with 65.50 MiB at minute 40. Retest the isolated UI observation on physical hardware before extrapolating emulator CPU.

### iPhone 13 Pro Max, signed Release 166 extension

The ordinary Release and the diagnostic hosts used byte-identical signed `XrayTunnel.appex` content. The provider executable SHA-256 was `2f8b03233c22ce0924b49600e6e3ddee3c9302f5f8d7c9a54cd9654b34a829d7`. The first start progressed through connecting and disconnecting without reaching connected. The test cleaned up the disabled profile and restored Release. No payload trial started. A repeat with diagnostics enabled and the subsequent normal-profile controls worked. The cause of the initial failure remains unconfirmed.

The [controls](evidence/26.12.22/ios-controls.csv) used a peer on the phone and a dedicated VPN profile. Each one-minute UDP trial sent 245,760 packets at 4,096 packets/s, split over 1, 4 or 8 associations. All arrived intact without duplicates or reordering. With normal settings the respective mean / maximum CPU values were 37.82 / 43.08%, 35.96 / 42.24% and 37.34 / 43.03%. A short control cannot establish hour-long behavior with multiple associations.

Vision TLS, WebSocket TLS and XHTTP H2 each verified 50 MiB. Round-robin routing reached both Vision nodes, 50 MiB each. Last-byte timing ranged from 9.999 to 10.056 s. Waiting for EOF added 1.00–2.00 s per measured last response, so the complete request rate was lower than the body rate. The balancer row times the second response. This exercise covers the local data path and two-node selection. Public subscription endpoints and system split-routing rules were outside its scope.

The [hour](evidence/26.12.22/ios-hour/receipt.json) passed packet integrity and the user target of CPU below 50%. The [strict check](../../tool/fixtures/ios-udp-channel/check-hour.py) returned **CPU outside target** because the mean exceeded the separate 35% review threshold. It found no empty 100 ms receive windows. The 3,511 complete [intervals](evidence/26.12.22/ios-hour/intervals.csv) covered 3,599.369 s. User and system CPU averaged 13.51% and 24.82%. The peak ended at 246.051 s. Mean CPU in the first and last ten minutes was 38.85% and 38.46%. Thermal state was nominal throughout. RSS medians in the first and last 60 samples were 41.55 and 41.03 MiB. Physical footprint rose 1.73 MiB. See [memory windows](evidence/26.12.22/ios-hour/memory.csv).

The [prior hour on 165](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/ios-signed-hour-165.md) averaged 26.19%, with ten-minute windows ranging from 16.82% to 36.19%. In the [two hours](evidence/26.12.22/ios-comparison.csv), context switches averaged 8,301/s on 165 and 8,417/s on 166. Interrupt wakeups rose from 4,250/s to 5,087/s. This comparison alone cannot isolate a version effect.

To check the difference on the same day, the phone then ran [four more one-minute UDP trials](evidence/26.12.22/ios-paired.csv) in order 165 → 166 → 166 → 165. Mean CPU was 42.16%, 36.81%, 37.18% and 43.50%. The averages of the two trials per build were 42.83% and 36.99% respectively. Each verified 300 MiB with zero loss. The repeat did not reproduce a regression in the new build. It does not resolve the historical hour-to-hour variation or demonstrate a sustained mean below 35%. The device received the ordinary Release 166 without uninstalling the app. The final install location was verified and no test provider remained running.

### macOS on GitHub Actions

The [replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956254294)
checked VLESS/REALITY Vision over a dedicated utun on macOS 26.
The runner verified the published universal SDK, HEV and the production
Swift bridge. The probe excludes the client and origin threads from CPU.
Its RSS includes the test process. It did not install a signed system
extension. Absolute memory and CPU on an end user's Mac may differ.

- The [first Intel job](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956254294/job/160639170857)
  lost contact with GitHub about 48 minutes after the measurement step
  began. It returned no artifact. The available information cannot
  distinguish a runner fault from a failure during testing. The table
  excludes that attempt.
- [Intel #2](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956254294/job/160665297802)
  delivered all 18,000 MiB but **failed** the strict one-second continuity
  gate. At 113.15 s the gap between verified blocks reached 1,181.18 ms.
  The source scheduled block 8,957 about 5.80 ms before the previous
  block was verified, generated it 948.88 ms late and returned from send
  in 0.80 ms. Verification completed 238.10 ms after generation.
  The five-second window containing the gap sustained 42.20 Mbit/s at
  30.47% CPU. There were 23 progress gaps of at least 250 ms and one
  of at least 1 s. The peak CPU window ended earlier at 80 s. Live heap
  was 1.75 → 1.74 MiB and Go recorded 62 GC cycles. No independent control
  completed inside the one-second gap. These observations cannot establish
  why the producer ran late, or rule out a delay after it sent the data.
  The 10 s reconnect verified another 50 MiB.
- [Intel #3](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956254294/job/160690252985)
  also **failed** continuity. At 101.44 s a block arrived after a 1,167.43 ms
  gap. Generation was 1,061.55 ms late and verification followed 101.85 ms
  later. That window measured 27.81% CPU and 41.81 Mbit/s. A separate
  945.91 ms gap near minute 55 had just 37.42 ms source lateness and
  904.95 ms between generation and verification. The existing timestamps
  do not separate the proxy, bridge, kernel or scheduling costs within
  that interval. Live heap was 1.76 → 1.75 MiB with 62 GC cycles.
  The repeat confirms the timing risk even with a lower average CPU.
- [Apple Silicon](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956254294/job/160639170553)
  averaged 11.02% in the first ten minutes, rose to 14.03% in minutes
  41–50 and finished at 10.80% over the final ten minutes. Live Go heap
  was 1.71 MiB at minute one and 1.70 MiB at minute 60. The samples
  contained 20–21 goroutines and the hour included 60 GC cycles.
  The two gaps of at least 250 ms lasted 401 and 287 ms. Source generation
  was already 334 and 249 ms behind schedule respectively. The generated
  blocks took another 59 and 29 ms to reach verification. Both delays
  therefore started before the corresponding block entered the tunnel.

The [source loop](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/tool/fixtures/macos_native_tcp_utun_probe.swift#L1006-L1018)
paces one 64 KiB block every 12.5 ms. It waits until the deadline, builds
the numbered payload, timestamps it and writes to the socket. Source
lateness can include prior backpressure, wake-up delay and payload
preparation. It can overlap the previous block, so subtracting it from
the total gap would yield a misleading tunnel time. No production change
was made on this evidence. The [regression test](../../tool/test_macos_release_hour.py)
preserves the full gap and checks the one-second boundary on reconnect.

The [phase summary](evidence/26.12.22/macos-phases.csv) separates each
ten-second 50 MiB reconnect from the hour. The [five-second samples](evidence/26.12.22/macos-windows.csv)
include the HEV thread as a subset of tunnel CPU. The [Go runtime](evidence/26.12.22/macos-go.csv)
reports cumulative GC counts and time and the heap after the last collection.
The [gap breakdown](evidence/26.12.22/macos-gaps.csv) contains up to eight
events of 250 ms or longer per hour. The [independent socket and hash controls](evidence/26.12.22/macos-host.csv)
were scheduled every 30 s. The file pairs each observation with the
five-second window containing its completion. The controls do not
provide a measurement for every peak.

### Desktop proxy routing and recovery

The separate [routing run](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956486482)
used the pinned upstream CLI and two proxied HTTP clients. Each tested strategy
ran for 60 s per OS. The local source delayed consecutive 64 KiB blocks by
60 ms, limiting the combined rate to about 17.5 Mbit/s. This test checks
routing and recovery. Use the TCP hours above for the 41.93 Mbit/s result.
The [control results](evidence/26.12.22/proxy-controls.csv) include time to the
first verified route, process CPU at roughly ten-second intervals, peak RSS
and shutdown time.

| Strategy | Intel macOS failover / recovery (ms) | Windows failover / recovery (ms) |
| --- | ---: | ---: |
| leastPing | 138 / 525 | 625 / 499 |
| leastLoad | 1,568 / 15,209 | 3,357 / 7,437 |

The test forced the preferred peer offline, then the entire group, and
verified that a direct request still reached the direct destination. Recovery
measures the time from restoring the preferred peer until a verified request
used it. The health checks used 400 ms for leastPing and 10 s for leastLoad.
The 15.21 s recovery is worth considering when choosing the probe interval.
It was within the 35 s test deadline.

Random selection used both peers. Round-robin alternated on all eight
requests per host. Neither strategy has a health probe in this profile.
When one peer went offline the test required observing both a failed
selection and successful traffic through the remaining member. These
deliberate faults occurred outside the hour-long measurements.

## Earlier measurements for comparison

These hours used the previous Xray. See the linked reports for timing,
RSS accounting, flags and partial runs. The last column reports missing
UDP datagrams or failed TCP exchanges and the longest gap in milliseconds.

| Platform / workload | CPU mean / p99 / max % | Samples ≥50% | Memory MiB | Mbit/s | Loss / gap ms |
| --- | ---: | ---: | --- | ---: | ---: |
| [Android protect3](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/android-protect3-hour.md), Xray + tun2socks | 9.53 / 20.79 / 50.48 | 1 / 3,576 | RSS 125.00 → 136.13 | 41.94237 | 0 / 616.78 |
| [iPhone 165](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/ios-signed-hour-165.md), extension, UDP | 26.19 / 46.42 / 51.20 | 1 / 3,517 | Footprint 14.22 → 16.29 | 41.94304 | 0 / 46.17 |
| [Windows 2022](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/windows-udp-native.md), steady IPv6 UDP, 2 MiB sink | 16.42 / 32.81 / 45.33 | 0 | Peak RSS 84.56 | 41.94304 | 0 / 16.06 |
| Windows 2022, steady, 8 MiB | 14.08 / 31.25 / 40.61 | 0 | Peak RSS 83.58 | 41.94304 | 0 / 13.95 |
| Windows 2025, steady, 2 MiB | 24.15 / 45.30 / 95.37 | 12 | Peak RSS 89.70 | 41.94304 | 0 / 67.24 |
| Windows 2025, steady, 8 MiB | 26.85 / 46.88 / 140.59 | 15 | Peak RSS 89.29 | 41.94304 | 0 / 71.06 |
| Windows 2022, mixed, 8 MiB | 30.36 / 54.68 / 73.45 | 80 | Peak RSS 98.28 | 41.13911 | 282,633 / 1,669.62 |

Three other [mixed Windows runs](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/windows-udp-native.md) stopped early.
The iPhone 165 eight-flow trial recorded 30 samples at or above 50%
in one minute. Android's partial daemon-inclusive series cannot be used
as a full-hour comparison.

## Build and regression log

| Check | Observation | Follow-up |
| --- | --- | --- |
| [Windows RACK](../../third_party/tun2socks-windows/README.md), isolated transfer | With coarse timestamps the old helper stack sent 53,981,400 B for 7,500,000 B of payload, including 31,292 retransmissions. After correction both native and coarse clocks produced 7,795,848 B with zero retransmissions. | Eight ordering checks passed, including wrap and tick zero. Confirm UDP delivery separately on Windows with Wintun. |
| [Android producer](https://github.com/XIIIFOX/flutter_vless/actions/runs/51925046947) | Classic and Routing unsigned AAR builds passed on four ABIs each | The signed release below was verified in a clean consumer. |
| [Apple producer](https://github.com/XIIIFOX/flutter_vless/actions/runs/51923820604) | Removed Core packages prevented module resolution | Ported constructor, mux and routing tests to the current Core. |
| [Windows](https://github.com/XIIIFOX/flutter_vless/actions/runs/51925742531) | Both hosts reached a proxy readiness failure in domain routing | The managed rerun below passed the domain routing check. |
| [Clean CI cache](https://github.com/XIIIFOX/flutter_vless/actions/runs/51925748031) | Go reported the correct module without a source directory | Download the exact version, verify both checksums and test an empty cache. |
| [Android CI](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931030968/job/160559861603) | On a reused TCP tuple the control timed out five times at 8 s. The patched worker connected 5/5 in 3.072–4.434 ms. | 420 Kotlin and [54 emulator checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931030968/job/160559861466) passed. This used a fixture for the patched worker. |
| [Apple SDKs](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931022580) | iOS simulator and macOS both passed resolver refusal, routing, balancer and FakeDNS checks. A deliberate 350 ms HEV hold expired a datagram on each IP family. | Both sessions recovered 8/8 on the same connection. Keep fault injection separate from normal transfer loss. |
| [Windows build](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931034820) | Server 2022 and 2025 passed the managed build, proxy tests, VPN and Example on 26.12.22. | This validates functionality before the hour. |
| [Windows version check](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931025880) | 2,016 of 2,048 clock readings per host repeated. The patched worker passed all TCP checks. The first mixed test stopped at the version guard while the published asset was 26.11.9. | Zero UDP measurement time. The matching public Core completed the eight hours above. |
| [XDRIVE](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931030968) | S3 control connections went to the logical proxy instead of the storage URL. The two relay tests passed on Linux, Windows and macOS after restoring URL selection. | Verify explicit fronts, signed requests, byte equality and resource cleanup. |
| [Idle XDRIVE cleanup](https://github.com/XIIIFOX/flutter_vless/actions/runs/51935867623) | The internal fixture hit an import cycle after Core started importing XDRIVE. An external test now uses the real Core transport table. | Closing the Core drained the waiting WAL reader within 1 s and left the parent context active. |

## Release provenance

All four tags point at [05b40410](https://github.com/XIIIFOX/flutter_vless/commit/05b40410badcd5f1b1b64cde2b06e45393fc3256)
on main. The checks compared the release asset list, GitHub digests and fresh
unauthenticated downloads with the producer output. Each link records the full SHA-256.

| Build | Public assets | Consumer check |
| --- | --- | --- |
| [Android](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939846233) | [26.12.22-protect1](xray-android-v26.12.22-protect1.md) | [b7ae91d5](https://github.com/XIIIFOX/flutter_vless/commit/b7ae91d5) clean Gradle home, Release Example 166 on API 35 arm64, installed APK and packaged binaries checked. [Flutter smoke](https://github.com/XIIIFOX/flutter_vless/actions/runs/51943035435) passed. |
| [Windows](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939842628) | [26.12.22-r1](xray-windows-v26.12.22-r1.md) | [b533305f](https://github.com/XIIIFOX/flutter_vless/commit/b533305f) on [Server 2022 and 2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941862463), fresh VPN and proxy consumers. |
| [iOS and macOS](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939838779) | [iOS](xray-ios-v26.12.22-r1.md) and [macOS](xray-macos-v26.12.22-r1.md) | The installer verifies the producer, archive, slices and extracted bytes. |

The transitional [Intel](https://github.com/XIIIFOX/flutter_vless/actions/runs/51943034679)
and [Android](https://github.com/XIIIFOX/flutter_vless/actions/runs/51943039371)
jobs stopped on inconsistent version assertions while the Apple SDKs were
still being built. Neither recorded transfer measurements. The complete consumer passed the
[pin and platform checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/51947055791)
and the [published SDK checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/51947056373).

The [consumer checks on main](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956248847)
completed all 14 jobs after two infrastructure retries. The first ARM DNS job
never acquired a runner. The Android emulator was briefly unreachable by
ADB around Dart service startup. That attempt stopped before Flutter test
entry. The [fresh emulator](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956248847/job/160652922035)
reported the expected Core and passed native, Flutter and separate-UID
checks. The [Intel compatibility job](https://github.com/XIIIFOX/flutter_vless/actions/runs/51956258087)
also passed.

## Protocol checks before the sustained tests

[Windows](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939849868/job/160587681318)
and [macOS](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939849868/job/160587680879)
used checksum-pinned upstream Xray 26.12.22 on loopback. All 78 HTTP payloads
matched. Times below measure the first HTTP response in milliseconds, including
the client startup. They tell us how the controlled protocol pairs behaved.
They do not measure installed VPN latency or processor load.
[Individual observations](evidence/26.12.22/protocols.csv).

| Protocol and transport | Windows min / median / max ms | macOS min / median / max ms |
| --- | ---: | ---: |
| hysteria2 | 49.84 / 50.37 / 74.13 | 29.38 / 32.46 / 36.34 |
| shadowsocks-2022 | 46.04 / 46.54 / 46.74 | 34.72 / 41.10 / 49.12 |
| shadowsocks-aead | 46.18 / 46.38 / 46.92 | 24.86 / 35.91 / 43.61 |
| trojan-raw-tls | 48.07 / 48.09 / 58.04 | 43.16 / 47.82 / 54.40 |
| vless-grpc-tls | 48.41 / 48.56 / 60.52 | 22.76 / 53.75 / 57.12 |
| vless-httpupgrade-tls | 48.12 / 48.27 / 68.34 | 57.57 / 60.89 / 66.19 |
| vless-raw-reality-vision | 47.96 / 47.99 / 58.41 | 26.06 / 35.28 / 64.57 |
| vless-raw-tls | 47.68 / 48.28 / 49.61 | 37.69 / 51.09 / 62.40 |
| vless-websocket-tls | 47.06 / 47.96 / 47.97 | 31.42 / 40.72 / 42.01 |
| vless-xhttp-h2-tls | 48.15 / 49.06 / 59.13 | 48.85 / 49.01 / 65.34 |
| vless-xhttp-h3-tls | 50.25 / 62.00 / 74.75 | 42.60 / 56.94 / 63.87 |
| vmess-aead-raw | 45.98 / 46.50 / 47.41 | 36.28 / 36.67 / 55.28 |
| wireguard-userspace | 47.54 / 48.18 / 67.77 | 28.83 / 47.21 / 52.58 |
