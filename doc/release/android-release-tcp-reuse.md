# Android Release Example · TCP port reuse · 17 December 2026

> Historical test from 17 December with the earlier Core and updated
> worker. See the [integration record](integration-1.1.8-2.md) for results
> with the distributed protect3 component.

**The original short-connection failure is fixed in the source checkout.**
A new Maven runtime and consumer pins are still required for public delivery.
The [WebSocket TCP hour](android-release-tcp-hour.md) subsequently passed
the throughput, mean CPU and p99 checks with one isolated high interval.
UDP and the full release candidate still require separate testing.

## Cause and change

A server that finished the previous transfer first could leave the transparent
TCP forwarder in TIME_WAIT. The pinned stack offered an eligible newer SYN
to a listening socket. A transparent forwarder has no listening socket.
The Android guest could bind the port successfully, then wait eight seconds
for a SYN+ACK that never came.

The [shared patch](../../third_party/tun2socks-native/android/gvisor-forwarder-timewait.patch)
allows the original forwarder to reserve and dispatch an eligible SYN after
the listener lookup fails. It keeps TIME_WAIT, timestamp and sequence guards,
checksum validation and the admission limit. A duplicate new SYN queued at
handoff could previously cause a reset. After a successful reservation the old
endpoint freezes and releases its queue before handoff. A failed reservation
preserves the old endpoint. Half-range sequence differences are ambiguous.

The previous public worker contained unpublished local edits. The replacement
uses the pinned upstream tun2socks module and an explicit
[Android entry point](../../third_party/tun2socks-native/android/main_linux.go).
The service sets mode 0600 before writing SOCKS credentials. The worker checks
the session path, peer UID, descriptor count, marker, TUN flags and stream
termination. During integration the receiver rejected a clean EOF wrapped by
Go in a network error after Android had sent the descriptor. This led to the
five-second readiness deadline. The fix uses `errors.Is` and still rejects
trailing bytes, additional descriptors, truncation and timeouts. A temporary
instrumented APK isolated that failure. All results below use ordinary builds.

## Installed APKs and methods

* API 35 ARM64 emulator, Flutter 3.47.9, Example 1.1.8+123. The project uses
  Gradle 8.14. Flutter 3.50 could not build that combination. Both runs used
  `flutter build apk --release` with the app's normal entry point, default VPN
  mode, original Xray 26.11.9-protect1 and the same geodata. No diagnostic
  worker, Dart define, test VPN service, repository override or modified Example
  was used for the measurements. The app ran with the local Android debug
  signing identity. The APKs were Release builds, not store distributions.
* Installed control from `f4d89099` SHA-256
  `e25177cbf86f48c9ad9933e06bcecb6dcee1417081ac058cfe626c170526023c`.
  Installed fix SHA-256
  `ab7452faccb532c6c2fa23e4203f1a254c65fab1c25e00cb50ab6a0a5ff66afa`.
  The final source checkout regenerated the identical unsigned APK
  `67423ae942fe55a54b903b1ea793f2b4219bbc764d2b7adb527f51802a82951b`.
  The [APK verifier](../../tool/verify_android_soak_runtime.py) matched the
  three Flutter ABIs including NDK stripping and rejected the old APK.
* The [external client](../../tool/fixtures/tcp_tuple_reuse/release/README.md)
  bound to the Example TUN address. Only the VLESS route could reach the
  pinned TLS origin. Direct traffic got a different plaintext response.
  Each exchange required the fixture token, ID, exact content and EOF.
  Origin logs matched every successful ID. Each 20-second wave scheduled
  200 requests at 10/s with 20 port reuses after about ten seconds. Wave
  completion included waiting for EOF. The paired WebSocket wave used the
  same port range, emulator and running peer as the original.
* [Per-wave measurements](evidence/android-tcp-reuse-2026-12-17.csv) cover
  5,120 request bytes and 8,192 response bytes per completed exchange.

| Installed worker | Transport | Fresh | Reused | Connect timeouts | Slowest successful reused TCP connect |
| --- | --- | ---: | ---: | ---: | ---: |
| Public | WebSocket TLS | 180/180 | 0/20 | 20 | — |
| Fixed | WebSocket TLS | 540/540 | 60/60 | 0 | 3 ms |
| Fixed | Reality Vision | 540/540 | 60/60 | 0 | 4 ms |
| Fixed | XHTTP H2 TLS | 540/540 | 60/60 | 0 | 3 ms |

The 20 original failures occurred on connect after 7,999–8,008 ms.
All 180 corrected reuse pairs completed the previous exchange and EOF
before binding the same port again. Starts were 9,989–10,009 ms apart.

## Throughput and resource controls

Each [bulk trial](evidence/android-tcp-throughput-2026-12-17.csv) verified
300 MiB and EOF over one TCP stream. CPU sums Xray and tun2socks user
and system time relative to one logical CPU. The sampler read each PID's
`/proc/PID/stat` with guest uptime, 100 ticks/s and 4,096-byte pages.
It checked PID and start-time continuity. Only full intervals within
payload delivery count. At 50–60 samples, nearest-rank p99 equals the
one-second peak. RSS sums both workers and may count shared pages twice.

| Worker and transport | Measured Mbit/s | Mean CPU | Peak CPU | Peak RSS MiB | Max gap between verified blocks |
| --- | ---: | ---: | ---: | ---: | ---: |
| Public WebSocket | 41.761 | 12.37% | 32.67% | 92.50 | 475 ms |
| Public WebSocket repeat | 41.895 | 9.51% | 25.00% | 114.13 | 432 ms |
| Fixed WebSocket | 41.899 | 7.75% | 11.00% | 69.37 | 306 ms |
| Fixed Vision | 41.902 | 9.60% | 50.00% | 70.13 | 401 ms |
| Fixed Vision repeat | 41.893 | 7.78% | 13.00% | 50.00 | 283 ms |
| Fixed XHTTP | 41.893 | 8.02% | 10.00% | 78.25 | 270 ms |
| Fixed Vision, faster source | 50.264 | 8.80% | 11.11% | 46.88 | 258 ms |

The five-block/s generator schedules its last write at second 60.
For 300 MiB to reach 41.93 Mbit/s the client must finish within about
19 ms of that schedule. In the fixed runs the client finished 58–72 ms
after the schedule. The whole-transfer timing checks therefore **failed**
on the published and fixed workers. Rates between the first and last
complete blocks ranged from 41.942 to 41.974 Mbit/s on the fixed worker.
The separate faster Vision control changed only the sender's pacing divisor
from 5 to 6 for the same 300 blocks. It demonstrates capacity above the target.
It does not replace the original checks.

One Vision interval reached exactly 50% (24% Core, 26% forwarder) during
a delivery catch-up while a separate build ran on the host. A quiet repeat
peaked at 13%. The original p99 misses the strict CPU requirement. There is
no independent evidence assigning the peak to host load or a specific worker.
No verified block gap reached one second. These local runs measure delivered
TCP data. They cannot establish IP packet loss, long-term memory behavior,
remote network speed or device-wide CPU.

## Port reuse during a download

A second clean API 35 ARM64 emulator ran the same two Release APKs.
The installed SHA-256 digests matched the builds above. The original
WebSocket control reproduced all 20 connect timeouts (8,004–8,008 ms)
with 180 successful fresh connections. After the in-place upgrade, each
transport ran three standalone waves and then three more waves
[alongside a 300 MiB download](../../tool/fixtures/tcp_tuple_reuse/release/README.md#concurrent-transfer-and-port-reuse).
The VPN stayed up and the same two workers served both runs per transport.

All 3,600 short exchanges completed with matching origin IDs, contents
and EOF, including 360 reuses. The 180 reuses in the concurrent runs
started after the bulk header and finished before the final payload byte.
All 900 MiB arrived and passed byte verification.

| Concurrent run | Reuses | Slowest reused TCP connect | Mean CPU | Peak CPU | Peak RSS MiB | Mbit/s | Max block gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| WebSocket TLS | 60/60 | 4 ms | 11.46% | 23.76% | 111.38 | 41.8991 | 462.5 ms |
| Reality Vision | 60/60 | 3 ms | 9.97% | 14.00% | 100.38 | 41.9057 | 287.6 ms |
| XHTTP H2 TLS | 60/60 | 6 ms | 9.57% | 13.00% | 94.88 | 41.8990 | 271.8 ms |

The [run totals](evidence/android-tcp-mixed-2026-12-17.csv) and
[per-wave table](evidence/android-tcp-mixed-waves-2026-12-17.csv) cover
the original control (`stock`), standalone fix (`fixed`) and concurrent
fix (`mixed`). CPU and RSS cover samples within the short-connection
run, from the first request through the last close. This includes the
tail after the bulk stream finishes. Peak RSS uses simultaneous samples.
TCP connect time excludes TLS, application data and close.

All three concurrent runs missed the strict 41.93 Mbit/s whole-transfer
threshold with the same five-block/s schedule. The shorter interval
between complete blocks is included for diagnosis only. The control
reproduces the port failure. There is no paired mixed-load throughput
comparison with the old worker in this run.

## Packaging and further checks

* [Rebuild the four workers](../../packages/flutter_vless_android/android/XRAY_SETUP.md)
  with Go 1.26.3 and NDK 28.2.13676358. A second build matched every SHA-256.
  Every ELF LOAD segment has 16 KiB alignment. The runtime module contains
  all four ABIs including x86. Only arm64-v8a ran on the emulator.
* The Go race run with Android delays reproduced five upstream timeouts
  and passed five fixed connects on the first SYN, 14 admission checks and
  the duplicate SYN controls. All four private policy/FD test groups passed
  under an Android app UID. The shell UID cannot create these private sockets.
  All 419 native unit tests passed with CI's JDK 17. The installed JDK 21
  was incompatible with the pinned Mockito/Byte Buddy in the initial run.
* Gradle stages exactly one worker per ABI from the same runtime inputs
  used for the next AAR. It keeps Xray and geodata from Maven. A separate
  source copy without the runtime directory rejected the public AAR and
  built Release with a locally pinned AAR containing the same four workers
  and the verified public Core. Its native files and geodata matched the
  emulator APK. The rest of the independent build differed.
* Follow the [Maven checklist](android-runtime-maven-central.md) before
  publishing. Revalidate the combined release on each target ABI. A signed
  public runtime, long VPN run, UDP qualification, real device and the
  corresponding independent consumer build remain outside this check.
