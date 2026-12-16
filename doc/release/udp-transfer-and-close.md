# UDP forwarding, TCP close latency and reader stalls

The [updated performance criteria](performance-acceptance.md) apply
to new FIFO trials. Earlier runs retain their original per-sample gates.
See [queue recovery by platform](udp-queue-recovery.md) for the follow-up
to the permanent fallback and the independent receiver checks.

These are experiments on `fr/macos-connected-progress-cpu`. A successful
test of an instrumented binary does not qualify the ordinary Example.
The [previous report](udp-sustained-and-channels.md) describes the earlier
198 trials, their controls and the outstanding limits.

## What the measurements mean

* The target is 4,096 numbered 1,280-byte payloads per second, or
  41.94304 Mbit/s. A full hour requires 14,745,600 intact packets.
  Keep missing, unsent, invalid, duplicate and out-of-order counts separate.
* CPU is percent of a logical core. Historical trials flagged every
  interval at or above 50%, including edge peaks. New FIFO trials
  report all peaks and evaluate p99 at both cadences. Check for delivery gaps of at
  least one second, missed starts and TCP timeouts separately. Speed in a
  short window can vary across a boundary. The tables keep those dips.
* [Trials](evidence/udp-progress-2026-12-16/udp-trials.csv) retain failures,
  incomplete attribution and short runs.
  [Minute summaries](evidence/udp-progress-2026-12-16/udp-minutes.csv)
  provide context for peaks. Blank fields mean missing or inapplicable data.
  [Ten-minute blocks](evidence/udp-progress-2026-12-16/udp-trends.csv)
  show how CPU and memory change during each hour. Each block keeps
  the median minute mean CPU, the highest measured interval, source
  flags and missing worker counts. Compare memory within the same
  platform. iPhone footprint, process RSS, Go live heap and allocated
  Go memory are separate measures. GC counters are cumulative snapshots.
  [Actions receipts](evidence/udp-progress-2026-12-16/actions.json)
  bind the hosted tests to commits and original archive SHA-256 digests.
  A failing workflow can contain a valid negative control.
* The network endpoints are controlled locally on each device or runner.
  This avoids public server variability. It does not measure internet
  throughput, long-distance congestion or a service provider.

## Physical iPhone 13 Pro Max

The actual packet tunnel extension ran a local VLESS WebSocket/TLS profile.
Each trial started a new extension, with a single Go P, GOGC 10, a 30 MiB
Go memory limit and the same HEV wait path. Compare the
[scalar and grouped builds](udp-sustained-and-channels.md#matched-phone-control-for-grouping).
The table gives whole-process CPU and the identified Go and HEV worker
fractions. The process also includes time outside both groups. The worker
figures cannot isolate individual Xray functions. Memory here is physical
footprint. The counts of live channel pairs describe the UDP associations
under test and do not give a general HEV session count.

| Trial | Build | Flows | CPU mean / peak % | Go / HEV mean % | GC cycles | Allocated MiB | Peak MiB | Incomplete worker windows |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| s33 | 160 | 1 | 46.70 / 48.00 | 38.80 / 7.88 | 166 | 159.14 | 13.45 | 0 |
| s34 | 160 | 8 | 47.76 / 48.51 | 39.64 / 8.10 | 168 | 160.45 | 14.97 | 0 |
| s35 | 160 | 4 | 47.19 / 47.72 | 39.16 / 8.01 | 167 | 159.71 | 14.24 | 0 |
| s36 | 159 | 4 | 44.41 / 44.98 | 36.35 / 7.99 | 33 | 31.24 | 13.88 | 0 |
| s37 | 159 | 8 | 44.27 / 45.75 | 36.14 / 8.08 | 34 | 31.89 | 14.92 | 2 |
| s38 | 159 | 1 | 44.24 / 44.67 | 36.26 / 7.95 | 32 | 30.88 | 13.24 | 2 |
| s39 | 159 | 1 | 43.95 / 44.90 | 36.06 / 7.86 | 32 | 30.48 | 13.47 | 0 |
| s40 | 160 | 1 | 47.52 / 49.55 | 39.52 / 7.97 | 166 | 159.03 | 13.58 | 0 |

All eight [one-minute trials](evidence/udp-progress-2026-12-16/phone/iphone-udp.csv)
received exactly 245,760 packets each. CPU uses the complete interior
intervals in this series. The reduction in allocation and GC occurs on the
grouped path. HEV CPU stayed near 8%. Trials s37 and s38 remain failed.
The 4- and 8-flow tests have one trial per variant in a fixed order.

Diagnostic 161 adds bounded recording and edge checks to 159. Apply
[sampling](../../tool/fixtures/ios-owned-profile-161-sampling.patch) and
[sender](../../tool/fixtures/ios-owned-profile-161-sender.patch) in that
order. Use the same grouped Xray and HEV archives as 159. SHA-256 of the
signed 161 extension executable was
`81be9f7ee2a667ea87939dfed4f98893c37ad7e4d103e02b25e0b84fefb73c55`.
The [longer-run exporter](../../tool/fixtures/ios_owned_profile/report_udp_soak.py)
cross-checks the packet receipts, provider clock, sampled CPU edges and
Go journal. The 180 s s41 pilot verified 737,280 packets at 41.94315 Mbit/s.
CPU averaged 44.08% and peaked at 46.45%, footprint peaked at 13.60 MiB
and the longest delivery gap was 27.47 ms.

The exporter checks the complete CPU intervals intersecting either
transfer boundary in both journals. Every periodic watchdog poll must
align with a serial provider poll. Both read cumulative process time.
The early and late partial overlaps may include setup or teardown work.
The component means use full interior intervals. A shorter burst can
still hide inside a five-second interval.

### One hour on the physical phone

[Trial s42](evidence/udp-progress-2026-12-16/phone-soak/iphone-udp.csv)
failed the CPU ceiling in four consecutive intervals. The signed
extension ran for 3,600.001 s and delivered 14,745,600 of 14,745,600
packets with no corruption, duplication, reordering or unsent data.
Mean speed was 41.943032 Mbit/s and the longest gap was 44.35 ms.
This tests one UDP association. The phone app runs the local origin
and VLESS server outside the extension. Ordinary Release 155 was
reinstalled over the test build following the confirmed disconnect.

| CPU scope | Mean % | Peak % |
|---|---:|---:|
| Extension | 43.75 | 52.033779 |
| Go workers including Xray | 35.90 | 42.78 |
| HEV worker | 7.79 | 9.23 |

Both readings of cumulative process CPU agree. The
[provider trace](evidence/udp-progress-2026-12-16/phone-soak/iphone-provider.csv)
and the [extension journal](evidence/udp-progress-2026-12-16/phone-soak/iphone-windows.csv)
agree within 0.00165 percentage points on all four hot intervals.
The `paired_ok` gate includes CPU. Separate `provider_clock_ok`,
`process_cpu_ok` and `provider_cpu_ok` distinguish clock agreement
from the two actual CPU failures. No worker entered or left in this
period. These are consecutive samples of the same process counter.

| Elapsed seconds | Extension % | Go % | HEV % | System % | Provider % |
|---|---:|---:|---:|---:|---:|
| 2484.988–2489.982 | 50.1854 | 41.22 | 8.94 | 32.96 | 50.1865 |
| 2489.982–2494.988 | 50.5757 | 41.56 | 8.98 | 33.34 | 50.5741 |
| 2494.988–2499.984 | 50.4717 | 41.46 | 8.98 | 33.42 | 50.4733 |
| 2499.984–2504.984 | 52.0336 | 42.78 | 9.23 | 34.26 | 52.0338 |

During these 20 s the mean CPU was 50.82%, compared with 45.81% in
the five windows immediately before and five immediately after. Go
rose from 37.63 to 41.76%, HEV from 8.11 to 9.03%. System time
overlaps the worker categories and accounts for 3.41 of the 5.01
extra percentage points. CPU clock frequency and thermal state were
not recorded. These measurements do not identify the OS event or
system calls responsible.

The [minute Go samples](evidence/udp-progress-2026-12-16/phone-soak/iphone-go.csv)
cover the hot period. Minute 42 had 32 GC cycles and 219 ms of Go GC
CPU time, versus medians of 32 and 224 ms for the full adjacent-snapshot
intervals. Mark assists used 3.44 ms in that minute. There was no
GC limiter event. Managed live heap stayed between 1.91 and 1.95 MiB,
with 26 goroutines, one active UDP pair and zero queue errors.
Median footprint rose from 13.38 to 13.99 MiB between the first and
last ten minutes. Peak footprint was 14.002 MiB. This run gives no
evidence of a runaway Go heap. It cannot rule out other memory growth.

Eleven interior CPU intervals had aligned payload samples below
41.93 Mbit/s, including 41.92549 during the peak. Those samples use
whole 100 ms bins contained within the poll. In the
[fixed five-second grid](evidence/udp-progress-2026-12-16/phone-soak/iphone-fixed.csv),
each of the four blocks from second 2,485 to 2,505 delivered all
20,480 packets. No complete minute was below target. Both clocks
remain visible. The lower CPU samples near second 800 also had
uninterrupted delivery.

### Synthetic HEV output pressure

The [host test](../../tool/fixtures/ios_owned_profile/hev_pressure/README.md)
exercises the forwarding code after the receive queue. Two refused
Darwin writes with EAGAIN or ENOBUFS can consume a queue entry and
lose the datagram even when enqueue and pop totals match. The
[control](evidence/udp-progress-2026-12-16/hev-pressure/reviewed/control.csv)
and [opt-in retry](evidence/udp-progress-2026-12-16/hev-pressure/reviewed/retry.csv)
use a synthetic final writer. Neither the test nor its proposed retry
was active in trial s42. This is a separate failure mechanism.

* With a live token and wholly refused writes, admit up to four more
  sends within 8 ms, without holding the lwIP lock while asleep. The
  two-refusal case recovered on IPv4 and IPv6. Acceptance increased
  from 4/10 to 8/10 in a mixed burst.
* Under continuous refusal both variants lost all 32 datagrams. Elapsed
  processing time rose from about 40 ms to 158 ms. The candidate must
  remain disabled by default.
* The expanded suite covers 53 cases and three modes. Five repeats
  bring the total to 954 cases. Partial writes of zero through four
  bytes are ambiguous even when a previous call left an errno value.
  Never retry them. Preserve hard errors including failures during
  IPv4 fragmentation. The arm64 link checks reject mismatched flags.

## Android emulator

The isolated API 35 ARM64 emulator ran a real VpnService with the V3 port
reuse candidate and Xray through local VLESS WebSocket. The TUN worker
SHA-256 was `3c35c7e40230a1ae6beb63a36258d0f597d8c75b3917434f00d071f7294187bc`
and Xray was `6a4ef2ad1ae4294a111fb2726a9331193bad5b6216a7bdde92156e35bd01ce48`.
Combined CPU and RSS cover the TUN and client Xray workers. The server
and load generator are outside this sum. The server has its own columns.
Each run has three waves of 200 TCP exchanges, 10/s for 20 seconds,
including 20 repeated source ports per wave. Exchange time includes the
read for trailing bytes and connection close.

| Trial | TUN / Xray % | CPU mean / 1 s peak % | Peak RSS MiB | UDP gap ms | Median payload / whole TCP ms | Max whole TCP ms |
|---|---:|---:|---:|---:|---:|---:|
| [mixed120](evidence/udp-progress-2026-12-16/android-udp-combined-phases.csv) | 4.57 / 4.15 | 8.72 / 15.00 | 69.88 | 12.90 | 3.78 / 1004.47 | 1011.29 |
| [half-close120](evidence/udp-progress-2026-12-16/android-udp-half-close-phases.csv) | 5.18 / 4.86 | 10.04 / 15.00 | 60.25 | 9.67 | 4.27 / 4.41 | 9.10 |

Both received all 491,520 UDP datagrams at 41.94304 Mbit/s and all
600 TCP replies with zero connect timeouts. Every full-duplex exchange
in mixed120 exceeded one second. A client calling `shutdownOutput()` after
the fixed request still read the entire response and EOF. It eliminated
the long wait in this control. This change only applies to a client that
knows it has finished sending. Applying it to arbitrary proxy streams
would risk cutting off legitimate data.

The [one-hour control](evidence/udp-progress-2026-12-16/android-udp-half-close-trials.csv)
used this application half-close. TUN averaged 6.38% and Xray 6.20%.
Combined CPU averaged 12.58% and peaked at 34.40% in one second and
17.44% in five seconds. Median RSS moved from 60.25 to 61.31 MiB
between the first and last ten minutes. Peak RSS was 61.50 MiB.
All 14,745,600 UDP packets were verified exactly once and in order.
The [three TCP waves](evidence/udp-progress-2026-12-16/android-udp-half-close-waves.csv)
completed all 600 exchanges, including all 60 source port reuses.
Median lifetime was 4.21 ms and maximum lifetime 7.59 ms.

The mean UDP rate was 41.94304 Mbit/s. Five five-second windows fell
below 41.93, with a minimum 38.481 ending at second 1,375. That window
had only 18,824 sends and 18,832 verified packets. The next had 22,136
sends and 22,128 verifications. Across those ten seconds, each count
was exactly 40,960. The maximum gap was 91.71 ms. No full minute fell
below target. The variation in the offered load matters when interpreting
the minimum. This is a real VpnService on an emulator. These measurements
cannot establish battery use or the performance of a physical handset.

### Isolating the close delay

The [pinned VLESS outbound](https://github.com/XTLS/Xray-core/blob/676eaf66f8f05d4d558ee7a74b4736623d3feeb9/proxy/vless/outbound/outbound.go#L369-L408)
sets the remaining upload timer after the response finishes. The default
[Xray policy](https://xtls.github.io/en/config/policy.html) gives it one
second. A successful response calls `task.Close(clientWriter)`. In this
configuration the [SOCKS TCP inbound](https://github.com/XTLS/Xray-core/blob/676eaf66f8f05d4d558ee7a74b4736623d3feeb9/proxy/socks/server.go#L143-L163)
provides a byte writer without a Close method. A completed response can
therefore leave the client waiting for EOF.

The [FIN experiment](../../tool/fixtures/tcp_tuple_reuse/android_udp/fin_probe/apply.py)
selects only the fixture's plain loopback SOCKS TCP socket and loopback
VLESS WS peer, with no flow and the exact local test destination. It calls
[CloseWrite](https://pkg.go.dev/net#TCPConn.CloseWrite) once on successful
response completion. It leaves the global close, error, UDP and timeout
paths intact. The same binary runs with this switch off and on. A marker
confirms each success. An error, missing marker or extra marker fails
the measurement. The test socket can still read after sending FIN.
WebSocket cannot forward additional data after sending a Close frame
under [RFC 6455 section 5.5.1](https://datatracker.ietf.org/doc/html/rfc6455#section-5.5.1).
The Go race tests check bidirectional WS before close, final response
bytes, further local TCP input, repeated completion, cancellation and reset.

Build a separate ARM64 routing preview with the pinned Android
`build_xray.sh`, Go 1.27.3, NDK 28.2.13676358, `XRAY_NATIVE_ROUTING=1`,
an empty `TARGET_DIR` under build, and the ARMv7, x86 and x86_64 switches
disabled. Run `fin_probe/rebuild.py` on its routing-preview JSON with
a fresh output directory and `ANDROID_NDK_HOME` set. Two builds with
relative local module replacements produced identical `libxrayfin.so`
SHA-256 `585498e3566cc25e6d0d044f84af3c0f7fe71f56fdce6dd68f5e1700f879a1c8`.
Use the [Android harness](../../tool/fixtures/tcp_tuple_reuse/android_udp/build.py)
with `--combined` and either `--client-pool32` or `--client-uplink2`.
Repeat both with `--fin-client PATH --fin-arm off` and `--fin-arm on`.
Pass the same mode and arm to the observer. The server stays on the
original Xray worker. The second binary replaces only the client.

All six matched tests used 32 client slots and an ordinary full-duplex
request. Each transferred all 491,520 UDP datagrams at 41.94304 Mbit/s,
completed 600 checked TCP responses, reused all 60 source ports and
recorded zero connect timeouts. The post-body time includes the EOF
read and local cleanup. The timer refers to the client's `uplinkOnly`.

| Client | Timer s | TCP to body median ms | After body median ms | Max total ms | CPU mean / one-second peak % | Peak RSS MiB |
|---|---:|---:|---:|---:|---:|---:|
| Original | 1 | 4.40 | 1000.655 | 1009.65 | 10.44 / 15.00 | 68.62 |
| Original | 2 | 4.49 | 2000.667 | 2020.65 | 10.72 / 16.00 | 74.50 |
| [FIN off](evidence/udp-progress-2026-12-16/android-udp-client-pool32-fin-off-phases.csv) | 1 | 4.50 | 1000.677 | 1014.84 | 10.28 / 17.00 | 71.88 |
| [FIN on](evidence/udp-progress-2026-12-16/android-udp-client-pool32-fin-on-phases.csv) | 1 | 4.21 | 0.054 | 165.27 | 10.66 / 29.62 | 65.25 |
| [FIN on](evidence/udp-progress-2026-12-16/android-udp-client-uplink2-fin-on-phases.csv) | 2 | 4.45 | 0.061 | 12.79 | 10.46 / 17.00 | 66.25 |
| [FIN off](evidence/udp-progress-2026-12-16/android-udp-client-uplink2-fin-off-phases.csv) | 2 | 4.59 | 2000.717 | 2009.99 | 11.49 / 17.00 | 73.50 |

With the same diagnostic client, all 600 exchanges at each timer
setting exceeded one second with FIN off. None exceeded it with FIN
on. Both enabled runs confirmed exactly 600 FIN markers. The longest
165.27 ms exchange used 165.10 ms reaching the end of the body.
Changing only the timer moves the long wait by one second. These
results isolate the close path for this fixture. They do not show
an interruption of the UDP stream. The fixture forbids additional
requests after the fixed reply and cannot establish delivery of an
arbitrary upload after WS close. The ordinary Example keeps its
original transport policy and packaged worker.

The [one-hour full-duplex follow-up](evidence/udp-progress-2026-12-16/android-udp-client-pool32-fin-on-trials.csv)
used 32 client slots and the default client timer. All 14,745,600
UDP packets arrived in order at 41.94304 Mbit/s. The longest gap
was 48.44 ms. Seventeen five-second intervals dipped below 41.93
with a minimum of 41.9133. No full minute dipped below 41.93.
TUN and Xray averaged 7.02% and 7.08%. The combined mean was 14.10%
and the one- and five-second peaks were 18.00% and 16.00%. Median
RSS rose from 59.63 to 63.88 MiB across the first and last ten
minutes. The ten-minute CPU medians rose from 12.49% to 15.04%.
The [three TCP waves](evidence/udp-progress-2026-12-16/android-udp-client-pool32-fin-on-waves.csv)
completed all 600 exchanges, including 60 port reuses and 600
confirmed FIN markers. Median post-body time was 0.068 ms. Median
and maximum lifetime were 4.51 and 8.86 ms. No connect timeout,
corruption, duplication or reordering occurred.

## Windows Wintun

Both IPv6 pilots ran 180 seconds with 600 exact concurrent TCP exchanges
and 737,280 verified UDP datagrams. The sender records the times around
the actual sends and an independent timer in another interpreter. Each
pilot missed one of 36 sender-phase controls. Both have missing process
ticks in at least one worker. ETW recorded no lost events. A zero worker
tick does not imply idle time.

| Runner | Process mean / peak % | ETW mean / peak % | Peak RSS MiB | Max receive gap ms | Sender pauses / coincident timer delays |
|---|---:|---:|---:|---:|---:|
| [2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/49699389345) | 14.82 / 33.13 | 24.72 / 33.33 | 78.25 | 173.43 | 162 / 11 |
| [2022](https://github.com/XIIIFOX/flutter_vless/actions/runs/49699395179) | 19.54 / 33.13 | 26.79 / 36.54 | 77.09 | 116.53 | 88 / 0 |

No measured wait for socket writability occurred. The
[sender observations](evidence/udp-progress-2026-12-16/windows-sender.csv)
alone cannot distinguish thread scheduling, Python contention and work
inside a socket call. The control moves only the sender into its own
process and checks its closure, clock and completion totals.

| Separate sender | Verified UDP / TCP | Process mean / peak % | ETW mean / peak % | Peak RSS MiB | Max receive gap ms | Incomplete worker windows |
|---|---:|---:|---:|---:|---:|---:|
| [2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/49702236222) | 737,280 / 600 | 6.53 / 16.56 | 11.50 / 15.54 | 78.38 | 74.36 | 1 |
| [2022](https://github.com/XIIIFOX/flutter_vless/actions/runs/49702241693) | 737,280 / 600 | 4.53 / 12.19 | 11.89 / 16.81 | 77.53 | 50.21 | 4 |

Both isolated pilots passed all 36 timing controls and recorded zero
sender pauses above the diagnostic threshold. Both still failed process
worker coverage. Each runner checked 92,160 groups and all completion
timestamps. The matching worker hashes and held load isolate a change
to the test tool. Different virtual machines and timing prevent attributing
the CPU differences to a transport improvement.

Require the strict process threshold on both clocks. In a synthetic
5.000 s QPC interval containing 2.500 CPU seconds, an ordinary clock
delta of 5.015 s gives just 49.85%. That sample must fail. A worker
with missing time still fails coverage on either clock. Legacy results
keep their original reasons after checking both denominators.

### Hour with a shared sender

The original sender shared a process with the consumer. Each real
Wintun test carried IPv6 UDP at 4,096 datagrams/s and all three
concurrent TCP waves completed 200/200 requests. Each CPU value below
covers both the tun2socks and Xray workers. ETW scheduler events cover
all 720 five-second intervals without lost events in these two trials.
Process CPU missed worker time in five intervals on Windows 2022.

| Runner | Delivered / missing | Mbit/s | Process mean / peak % | ETW mean / peak % | Peak RSS MiB | Max gap ms | Failed timing windows |
|---|---:|---:|---:|---:|---:|---:|---:|
| [2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/49700375842) | 14,744,056 / 1,544 | 41.93865 | 20.12 / 34.58 | 20.81 / 29.99 | 73.73 | 381.85 | 6 |
| [2022](https://github.com/XIIIFOX/flutter_vless/actions/runs/49700381090) | 14,745,600 / 0 | 41.94304 | 9.12 / 25.63 | 16.08 / 27.31 | 67.00 | 142.95 | 1 |

The [2025 loss](evidence/udp-progress-2026-12-16/windows-losses.csv)
was one consecutive range of IDs 3,242,664 through 3,244,207. The
sender submitted them from 791.666 to 792.041 seconds. This was
before the first TCP wave. The last sender pause above the logging
threshold ended over 109 seconds earlier. The receiver missed
1,976,320 bytes even though the hourly goodput cleared 41.93 Mbit/s.

The [three checkpoints](evidence/udp-progress-2026-12-16/windows-checkpoints.csv)
counted every datagram at Xray egress, the SOCKS reader, the user
stack write and the adapter write return. Each row repeats the same
1,544 Wintun allocation refusals. Count this once. There were no
checksum, ordering, write or frame errors. The counters account for
the entire deficit. They do not record each overflow ID or establish
why Windows did not make space in the ring sooner.

The [Wintun API](https://git.zx2c4.com/wintun/tree/api/wintun.h)
reports `ERROR_BUFFER_OVERFLOW` when a send allocation cannot fit.
The [implementation](https://git.zx2c4.com/wintun/tree/api/session.c)
checks capacity before advancing the tail. The
[driver](https://git.zx2c4.com/wintun/tree/driver/wintun.c) advances
the head in completion order. In the pinned Go adapter at
`f333402bd9cb`, `NativeTun.Write` skips the frame after this error
and returns the length of the input slice. This explains the success
count. It is unsafe to retry a frame after handing it to the driver.

### Replaying refusal at the adapter

The [optional overlay](../../tool/windows/runtime_udp_ring.py)
preserves the adaptive receiver and the 8 MiB ring. For a three-minute
`checkpointabba-ipv6` run, select `udp_sender_process=true` with
`udp_ring=drop` or `queue`. Both runs inject a refusal **before**
allocation at UDP IDs 61,440, 163,840 and 491,520. Each lasts 376 ms
and applies to all frames on the isolated test adapter, including
concurrent TCP. The trigger checks the calibrated fixture and nonce.
The `native` option enables the queue without injecting a refusal.
The normal build contains neither injection nor the experimental queue.

The [queue](../../tool/windows/udp_ring_queue.go.in) copies frames only
when the first allocation fails or while an earlier frame is pending.
It limits payload storage to 4 MiB and 4,096 frames, with extra storage
for descriptors and allocator overhead. It discards expired frames
after 700 ms. It checks shutdown before ending the underlying session.
Overflows count failed attempts, including retries. The queue separately
counts drops, rejected admissions, terminal errors, cancelled entries
and expirations. A successful test requires a drained queue, exact
end-to-end verification and independent checks of all three pulse times.
The time in `recovery_*_us` ends at the first new allocation attempt.
Delivery is measured separately. Queue totals span the adapter, while
`lost_at_ring` counts only the marked UDP flow. All three injected
IDs coincide with phase A. The exporter keeps both arms and all peaks
but omits B minus A estimates for these experiments. Drop and queue
run on different virtual machines.

In the local Go 1.23.1 race test, two simulated 376 ms refusals each
recovered all 1,544 frames in order with peak payload storage of
2,050,432 bytes. Oldest frame ages reached 438.18 and 437.08 ms.
This tests the queue in isolation. Sustained refusal can exhaust both
the time and memory limits.

The [one-second ETW checks](evidence/udp-progress-2026-12-16/windows-seconds.csv)
use the original scheduler counters. In two 180 s shared-sender trials
both systems received 737,280 datagrams and 600 TCP responses each.
The [2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/49707729072)
one-second ETW peak was 30.47% and the
[2022](https://github.com/XIIIFOX/flutter_vless/actions/runs/49707733831)
peak was 19.24%. Two and seven process intervals respectively had
incomplete worker coverage. The hourly Windows jobs record five-second
intervals. They cannot exclude a shorter excursion.

| Three injected refusals | UDP lost at ring / total | Mbit/s | Process peak % | ETW peak 1 s / 5 s % | Peak RSS MiB | Max gap ms |
|---|---:|---:|---:|---:|---:|---:|
| [2022 drop](https://github.com/XIIIFOX/flutter_vless/actions/runs/49711434826) | 4,632 / 4,632 | 41.67953 | 33.64 | 29.21 / 28.55 | 75.10 | 379.47 |
| [2022 queue](https://github.com/XIIIFOX/flutter_vless/actions/runs/49711430104) | 0 / 0 | 41.94304 | 14.38 | 20.40 / 19.20 | 74.25 | 378.64 |
| [2025 drop](https://github.com/XIIIFOX/flutter_vless/actions/runs/49711420698) | 4,632 / 6,428 | 41.57736 | 32.81 | 31.11 / 29.77 | 79.20 | 379.17 |
| [2025 queue](https://github.com/XIIIFOX/flutter_vless/actions/runs/49711425365) | 0 / 1,357 | 41.86584 | 58.44 | 25.90 / 24.28 | 80.31 | 378.94 |

Both drop controls lost exactly 1,544 UDP frames in each pulse.
Both [queue trials](evidence/udp-progress-2026-12-16/windows-ring.csv)
delivered all IDs in those three ranges. Windows 2022 drained 5,703
frames with peak payload storage 2,083,121 bytes and maximum age
377.02 ms. Windows 2025 drained 5,688 with 2,080,931 bytes and
376.96 ms. No experiment saw a natural allocation refusal. None
rejected or expired a queued frame. Windows 2022 had one incomplete
worker interval with the queue. These remain short tests.

Windows 2025 had additional loss outside the injected periods. The
drop control missed 1,796 more packets at seconds 115–118. With the
queue, 1,357 packets from seconds 167.142–167.473 were missing.
The adapter had accepted them. During wave three two requests
timed out in TLS handshake, with zero origin receipts. There was no
new pulse after second 120. A successful Wintun submission is
insufficient evidence that the final reader received a frame.

In the Windows 2025 queue trial all ten process intervals at or above
50% were in sender phase A. At the maximum process reading of 58.44%,
ETW showed 23.05%. The five-second interval with the 1,357 losses
was phase B with process CPU 25.63% and ETW 24.28%. The CPU readings
disagree outside this loss interval. Keep the CPU failure. The
pressure test cannot identify the cause of the clock difference.

### One hour with the independent sender

Every row delivered 14,745,600 UDP packets exactly once and in order
at 41.94304 Mbit/s. All four runs completed all 600 TCP exchanges,
with all 720 timing windows confirmed. No injected stalls were used.
The 2022 baseline uses the portable worker. Both new queue trials use
the instrumented worker. No natural Wintun refusal was recorded in
either queue trial. They measure steady operation with the feature
enabled. They do not prove recovery under natural pressure.

| Runner | Process mean / peak % | ETW mean / peak % | Peak RSS MiB | Max gap ms | Incomplete worker windows | Result |
|---|---:|---:|---:|---:|---:|---|
| [2025 baseline](https://github.com/XIIIFOX/flutter_vless/actions/runs/49704135480) | 13.30 / 26.56 | 13.72 / 20.16 | 71.89 | 86.52 | 0 | pass |
| [2025 queue](https://github.com/XIIIFOX/flutter_vless/actions/runs/49711622549) | 13.77 / 23.44 | 14.07 / 20.10 | 73.38 | 93.05 | 0 | pass |
| [2022 portable](https://github.com/XIIIFOX/flutter_vless/actions/runs/49704139749) | 6.01 / 15.31 | 13.00 / 18.65 | 66.73 | 121.51 | 101 | incomplete |
| [2022 queue](https://github.com/XIIIFOX/flutter_vless/actions/runs/49711627235) | 9.38 / 18.13 | 16.41 / 25.17 | 66.52 | 87.16 | 25 | incomplete |

These are whole-hour rates. The five-second minima were 41.55,
40.75, 40.66 and 41.43 Mbit/s in table order. Keep the short dips
and both clocks visible in the [intervals](evidence/udp-progress-2026-12-16/windows-intervals.csv).

### Separating test receiver loss from adapter refusal

The [reader analysis](../../tool/windows/report_udp_reader.py) locates
the first missing send within a recorded gap in verified reads.
For 18 [missing ranges](evidence/udp-progress-2026-12-16/windows-reader-ranges.csv)
accounting for 3,014 of 3,153 unexpected losses on Windows 2025,
the estimated outstanding count was 1,639–1,643 datagrams. The
receiver's 2 MiB buffer represents 1,638.4 payloads or 400 ms at
the target rate. The estimate alone cannot identify where they waited.

Four controlled trials stopped only the final receiver for 376, 490
and 730 ms at seconds 17, 67 and 137. They recorded
[Winsock FIONREAD](https://learn.microsoft.com/en-us/windows/win32/winsock/winsock-ioctls)
before and after each wait. The sender was independent. The adaptive
worker, published Xray and Wintun were unchanged between buffer sizes.
The [pulse records](evidence/udp-progress-2026-12-16/windows-reader-pulses.csv)
show 1,975,040 bytes after the first wait in all four cases.

| Runner | Receiver MiB | Bytes after 490 / 730 ms | Loss | Process / ETW 1 s peak % | Mbit/s |
|---|---:|---:|---:|---:|---:|
| [2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/49713887173) | 2 | 2,097,152 / 2,097,152 | 1,721 | 17.50 / 18.89 | 41.84513 |
| [2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/49713891902) | 8 | 2,579,200 / 3,838,720 | 0 | 69.06 / 25.83 | 41.94304 |
| [2022](https://github.com/XIIIFOX/flutter_vless/actions/runs/49713901513) | 2 | 2,097,152 / 2,097,152 | 1,720 | 10.00 / 18.93 | 41.84519 |
| [2022](https://github.com/XIIIFOX/flutter_vless/actions/runs/49713896648) | 8 | 2,579,200 / 3,828,480 | 0 | 15.00 / 19.91 | 41.94304 |

Both small receivers reached the exact byte ceiling. The original
observer incorrectly required a multiple of 1,280 at saturation. Its
failed flags remain. Version 2 also accepts an exact byte ceiling while
retaining full packet verification. Enlarging the test receiver removed
loss under these waits. It does not fix a Wintun refusal. All four
trials have other failures as well. On Windows 2025 at 8 MiB, one
first-wave TLS handshake timed out and 17 five-second process readings
exceeded 50%. The other three trials had incomplete worker coverage.

## Separate desktop controls

The [source archive receipts](evidence/udp-progress-2026-12-16/desktop-controls.json)
and [export script](../../tool/report_desktop_controls.py) preserve
trials outside the UDP index. The [proxy table](evidence/udp-progress-2026-12-16/proxy-controls.csv)
uses 1 MiB verified responses from two local clients through the published
Windows executable or macOS Xray SDK. It covers explicit direct routing,
random and round robin membership, least load and least ping, including
failure and recovery. Windows uses a separate Wintun exercise for the
whole tunnel. The proxy measurements cover only the proxy process.

| Published [original load](https://github.com/XIIIFOX/flutter_vless/actions/runs/49704717859) | Strategy mean rates Mbit/s | Highest interval CPU % | Peak memory MiB |
|---|---:|---:|---:|
| Intel | 16.26–16.78 | 5.47 | 23.34 |
| Apple Silicon | 16.68–17.14 | 1.77 | 32.86 |
| Windows 2022 | 17.53–17.58 | 5.33 | 25.78 |
| Windows 2025 | 17.52–17.56 | 3.22 | 26.58 |

This test inserts a 60 ms delay after each 64 KiB block. The
[paced variant](../../tool/fixtures/proxy-5mib.patch) changes only the
test fixture in the disposable checkout of consumer `b7ae98ff`.
Each client sends requests for 2.5 MiB/s. The sender spaces each pair
of blocks 25 ms apart. A shared clock paces each pair of requests and
the receiver records gaps between verified data chunks. Each strategy
must deliver 300 MiB over at least 60 seconds with a mean rate of
at least 41.93 Mbit/s. Ten-second CPU samples cannot exclude shorter
spikes. This check is independent of the hour-long tunnel measurements.

The [first paced run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49706562387)
failed two checks. Windows 2022 least ping finished 169 µs early.
On Apple Silicon, the first strategy took 60.023425 s, yielding
41.926671 Mbit/s. This aborted the remaining three cases on that
machine. The log still contains all 300 MiB of verified payload
from the first strategy. The revised fixture checks the monotonic
clock again after each timer wake. The deadline and minimum speed
are unchanged. The table retains partial workflows and marks early
completion and the speed result independently.

The [next check](https://github.com/XIIIFOX/flutter_vless/actions/runs/49707662563)
passed all four strategy tests on each Windows runner. Intel delivered
41.842814 Mbit/s on random, which stopped the remaining cases. The
Apple Silicon job was cancelled before it ran any steps. The
[third revision](https://github.com/XIIIFOX/flutter_vless/actions/runs/49708992390)
paces successive requests on a single clock and keeps testing after a
slow strategy. The four strategies passed on Intel (41.9329–41.9424),
Apple Silicon (41.9403–41.9415) and Windows 2025 (41.9415–41.9420).
Windows 2022 verified the first response at 534 ms, then the five-second
timeout fired before the first CPU interval. This timeout belongs to the
PowerShell process metrics call in the pinned test. No Windows 2022 rate
can be derived from this job. [Incomplete records](evidence/udp-progress-2026-12-16/proxy-incomplete.csv)
distinguish a missing job, a missing sample and an incomplete strategy.

The [repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49711734128)
finished all four strategies on all four systems. Both Windows systems
and Apple Silicon met the speed checks. Intel round robin delivered
41.860845 Mbit/s. Preserve this failure independently of the UDP trials.

The [first](https://github.com/XIIIFOX/flutter_vless/actions/runs/49702234354)
and [second](https://github.com/XIIIFOX/flutter_vless/actions/runs/49704134471)
Windows 2022 [TCP controls](evidence/udp-progress-2026-12-16/tcp-controls.csv)
each sent three waves of 200 requests on each transport. A request
contains 5,120 bytes and the reply contains 8,192 checked bytes. The
origin deliberately waits 320 ms. Each of the 3,600 exchanges succeeded
but took at least one second including stream closure. These runs
record total lifetimes. They cannot establish where the delay occurred.

| VLESS transport | First / second load peak CPU % | Peak RSS MiB | Median of wave medians ms, first / second |
|---|---:|---:|---:|
| WebSocket TLS | 9.69 / 19.06 | 76.36 | 1,344 / 1,344 |
| XHTTP H2 TLS | 14.86 / 13.79 | 85.99 | 2,329 / 2,344 |
| Raw REALITY Vision | 16.20 / 17.50 | 78.78 | 2,344 / 2,344 |

The [next Windows 2022 trial](https://github.com/XIIIFOX/flutter_vless/actions/runs/49706739367)
records [each stage of every exchange](evidence/udp-progress-2026-12-16/tcp-control-phases.csv).
The following values are medians, in milliseconds. Each row represents
600 exchanges with one origin receipt each. The wait for EOF begins
after verification of the full response body. The separate `close_ms`
field measures local cleanup.

| Transport | Connect | TLS | Headers | Body | EOF | Full lifetime |
|---|---:|---:|---:|---:|---:|---:|
| WebSocket TLS | 16.00 | 5.93 | 321.30 | 0.05 | 1,000.27 | 1,344.15 |
| XHTTP H2 TLS | 16.55 | 3.17 | 321.44 | 0.05 | 2,000.45 | 2,342.20 |
| Raw REALITY Vision | 0.78 | 9.47 | 322.07 | 0.09 | 2,000.80 | 2,334.65 |

All 1,800 exchanges took less than one second when excluding just the
wait for EOF. This identifies the slow stage. It does not establish
which peer or policy is responsible for both seconds on XHTTP or
REALITY. Do not remove the EOF test or shorten a global policy timer.

The [Windows 2025 run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49706760975)
completed 1,800 exchanges. After XHTTP load, Go heap analysis at
`natural_end` exceeded 30 seconds. The measurement retains that failure
and does not assert cleanup. In the [repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49709883191)
XHTTP and REALITY each completed 600 exchanges and the XHTTP profiles
completed. WebSocket stopped after its first wave. Of 200 attempts,
184 completed and 16 exceeded the six-second connect timeout. The
client did not record a local tuple on those failed attempts. Neither
the previous port reuse nor a specific layer of Wintun can be inferred
from them.

The [Windows 2022 peer comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/49710298977)
keeps 40 client slots, the six-second timeout and the same client policy.
Only the local server's Freedom `uplinkOnly` changes. The table shows
the median EOF wait of completed exchanges. Ratios use actual attempts.

| Transport | Peer 1 s, replies | EOF ms | Peer 2 s, replies | EOF ms |
|---|---:|---:|---:|---:|
| WebSocket TLS | 199/200 | 1000.30 | 600/600 | 1000.22 |
| XHTTP H2 TLS | 600/600 | 2000.50 | 600/600 | 3000.46 |
| Raw REALITY Vision | 199/200 | 2000.82 | 600/600 | 3000.72 |

Both incomplete first waves had one TLS handshake timeout. The
additional second at the server tracked a roughly one-second increase
in the XHTTP and REALITY EOF medians. WebSocket showed no such shift.
This identifies a server contribution to closure in the measured
profiles. It does not explain the earlier connect or handshake failures.

The [identical Windows 2022 repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49711412121)
completed all 3,600 attempts and verified both directions. The three
median EOF changes were again about 0 ms, +1,000 ms and +1,000 ms,
respectively. This confirms the effect on closure. The first run's
two handshake failures remain in the index.
The [third series](https://github.com/XIIIFOX/flutter_vless/actions/runs/49713879731)
also completed all 3,600 attempts.

## Hosted macOS

The runner executes the instrumented forwarding path on loopback.
There is no installed Network Extension in this test. CPU subtracts
the origin and client load threads from process time. RSS covers the
whole harness. The reader pauses after 32,768, 98,304 and 196,608 packets.
The requested waits were 60, 85 and 115 ms. Actual waits vary with
scheduling and are preserved in [reader_ns](evidence/udp-progress-2026-12-16/macos-trials.csv).
The guard stops the writer at 128 outstanding socket packets. Once
HEV verifies progress to 64, the next wait has its own 200 ms deadline.
Spurious wakes do not extend the deadline.

| Limit | Host | IP | Lost without / with guard | Guard CPU mean / raw peak % | Guard Mbit/s | Guard gap ms |
|---|---|---|---:|---:|---:|---:|
| [256](https://github.com/XIIIFOX/flutter_vless/actions/runs/49699656686) | Intel | v4 | 337 / 0 | 20.11 / 28.92 | 41.939 | 180.15 |
| 256 | Intel | v6 | 564 / 0 | 21.62 / 34.74 | 41.944 | 191.78 |
| 256 | arm64 | v4 | 623 / 0 | 7.04 / 38.21 | 41.940 | 394.99 |
| 256 | arm64 | v6 | 498 / 0 | 6.23 / 6.65 | 41.942 | 216.76 |
| [64](https://github.com/XIIIFOX/flutter_vless/actions/runs/49699651117) | Intel | v4 | 537 / 0 | 22.87 / 31.52 | 41.944 | 222.42 |
| 64 | Intel | v6 | 697 / 0 | 22.15 / 27.92 | 41.944 | 141.22 |
| 64 | arm64 | v4 | 721 / 20 | 9.32 / 10.67 | 40.551 | 201.55 |
| 64 | arm64 | v6 | 676 / 0 | 8.99 / 10.44 | 41.936 | 172.80 |

All eight controls lost packets. The unguarded Intel IPv6 run at 64
peaked at 81.07%. At 256 the guarded arm64 IPv4 peak of 38.21% is a
short edge interval. The largest full-window reading was 8.15%.
Each arm ran only one minute. The 64-packet arm64 IPv4 candidate missed
IDs 197420–197439. The first Xray read, dispatch and peer write counts
all stopped at 245,741 including one setup packet. All 5,418 native
spill writes were received. Loss therefore preceded the first measured
Xray read. The host UDP full-buffer counter rose by 20. A host counter
cannot identify a particular socket.

The [next 64-packet comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/49702451322)
read back the receive buffer on the first eligible loopback origin
socket. Both arms requested 1,048,576 bytes in place of 786,896 and
confirmed that exact value. A second eligible socket, a failed readback
or a smaller grant invalidates the comparison. The production defaults
are unchanged.

| Host | IP | Lost without / with guard | Guard CPU mean / raw peak % | Guard Mbit/s | Guard gap ms |
|---|---|---:|---:|---:|---:|
| Intel | v4 | 177 / 0 | 24.02 / 30.53 | 41.943 | 149.28 |
| Intel | v6 | 988 / 0 | 23.38 / 36.95 | 41.941 | 153.25 |
| arm64 | v4 | 937 / 0 | 9.63 / 21.61 | 41.938 | 229.22 |
| arm64 | v6 | 1020 / 0 | 8.49 / 9.31 | 41.944 | 121.68 |

The guarded arm64 IPv4 case received all packets during reader delays of
209, 209 and 229 ms. Those waits exceeded the 67, 168 and 202 ms in the
run missing 20 packets. This supports the receive queue hypothesis.
Scheduling and offered burst shapes differed across runs, so a single
pair cannot establish that the buffer increase alone fixed the loss.

### One-second sampling and the Intel peak

The [180 s IPv4 pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/49702446483)
used 256 queue slots and the ordinary receive buffer. Both jobs received
737,280 packets. The [full interval log](evidence/udp-progress-2026-12-16/macos-soak-intervals.csv)
keeps both sample widths. Intel averaged 26.80%, reached 34.24% over
five seconds and **50.002144%** in the 171st second. The failed interval
lasted 1.000161 s. The Apple Silicon pilot averaged 6.80%, with peaks
of 8.88% over five seconds and 10.82% over one second.

The [peak comparison](evidence/udp-progress-2026-12-16/peak-49702446483.json)
uses the original counters and independent runner samples. In the Intel
peak there were no GC cycles, GC assists, writer waits, native spills or
injected pauses. The number of packets per reader call fell to 2.12 from
5.93 in 110 similar intervals. There were 1,307 single-packet dispatches
against a median of 47.5 and 1,370 queue heads against 382. HEV CPU rose
to 9.19%. The remaining 40.81% includes the bridge and Go runtime. The
independent socket and hash tasks did not slow in this second. They sample
only part of the host's work. Thread scheduling remains a possible
contributor to the smaller groups.

An opt-in `credit-pilot-gather-ipv4` test keeps the same Swift sender.
After 32 packets arrive within 20 ms, a singleton 1,280-byte response
followed by EAGAIN may trigger one additional nonblocking drain outside
the first read callback. The reader requests 50 µs of sleep before this
retry. Actual suspension can be longer. The timer never holds the
descriptor or the native queue lock. Suppress further retries for 64
packets after an empty retry or an elapsed time above 1 ms. The timer
is disabled for the ordinary path. Compare actual delay, speed, latency,
CPU, assembly of groups and losses before considering further use.

The [gather pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/49705140146)
failed on Intel. The per-second measurements include 16 CPU readings
at or above 50%. The 7th five-second interval reached 50.53%. That
failure also caused the aggregate channel receipt check to fail.
The original channel table itself lists just the CPU violation.
The endpoint verified all 737,280 datagrams on each runner. Preserve
the raw failure flags. Keep the extra read disabled by default.

| Pilot | CPU mean / one-second peak % | Mbit/s | Latency p50 / p95 / p99 ms | Retries with packets / total | Longest retry ms |
|---|---:|---:|---:|---:|---:|
| Intel control | 26.80 / 50.002144 | 41.9423 | 0.7 / 1.6 / 7.8 | — | — |
| Intel gather | 37.59 / 62.74 | 41.9431 | 0.9 / 2.3 / 12.3 | 4,898 / 7,861 | 12.29 |
| Apple Silicon control | 6.80 / 10.82 | 41.9423 | 0.4 / 1.2 / 4.8 | — | — |
| Apple Silicon gather | 9.15 / 13.57 | 41.9417 | 0.5 / 1.7 / 5.5 | 6,757 / 8,842 | 5.94 |

These are different virtual machines. The Intel control task measuring
socket operations took 629 µs at the median in the original job, 773 µs
in the gather job and 1,624 µs in the second of its 62.74% peak. The
corresponding hash measurements were 1,552, 2,044 and 3,483 µs. A
comparison between hosts cannot assign this difference to the change.

The [matching script](../../tool/fixtures/intel_attribution/hour_match.py)
selects pairs from the same minute with similar traffic, GC counts,
timer delays and control costs. It compares upper and lower quartiles
of read calls per packet without selecting by CPU. In the
[control](evidence/udp-progress-2026-12-16/match-49702446483.json),
13 of 14 matched Intel pairs used more CPU with smaller batches
(median +8.71 percentage points). Shifting CPU by five seconds in
the same pairs gave 7 of 14 and +0.82 points. The
[gather records](evidence/udp-progress-2026-12-16/match-49705140146.json)
also track single reads converted to groups. Matching is diagnostic.
It cannot establish causation or reduce the measured peak.

### Alternating tests on each host

The [ABBA comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/49708357426)
ran four three-minute jobs in order on each host. A used the credit
guard and B additionally enabled gather. The
[replayed counters](evidence/udp-progress-2026-12-16/abba-49708357426.json)
retain each leg's observed results and missing comparison receipts.

| Host | A1 mean / peak % | B1 mean / peak % | B2 mean / peak % | A2 mean / peak % |
|---|---:|---:|---:|---:|
| Intel | 34.22 / 61.55 | 37.31 / 72.87 | 38.81 / 65.43 | 43.09 / 71.31 |
| Apple Silicon | 8.76 / 22.91 | 11.50 / 81.65 | 11.54 / 19.18 | 10.98 / 17.62 |

Intel received every packet. There were 107 one-second readings at
or above 50%. Opposite signs of the two differences in the mean give
no consistent improvement with gather. On Apple Silicon the high B1
reading came from the final 2.631 ms with 80 packets. The largest full
second was 22.23%. A2 lost 110 packets before the first Xray read
immediately after the third HEV delay of 269.72 ms. The host full-buffer
counter rose by 110. Both ABBA comparisons failed.

### An hour on the guarded forwarding path

The [credit-hour trial](https://github.com/XIIIFOX/flutter_vless/actions/runs/49702817775)
failed on both hosts. This diagnostic IPv4 path is separate from the
installed macOS VPN extension. Deliberate reader delays occurred near
seconds 8, 24 and 48. The much later events require separate analysis.

| Host | Mean / 1 s / 5 s CPU % | RSS peak MiB | Mbit/s | Longest gap ms | Lost before Xray / before HEV / in HEV |
|---|---:|---:|---:|---:|---:|
| Intel | 28.47 / 107.16 / 87.76 | 36.14 | 41.91042 | 1007.36 | 2520 / 593 / 92 |
| Apple Silicon | 17.35 / 32.15 / 23.45 | 39.25 | 41.91778 | 1195.13 | 136 / 488 / 0 |

The [stall replay](evidence/udp-progress-2026-12-16/stall-49702817775.json)
reconciles all 3,205 and 624 missing packets. A native UDP send can
succeed while its reader never receives the frame. Outstanding counts
then remain positive and the rolling SHA-256 proof cannot reconcile.
The diagnostic bridge stays on its socket path until teardown. It must
never acknowledge an unseen frame just to clear this state. On Intel,
3,071,519 consecutive reads used the socket after the change around
second 2,852. On Apple Silicon that count was 13,579,576 after the
change near second 287. Excluding the first minute and five seconds
on each side of the change, Intel CPU rose from 24.36% to 43.74%
and Apple Silicon from 9.90% to 18.00%.

The longest Intel gap came at seconds 595–600. An independent timer
ran 1,014.83 ms late near second 1,610. At the CPU peak near second
3,016 a GC cycle accounted for 0.50 percentage points and HEV used
27.83%. Independent socket and hash costs reached 2,812 and 3,750 µs
against medians of 751 and 1,601 µs. Host contention and the expensive
fallback both matter. The peak interval lasted 998.4 ms. A separate
1.556 s sample failed the clock check. Preserve all 184 short and 23
five-second threshold violations. The ten-minute median Go live heap
remained about 2.16 MiB on Intel and 1.80–1.83 MiB on Apple Silicon.

The [shared clock replay](../../tool/fixtures/intel_attribution/spill_stall.py)
also checks 100 ms bins between verified packets. A gap of at least
one second requires at least nine entirely empty bins because the two
edge bins together contain less than 200 ms. Each host had exactly one
such interval. The measured gap durations above include the edges.

| Host | Empty verification bins (s) | Packets in completed send groups | Bins with sends | Verified in next 100 ms | First missing ID's send bin (s) |
|---|---|---:|---:|---:|---:|
| Intel | 599.0–599.9 | 320 | 3 of 9 | 325 | 602.1–602.2 |
| Apple Silicon | 284.6–285.7 | 368 | 5 of 11 | 40 | 286.2–286.3 |

Both senders slowed and still completed some sends while verification
was silent. The first permanently missing ID in each log belongs to
a later group. A total stop of the generator cannot explain the whole
interval. These clocks alone cannot distinguish delayed verification
in the test client from delayed forwarding. The Intel five-second
window averaged 25.00% CPU with no GC cycle or guard expiry.

The opt-in extended guard gives the reader a single 750 ms deadline
instead of 200 ms. It keeps the same 128/64 high and low watermarks.
Only actual reads permit re-entry. A full deadline is a recorded
failure. This tests prevention of an irreversible spill. It cannot
recover a datagram already lost and may move pressure upstream.
Loopback tests cover a 350 ms stall followed by verified drain, a
full timeout and receiver retirement under memory and thread sanitizers.

### Extended reader deadline on the diagnostic adapter

The [Apple Silicon IPv4 pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/49771749952)
received 737,280 of 737,280 packets in 180.008 s at 41.94114 Mbit/s.
The longest gap was 240.54 ms, peak RSS was 36.69 MiB and mean CPU
was 6.60%. The largest full second reached 20.66%. The last 64 packets
fell in a 4.366 ms fragment at 54.13%. Both clocks include this same
tail. The CPU and channel checks remain failed. Full Xray volume and
matching HEV output were independently verified.

The Intel job stalled while checking out the consumer revision. The
[first Intel retry](https://github.com/XIIIFOX/flutter_vless/actions/runs/49774203702)
failed in the unguarded socket test before starting the workload.
Neither attempt supplies Intel performance data. The old test requested
one more socket read even if all 519 native datagrams had arrived.
The assertion alone cannot establish how many had arrived on that host.
The revised test checks re-entry after complete ordered delivery and
keeps a separate 128 KiB negative control that must lose packets.
All 29 modes passed locally with ASan/UBSan and again with TSan. The
small socket received 97 of 519 packets with and without the expired
20 ms guard. This deliberately frozen reader is separate from the
750 ms workload.

The [next Intel attempt](https://github.com/XIIIFOX/flutter_vless/actions/runs/49775509269)
observed 391 of 519 frames in the 512 KiB unguarded control and passed
that check. The original cumulative 20 ms guard then failed its expected
resume count. No expiry counters were logged at that assertion. This
attempt also produced no throughput or CPU measurements. Subsequent
jobs retain the error counters, run all independent socket cases and
measure delivery before the socket checks. Both steps can fail the job.

The [independent Intel pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/49776466373)
passed the 180 s traffic step. It verified all 737,280 datagrams in
order at 41.94334 Mbit/s, with no duplicate, malformed or unsent data.
Mean CPU was 21.38%. The peak was 49.24% over 1.007 s near second 133
and 28.52% over five seconds. The one-second peak contained no GC
cycle, spill send or guard wait. Peak RSS was 31.79 MiB. Maximum
receive and send gaps were 220.59 and 220.94 ms. Fifteen of 36
five-second windows were below target, reaching 39.56 Mbit/s.

| Pilot | Native frames sent / seen | Spill episodes started / recovered | Waits / resumed | Longest wait ms |
|---|---:|---:|---:|---:|
| Apple Silicon | 1,936 / 1,936 | 3 / 3 | 13 / 13 | 144.31 |
| Intel | 1,974 / 1,974 | 5 / 5 | 21 / 21 | 90.24 |

These are the last `FV_SPIKE` Go counters from the two archived
workload logs. Both had zero pending frames, expiries and cancellations.
Neither exercised the added time beyond the original 200 ms deadline.
The pilots cannot establish that the longer deadline prevents the
hourly failure.

The Intel workflow failed two of 29 independent socket checks.
`pressure64-guard` observed an expiry before the test reader confirmed
the start of the 20 ms wait. The 200 ms `credit-775` case missed an
expected resume. Its assertion did not record the expiry count.
The extended timeout, stalled drain and close checks all passed.
Attributing both failures to runner scheduling would require evidence
from the waiting and receiving threads on the same clock.

## Recheck the index

Use the committed CSV sources to reproduce the joins without device
identifiers, app data, server credentials or local signing material.

```sh
E=doc/release/evidence
A="$E/udp-progress-2026-12-16"
for report in trials hours
do
  python3 -B "tool/report_udp_${report}.py" "$E/sustained-2026-12-16" \
    "$E/udp-attribution-2026-12-16" --progress-dir "$A" --out "$A" --check
done
python3 -B tool/report_udp_trends.py "$A" --check
python3 -B -m unittest discover -s tool -p 'test_report_udp_*.py'
python3 -B -m unittest discover -s tool -p 'test_report_desktop_controls.py'
```
