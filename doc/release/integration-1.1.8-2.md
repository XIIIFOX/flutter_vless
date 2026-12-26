# 1.1.8+2 integration record

[PR 32](https://github.com/XIIIFOX/flutter_vless/pull/32) combines the platform
changes for release review. Follow the [performance criteria](performance-acceptance.md)
when interpreting a run. Keep the results for sustained traffic separate
from deliberate queue exhaustion and recovery.

See [the 26.12.22 qualification table](runtime-26.12.22.md) for subsequent
builds and performance checks. The [December mixed Windows test](windows-udp-native.md)
failed on all four hosts even though the steady UDP runs below passed.

## Release decision on 21 December 2026

**Hold the combined release.** Android source changes reached main.
The app still uses protect1 from Maven Central. Keep the signed protect3
test separate. On the [signed iPhone 165 hour](ios-signed-hour-165.md)
mean CPU fell to 26.19% with one 51.20% interval under review.
The [eight-flow check](ios-signed-hour-165.md#short-controls-on-165)
exceeded the CPU limit in 30 of 60 samples and blocks qualification.
On Windows the [managed helper](windows-udp-native.md) passed delivery
at both socket sizes. CPU timing and high samples remain under review.
The installed Apple Silicon test is deferred to the owner.

| Hour and workload | Mbit/s | Mean / p99 / peak CPU % | Peak memory MiB | Delivery |
| --- | ---: | ---: | ---: | --- |
| [Android 15 arm64](android-protect3-hour.md), protect3 TCP | 41.9424 | 9.53 / 20.79 / 50.48 | 136.13 | 18,000 MiB and all 7,200 short requests verified |
| [iPhone 13 Pro Max](ios-signed-hour-162.md), Release 162 UDP | 41.9430 | 76.045 / 88.61 / 93.62 | 48.39 | All 14,745,600 packets verified |
| [iPhone 13 Pro Max](ios-signed-hour-165.md#release-164), Release 164 UDP | 41.9430 | 21.743 / 46.94 / 49.53 | 45.00 | All 14,745,600 packets verified |
| [iPhone 13 Pro Max](ios-signed-hour-165.md#release-165), Release 165 UDP | 41.9430 | 26.187 / 46.42 / 51.20 | 44.48 | All 14,745,600 packets verified |
| [Windows Server 2022](windows-udp-native.md) / 2 MiB | 41.9430 | 13.66 / 31.25 / 39.06 | 70.88 | 14,745,600 verified |
| Windows Server 2022 / 8 MiB | 41.9430 | 7.66 / 20.31 / 31.24 | 74.24 | 14,745,600 verified |
| Windows Server 2025 / 2 MiB | 41.9430 | 12.45 / 26.57 / 79.69 | 75.15 | 14,745,600 verified |
| Windows Server 2025 / 8 MiB | 41.9430 | 21.75 / 39.06 / 84.44 | 74.78 | 14,745,600 verified |

CPU is a percentage of one logical core. Data are from approximately
one-second samples of the two forwarding processes on Windows and
Android, and the extension alone on iOS. Memory is summed RSS or
working set. iOS peak physical footprint was 23.47, 18.17 and 18.28 MiB
on builds 162, 164 and 165 respectively. The workloads
and devices differ. Compare a new candidate with its own baseline.
The Windows sizes are **test receiver** socket capacities, on separate
hosts. They do not describe an adaptive buffer in the plugin.

The [Intel Release build](https://github.com/XIIIFOX/flutter_vless/actions/runs/50662221979)
verified the unsigned app and extension, both native libraries and the
packet bridge. It did not measure an installed macOS VPN for an hour.
The [original Windows workflow](https://github.com/XIIIFOX/flutter_vless/actions/runs/50625199931)
retains two failed IPv6 jobs. The [historical record](windows-release-ipv6-udp.md)
covers the 152 unsent and 1,686 missing packets. A native receiver
reproduced a separate loss under Wintun pressure. The new helper handles
temporary allocation refusals. It can still drop datagrams if the
bounded queue or wait budget is exhausted.

The Windows rows show the [combined build](https://github.com/XIIIFOX/flutter_vless/actions/runs/50701055828)
with 20 rounds of delayed reads per host. All 58,982,400 regular IPv6
packets and 960 independent replies were verified. The maximum gap was
473.32 ms. There were four one-second CPU intervals at or above 50%.
One 2025 host missed the sender phase check in two five-second windows.
Two 2022 hosts recorded intervals with no advance in the helper CPU-time
counter. See the [steady hours and additional controls](windows-udp-native.md)
for independent peaks up to 107.81%, attribution limits, memory accounting
and deliberate overflows. Do not compare the absolute CPU levels as
a speedup factor.

The [two clean Windows consumers](https://github.com/XIIIFOX/flutter_vless/actions/runs/50701052246)
verified the active processes. The Example and managed VPN setup now
use the same bundled x64 worker. Ordinary proxy setup uses Xray by itself.
The public runtime and packages are unchanged. [CI on decc3e62](https://github.com/XIIIFOX/flutter_vless/actions/runs/50701059616)
passed all 11 jobs. The earlier interruptions in the [relay timing and
emulator SDK jobs](https://github.com/XIIIFOX/flutter_vless/actions/runs/50697062855)
and the [Apple child shutdown test](https://github.com/XIIIFOX/flutter_vless/actions/runs/50693905526)
are separate from Windows data delivery. They passed on the combined
commit without changing their thresholds.

### Windows loopback port selection in CI

The [Windows DNS job on 01847059](https://github.com/XIIIFOX/flutter_vless/actions/runs/50662227142/job/156327369764)
stopped at the independent port collision test. Windows returned error
10013 on a UDP bind to a port selected by TCP. [Winsock documents](https://learn.microsoft.com/en-us/windows/win32/winsock/windows-sockets-error-codes-2)
several possible reasons for this error. The log does not identify which
reservation or policy applied. This test runs before the scenario sends
data and has no bearing on the Windows IPv6 hour.

Reversing the protocols did not suffice. The [injected control on
910e6e57](https://github.com/XIIIFOX/flutter_vless/actions/runs/50665657074/job/156338132686)
exhausted the first four TCP choices by design and then encountered real
WinError 10013 responses for all four UDP-selected numbers.
The [test](../../tool/test_native_dns_preservation_runner.py) now uses the
[Windows runtime fixture](../../tool/windows/runtime_smoke.py) strategy
of eight automatic candidates followed by loopback ports 24000–24015.
Both descriptors close after each rejection. The occupied TCP bind must
still fail and a separately allocated listener must still work. Persistent
10013 and 10048 failures exhaust the candidates and fail the test. Other
errors propagate immediately. No listen or traffic is retried. The VPN
and proxy socket policies are unchanged.

### Windows routing lifecycle in CI

The [next Windows job](https://github.com/XIIIFOX/flutter_vless/actions/runs/50664273048/job/156333756718)
stopped at the private routing CLI signal test. The test treated entry
into the backend's `Start` method as publication of the CLI status.
If cancellation won that race, the CLI correctly emitted only `stopped`.
Holding the backend until cancellation reproduced the old assertion
failure in ten of ten runs with the isolated parent wrapper and native CLI.

The [parent lifecycle test](../../third_party/xray-vpn-routing/overlay/main/native_routing_cli_parent_test.go)
now waits for the full `started` message before sending EOF or cancellation.
A separate case holds `Start` open through cancellation and requires
exactly `stopped`. All three still require one check, one start, one stop
and a closed input pipe. The isolated suite passed 100 repetitions at
each of 1, 2 and 6 Go scheduler processors under the race detector.
Only the test changed. The CLI and tunnel binaries are unaffected.

## Source branches

The integration uses the latest compatible changes from each line of work.
The original commits retain the historical diagnostics, failed controls,
superseded build inputs and one-off instrumentation. Reproducing an old
run requires its specific inputs and harness.

| Source branch | Revision | Included work and superseded experiments |
| --- | --- | --- |
| `fr/vpn-performance-1.1.8-2` | `a98d006b` | Identical tree on main at `369900f8` via #30. Includes forwarding restart, lifecycle, diagnostics, progress animation and routing tests. |
| `fr/vpn-native-producers` | `ede44768` | Identical tree on main at `7803fdd4` via #31. Provides native packaging and provenance checks. |
| `fr/performance-macos-0842d9d0` | `aca2c88b` | Polling, UI and connected-state work continued in #30. The current desktop policy uses the r2 Core functions. |
| `fr/performance-windows-0842d9d0` | `c1ecdc11` | Paired TCP and UDP fixture ports, sustained proxy and tunnel coverage. Current checks select the published release explicitly. |
| `fr/vpn-local-before-r2` | `cc3f6af2` | Local checkpoint for the same UI, routing, worker and desktop measurements. Retain the r2 lifecycle and memory policy in place of its earlier fixed-limit experiment. |
| `fr/ios-hev-session-buffers` | `b12b151f` | Move session buffers off worker stacks. Both Apple platforms now build from the same patch series. |
| `fr/ios-hev-release-consumer` | `f98734d5` | Bundled Swift and C adapter and license. The final package uses HEV with UDP recovery. Historical background controls remain with that build. |
| `fr/vpn-optimization-qualification` | `bfcce979` | Simulator validation for two full transfers and 24 simultaneous sessions, with a separate arm64 device link check. |
| `fr/macos-connected-progress-cpu` | [b07c2e31](https://github.com/XIIIFOX/flutter_vless/tree/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release) | Apple HEV queue pressure and recovery, Windows regression fixtures, Android TCP tuple reuse. The later Android-only commits `cbb82c8a` and `a3a96314` cover mixed and hourly transfers. The bounded iOS channel from this work is integrated from Example 164 onwards. Instrumented Go builds stay out of distribution. |
| `fr/android-main-dec20` | `f15cea39` | The producer reached main at `d9453996` via [#33](https://github.com/XIIIFOX/flutter_vless/pull/33). Four new tun2socks workers preserve TIME_WAIT protection and accept valid new connections. |
| `fr/android-consumer-dec20` | `92b34b62` | [#34](https://github.com/XIIIFOX/flutter_vless/pull/34) integrated the signed test component and private worker settings at `38dd3f38`. Use this checkout for the separate protect3 trial. |
| `fr/android-central-dec20` | `c9e5f109` | [#35](https://github.com/XIIIFOX/flutter_vless/pull/35) restored the protect1 dependency and Example checksums on main at `ace2452c`. The worker manifests for the released and candidate versions are verified separately. |
| `fr/vpn-runtime-r2` | [#32](https://github.com/XIIIFOX/flutter_vless/pull/32) | Native version selection, desktop memory controls, startup capability checks, shipped HEV, Release Example and integration checks. |

## Apple runtime verification

Example 165 retains the [iOS UDP changes](../../third_party/xray-ios-udp/README.md)
with the Apple queue recovery. The checked-in iOS SDK is a candidate.
The published r2 checksum stays unchanged. The PR builds Example from
the checkout and runs the separate preview in its own directory.
The canonical iOS producer checks the packet tunnel entry point and
the receiver interface in all three architectures before packaging.

The [first published replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/50663769587/job/156332191137)
stopped before installation. Its initial check required a byte-identical
copy of r2 even in a checkout intentionally carrying the iOS candidate.
The [installer](../../tool/install_published_apple_runtime.py) now has an
explicit CI mode to verify all 15 files against the pinned candidate tree
before replacing it. The macOS checkout, downloaded archives, producer
sources and installed SDKs on both platforms still require r2. Final
verification rejects a candidate on either platform.

The [published SDK replay on 815a2d56](https://github.com/XIIIFOX/flutter_vless/actions/runs/50664269021/job/156333748739)
then completed. The Example 165 extension linked the r2 entry points
and the HEV recovery path without enabling the candidate reply channel.
The host ran 333 iOS and 357 macOS Swift cases with one opt-in check
skipped per platform. All enabled cases passed. The published macOS
runtime passed routing, private startup, DNS, authentication and the
IPv4/IPv6 packet bridge checks. This verifies compatibility for a
consumer still downloading r2. Only the local iOS SDK provides the
candidate optimization.

The pinned [HEV build](../../tool/build_apple_queue_hev.sh) prepares the device,
simulator and universal macOS libraries with local patches. Verify each
`HEV-SHA256SUMS` from its Vendor directory. The iOS simulator checks the
packet path with a test adapter. Signed hardware testing uses the extension
directly. The hosted Intel check builds the Release Example, verifies symbols
in the bundle and tests the actual libraries through a controlled packet bridge.
Validating the installed extension and operating system routes on a physical
Apple Silicon Mac is a separate manual step.

A blocked queue for 100 ms must deliver the held reply and subsequent
datagrams. If the scheduler stretches that pause beyond the test tolerance,
the measurement records the actual hold and requires another valid sample.
A deliberate 350 ms block exceeds the retry budget. Record whether the held
packet arrived and require subsequent delivery on the same pair and the
neighbouring pair, over IPv4 and IPv6. A failure to resume forwarding always
fails the check.

### Apple endpoint startup order

[An Apple Silicon CI run](https://github.com/XIIIFOX/flutter_vless/actions/runs/50657307624/job/156312012757)
returned no candidates in a test that requested an answer after 100 ms
inside a 250 ms budget. It took 589 ms. That log cannot tell whether
the first callback itself was late.

Four controlled regressions then failed in both the iOS and macOS policy
packages on the original code. When the DNS callback is immediately ahead
of the timer on the serial queue, it posts its answer for safe processing
outside DNS-SD. The timer could finalize the result before the posted
answer. A second test showed that the time spent registering a query
could also extend the caller's budget.

Starting with 165, both lookup paths enqueue completion in the same
order as the replies. Arrival time governs admission and TTL. Processing
at the deadline still rejects expired records. A successful registration
gets at most two seconds within the original caller deadline. The fast
discovery path keeps its existing bound. Expiry during registration,
late answers, cancellation and repeated close are tested without relying
on runner scheduling. The outer resolver still enforces the startup
deadline. No DNS service is torn down inside its native callback.

The [iOS tests](../../ios/flutter_vless/Tests/flutter_vless_tunnel_supportTests/TunnelEndpointCollectionScheduleTests.swift)
and [macOS tests](../../packages/flutter_vless_macos/macos/flutter_vless_macos/Tests/flutter_vless_macos_tunnel_supportTests/TunnelEndpointCollectionScheduleTests.swift)
use an injected monotonic clock. The local Swift suites passed all
333 iOS and 357 macOS cases, including the opt-in encrypted bootstrap
check. This is a startup fix. The UDP load uses a local numeric endpoint
and does not establish a causal link to the CPU change.

### Intel Release

[Example 165 on Intel](https://github.com/XIIIFOX/flutter_vless/actions/runs/50662221979/job/156327353159)
used `01847059`. All 356 enabled Swift tests passed. The optional public
bootstrap check was skipped. The unsigned Release Example linked both
expected libraries and the bridge passed IPv4, IPv6 and FakeDNS at MTU
4,000. All six short holds delivered at 100.19–100.66 ms. The two
deliberate long holds measured 350.48 ms on IPv4 and 350.38 ms on IPv6.
The held datagram was lost in each case. All 32 follow-ups arrived on
the same two pairs. The run also checked routing and balancer failover.

[Hosted Intel run 50617751303](https://github.com/XIIIFOX/flutter_vless/actions/runs/50617751303)
on `5a094866` passed the unsigned Release app build, both native binding
checks and the packet tests. The six measured short holds were 100.18–100.29 ms.
Every held datagram arrived on the first attempt. The two deliberate long
holds were 350.29–350.33 ms. Each lost the held datagram, then all 32 probes
across the original associations arrived. With a 4,000-byte MTU, the bridge
verified 3,972-byte IPv4 and 3,952-byte IPv6 UDP payloads in both directions
through Xray r2 and HEV. FakeDNS A and AAAA also passed.

[Earlier run 50616900946](https://github.com/XIIIFOX/flutter_vless/actions/runs/50616900946)
measured 224.06, 188.86 and 132.24 ms for requested 100 ms sleeps. The
first held datagram was lost and later traffic resumed. The harness now
uses a one-shot Darwin timer to control the applied pressure and keeps
a separate log for full-size transfers. The native worker is unchanged.

### iOS simulator TCP window control

A sender in the synthetic packet test kept injecting 32-segment batches
after the advertised TCP receive window had closed. A 300 ms reader pause
reproduced the timeout three times. The sender now stays inside the window
and consumes window updates before resuming. Eight local iOS 26.5 simulator
runs each verified 8 MiB in both directions twice, first without the pause
and then with the pause. All eight also held 24 sessions with exact 1 KiB
requests and 64 KiB responses. Both arms together verified 256 MiB of
bulk traffic. This change only affects the test sender.

### Completion of the 24-session simulator test

The [first interruption](https://github.com/XIIIFOX/flutter_vless/actions/runs/50632452966/job/156234144335)
occurred after the one-session sample. The
[second interruption](https://github.com/XIIIFOX/flutter_vless/actions/runs/50665657074/job/156338132878)
occurred after 16 sessions. Both logs contained the two verified
8 MiB uploads and downloads. Neither contained the final 24-session
receipt. The launcher reported exit 0 each time. This test connects the
shipped HEV to a synthetic TCP peer. It does not use Xray's UDP channel.
The available logs cannot distinguish a lost console tail from an
interruption of the app itself.

On iOS 26.5 Simulator, all 24 diagnostic runs completed the sessions,
including four with both bulk transfers. Another 18 delayed the log reader
by 2.5 seconds and varied output size. All 18 delivered their last line.
The original interruptions remain unexplained.

The [test app](../../tool/test_ios_packet_bridge.sh) now writes a private
completion file after the packet checks. It flushes a unique end marker
and waits up to three seconds for confirmation from the console reader.
Only after seeing that confirmation does it rename its file. The
[verifier](../../tool/check_ios_packet_bridge_receipt.py) requires this
launch's final file, the original byte checks, the 0 and 300 ms pauses,
all four active-session counts, the 24-session result and shutdown.
The test collects termination metadata on failure before removing the
probe. Receipt exchange happens after measurement. It adds no work to
the application or the VPN library.

All ten full launches with the new check completed two transfers and
held 24 sessions each. The single-transfer mode also passed. Withholding
the acknowledgement deliberately produced a simulator exit code of zero
despite the app failure. The check rejected it. The
[regressions](../../tool/test_ios_packet_bridge_receipt.py) preserve both
truncation points and reject stale confirmations and incorrect transfers.
The [next hosted simulator run](https://github.com/XIIIFOX/flutter_vless/actions/runs/50669587040/job/156350358786)
passed the combined Xray, HEV and session step with the new checks.

## Android distribution and clean install

The library and Example use **26.11.9-protect1 from Maven Central**.
The TCP port reuse change requires the separate protect3 worker.
Do not infer a fix in the default install from the measurements below.
Central must publish the signed artifact and the consumer must pass the
[verification checklist](android-runtime-maven-central.md) before promotion.

### Maven Central baseline

The [restored consumer](https://github.com/XIIIFOX/flutter_vless/actions/runs/50628629628)
was built from a clean checkout of `c9e5f109` with
`flutter build apk --release` and no repository or version override.
A dedicated Gradle cache was seeded with the previously downloaded
Central artifacts. The [binary comparison](evidence/android-protect1-2026-12-20.json)
verifies both protect1 pins, four AAR ABIs, and the six native libraries
in the APK for arm64-v8a, armeabi-v7a and x86_64. All six matched the
old AAR after NDK 28.2.13676358 stripping. None matched protect3.
Both GeoDAT files matched and 16 KiB alignment passed. The unsigned
Release APK SHA-256 was
`9f53968c49879d0237710431d895904b7d89c6e87ad6a0771f0afb8ecb9e71a6`.
This verifies packaging. The hour below used a different artifact.

### Signed protect3 candidate

[Release 26.11.9-protect3](xray-android-v26.11.9-protect3.md) is available
from the [GitHub release](https://github.com/XIIIFOX/flutter_vless/releases/tag/xray-android-v26.11.9-protect3)
and [immutable Maven revision](https://github.com/XIIIFOX/flutter_vless/tree/f5c5004a7f947434e377aa93d79ad2874ede03c2).
The archive tag `archive/android-maven-protect3` retains this commit and its
40 signed repository files and checksums. The distribution branch was
retired when the active branches were consolidated on 26 December.
The [Central run](https://github.com/XIIIFOX/flutter_vless/actions/runs/50622328516)
failed at publication after validation. The test checkout’s Gradle filter covers only the
exact Maven coordinate, preserving the existing sources for other dependencies.

The candidate Release Example used a fresh Gradle runtime cache and the plugin from
`92b34b62`. There were no repository or version overrides. The build omitted
the producer checkout. The installed test-key signed APK SHA-256 was
`eb7ed7163c1d392a18bad1522111a9cdbc58f64a71ea56bf324f065122b598d1`.
The Android 15 arm64 emulator and the producer checked the same worker.
Checks for changed AAR and POM each failed as expected.

The [TCP test](../../tool/fixtures/tcp_tuple_reuse/release/README.md)
used local VLESS WebSocket with TLS. During a 300 MiB transfer all 540
fresh connections and 60 repeated ports passed across three 20-second waves.
All repeated exchanges occurred within the bulk transfer. Both endpoints
confirmed the complete data and EOF. Maximum connect time was 45 ms.
The 60.079621 s bulk trial missed the speed threshold at 41.88745 Mbit/s.
The last payload was scheduled at 60 s and took another 79.6 ms to arrive.
Maximum block gap was 326.75 ms. Across the 59 complete one-second windows
the two persistent workers used 15.07% mean CPU, peak 30.69%, peak summed
RSS 116.50 MiB. The [earlier comparison](android-release-tcp-reuse.md)
and [previous hour](android-release-tcp-hour.md) used different Xray builds.

The [one-hour candidate test](android-protect3-hour.md) delivered all
18,000 MiB at 41.942372 Mbit/s and 7,200 of 7,200 short TCP exchanges,
including 720 reused ports. Worker CPU averaged 9.53%, p99 20.79%,
peak 50.48%. A second sampler covering the last 22 minutes included
the VPN daemon and its children and peaked at 61.98%. The longest
block gap was 616.78 ms. All worker start times remained unchanged.
