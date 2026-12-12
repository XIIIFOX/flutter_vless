# VPN forwarding and CPU regression checks

The [macOS investigation](macos-hev-forwarding-and-cpu.md) records the
reproductions and measured results through the start of this follow-up.
Preserved source and reports can be recovered from test-branch checkpoint
`588fdd3cd7b578fab7ac24c1e88cccbc68e918d1`.

[Machine-readable baselines](evidence/vpn-performance-2026-12-04.json) preserve the comparable counters.

For the new runtime pins, see the [release verification](#released-runtimes-in-example).
For the earlier builds, see the [connection and recovery table](#first-connection-repeat-connection-and-active-load),
the [sustained load table](#sustained-forwarding-checkpoints-by-platform)
and the [controlled spike comparison](#memory-pressure-after-connection).

## Short TCP connection bursts on 10 December

Example 151 on an M5 recorded 202 external TCP establishments in the twenty
seconds from 19:43:30 to 19:43:50 Moscow time. The median lifetime among
179 socket summaries in that interval was 321 ms. The extension's physical
footprint rose from 42.64 to 55.63 MiB during the burst and reached 59.70 MiB
by 19:44:23. Traffic continued. The rise after 19:44:06 came at a lower
connection rate. The extension had no heap profile for either interval.

The regression offers ten new TCP connections per second for twenty seconds,
three times in one worker generation. Each exchange checks 5,120 request bytes
and 8,192 response bytes. The local origin holds each exchange for 320 ms.
The 5, 30 and 60 second cooldown observations distinguish transient allocations
from memory retained into the next burst. Payload sizes are fixture values.
The field log measured bytes at the external TCP layer.

On the two hosted Macs, clients and the REALITY peer run outside the process
under measurement. The process contains the production Swift packet bridge,
a dedicated kernel utun, Xray and HEV. It measures Darwin physical footprint,
RSS, malloc, Go runtime memory, last-GC live heap and cumulative GC CPU time.
Counters inside HEV separately record constructed and destroyed TCP sessions
and their live ring buffers. The packet capture counts handshake and close
events only on the owned REALITY endpoint. The signed Network Extension and
the Flutter UI are outside this fixture.

The published Xray run observes natural behavior. A second build from the r2
source adds Go memory classes and sampled heap profiles. It runs GC, returns
unused Go pages to the OS, then requests Darwin malloc pressure relief, all
after the final natural checkpoint. A separate process supplies a zero-traffic
post-GC heap profile. These interventions are restricted to the test.
Xray runtime memory is Go's total mapped runtime memory less released heap
pages. Physical footprint, RSS, malloc and Go counters describe overlapping
memory and must not be added together.

The short-connection jobs use the performance branch
`fr/macos-connected-progress-cpu`. A push affecting the corresponding
fixture runs the platform regression. On GitHub Actions the CI manual scopes
are `macos-tcp-churn`, `ios-tcp-churn` and `android-tcp-session-churn`.
For Android select all three transports, a 600-second fixture allowance and
consumer `b7ae98ffa8b56822d889fdfdb7728025785d29f5`. For Windows select
`wintun-transports`, the published core and `tcp_churn=true` in the Windows
runtime workflow. The macOS regression also checks for a single late
field-sized peak, persistent growth after one burst, and cumulative growth
from the first cooled burst. The threshold is 17.06 MiB.

### One hour at the field video rate, with short TCP connections after warmup

The [replay profile](../../tool/fixtures/macos_video_field_profile.json)
contains 720 five-second budgets derived from the first hour of the signed
Example 151 capture. They sum to 5,918,985,642 bytes down and 196,709,143
bytes up. Each direction is paced and verified independently. The profile
marks 9.964 seconds of missing counter deltas around the manual server switch.
Only measured bytes are offered in the affected windows. One synthetic TCP
stream stays open through the switch interval. This reproduces the traffic
shape while keeping the diagnostic process and peer constant.

The fixture adds 200 short TCP exchanges at each of 55:00, 57:00 and 59:11
with video still running. It samples physical footprint, RSS, malloc, Go and
HEV every second. A minute of natural drain follows the hour. The reference
is a **17.06 MiB physical-footprint increase in 50 seconds** in the M5
extension. Baseline-to-peak changes, cumulative growth from before the first
wave and the largest warmed 50-second change are reported separately.

Each capture pairs Mach VM region counters with a sampled Go heap profile.
Fixed snapshots cover the cold process, the 20-minute warmup, five-minute
checkpoints and the moments just before and midway through each late wave.
Additional snapshots trigger at 4, 8, 13 and 17.06 MiB of growth. The capture
records its own elapsed time and immediate footprint change. Forced GC and
page return run only after the final natural checkpoint. The two hosted
processes use the same r2 diagnostic SDK and the production packet bridge
with a kernel utun and instrumented HEV.

To repeat from the performance branch, dispatch the CI workflow with
`validation=macos-video-churn`. That path builds a fresh universal diagnostic
SDK from pinned r2 source and tests both architectures. The archived results
below used the previously built universal SDK verified by SHA-256.

#### Intel and UDP follow-up on 13 December 2026

The [diagnostic report](macos-intel-udp-diagnostics.md) separates the
loopback port conflict from interrupted HEV reads. Both architectures passed
the final UDP matrix. The two Intel hours delivered all bytes at 41.94 Mbit/s
and kept every five-second residual CPU measurement below 50%. Each had
one gap above one second. A separate three-minute control reached 52.36%.
The HEV changes are candidates on the performance branch. The release is
still on hold.

#### Follow-up on 12 December 2026

**Hold the Flutter release.** [PR 32](https://github.com/XIIIFOX/flutter_vless/pull/32)
passed its [11 scheduled checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/49004079029).
The independent measurements below include timing and UDP failures. The
consumer candidate is `f5ed9874`, Example 151. The Xray and HEV checksums
and the Swift bridge hash agree on both architectures. The Release build is
unsigned. The traffic tests run with the resolved libraries in a dedicated
process. Its utun adapter and diagnostics contribute to process CPU.

The [variable-rate replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/49003891949)
on `c78276c5` used the same 720 budgets, universal r2 diagnostic SDK and
three TCP waves as the original hour. The sampler now reads task footprint
and writes the Go profile at the checkpoint. A separate serial worker walks
the VM map. Its thread CPU and start/end times are recorded. No timing
tolerance was relaxed. The [CPU report](../../tool/report_macos_video_cpu.py)
keeps the original pass or fail result even when inspecting failed runs.

| Runner | Mean CPU | Peak 1 s / 5 s | Peak 1 s / 5 s outside profiles + 5 s | Max RSS MiB | Largest warmed 50 s footprint increase MiB | Max sender delay s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon, pass | 5.66% | 39.32% / 31.74% | 36.97% / 31.74% | 40.14 | +1.55 | 0.425 |
| Intel, timing failed | 14.35% | 191.21% / 169.40% | 123.90% / 88.91% | 33.45 | +5.46 | 3.447 |

Both runs verified 5,918,985,642 video bytes down and 196,709,143 up with matching hashes, plus 600 short exchanges and EOF at both endpoints. All 601 HEV sessions closed. No reset preceded the first FIN. This tests application integrity on the hosted path. Neither test measures packet loss on a public network.

| Runner | CPU first / last 20 min | CPU during 3 waves | Completed Go cycles | Peak HEV sessions | Footprint change at field time (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | 7.12% / 4.06% | 12.19% / 11.37% / 7.76% | 108 | 5 | +0.06 |
| Intel | 18.18% / 10.23% | 42.81% / 27.61% / 20.81% | 105 | 45 | +0.95 |

CPU is percent of one logical core. Five-second windows slide every second.
The unfiltered peaks include the memory profiler. The second pair omits
windows overlapping the profiler or the next five seconds. Intervals outside
0.75–1.25 s or 4.5–5.5 s are counted separately. The full-hour mean includes
all CPU time. Thread time overlaps user and system time.

On Intel, the largest sample gap fell to 1.78 s. At 20:00 the background VM
walk still consumed 11.24 CPU seconds over 11.26 s of wall time. The 169.40%
five-second process peak overlaps that walk. The peak outside diagnostics
was 88.91% at 05:09, including 66.07% system time. HEV used 23.62% over
the same interval. The 05:10 and 15:15 windows measured 81.10% and 62.80%.
Of 105 overlapping five-second windows above 50% outside diagnostics, 84
were in the first 20 minutes, one in the last 20 and none in the last five.
Packet rate and process CPU rise together. The data do not demonstrate a
late GC runaway or a universal 50% ceiling.

At 55:01.3 both video senders ran late by 3.43–3.45 s, following waits
of 1.84 s in their respective async drains. The first wave missed the launch
schedule by up to 3.32 s. The prior VM walk ended at 54:59.625 and the next
profile started after 55:06. The driver catches up on missed absolute launch
deadlines. HEV's high-water counter reached 45 simultaneous sessions. The
highest one-second observation was only 26. This is a timing failure and a
useful overload sample. It cannot be counted as a steady 10 connections/s.

| Intel observation | Footprint MiB | Go runtime MiB | Last-GC live heap MiB | HEV live |
| --- | ---: | ---: | ---: | ---: |
| 54:59 pre-wave | 15.54 | 12.14 | 1.77 | 1 |
| 55:05 catch-up | 17.94 | 14.55 | 2.46 | 26 |
| 55:06 profile | 20.49 | 16.93 | 3.73 | 19 |
| 55:08 peak | 20.83 | 17.69 | 3.64 | 5 |
| 55:10 mid-wave | 17.17 | 13.12 | 2.07 | 4 |
| After natural drain | 17.74 | 13.50 | 2.64 | 0 |
| After forced GC | 15.76 | 11.51 | 1.71 | 0 |
| After page return | 14.54 | 10.28 | 1.71 | 0 |

From 54:59 to 55:08, Go runtime memory rose by 5.55 MiB. At 55:08 HEV
rings occupied only 0.31 MiB. The sampled Go heap difference from the
pre-wave capture to the 4 MiB trigger included approximately 0.50 MiB
each in cancellation contexts and uTLS traffic key setup. These samples
are estimates and do not identify every resident page. Physical footprint
fell by 3.66 MiB in the next two seconds during normal forwarding, long
before diagnostic GC. The rise is consistent with transient connection
pressure. Its size and lifetime differ from the signed M5 observation.
The cause of the original 17.06 MiB rise remains unresolved.

##### Release Example connections

The [reconnect series](https://github.com/XIIIFOX/flutter_vless/actions/runs/49004556741)
used twelve pairs of ten-second transfers per completed run. Each phase
verified 52,428,800 bytes. CPU is duration-weighted mean / five-second max.
Trial 7 in Intel attempt 3 had one 6.254 s interval. Its reported peak
in the reconnect row comes from a different, normal-duration interval.
Residual CPU removes only synthetic client and generator thread time. It
includes the utun adapter. The aggregate rate uses all twelve durations.

| Run | Phase | Mbit/s | Residual mean / peak | Whole mean / peak | Peak RSS MiB | Longest gap ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | first connection | 41.842 | 9.24% / 11.87% | 11.70% / 14.91% | 35.62 | 730.2 |
| Apple Silicon | reconnected | 41.828 | 9.11% / 11.00% | 11.52% / 13.53% | 36.55 | 237.4 |
| Intel 1 | first connection | 41.796 | 30.71% / 51.11% | 37.32% / 65.71% | 23.76 | 173.3 |
| Intel 1 | reconnected | 41.826 | 28.84% / 31.18% | 34.77% / 37.63% | 24.63 | 128.8 |
| Intel 3 | first connection | 41.869 | 35.41% / 76.90% | 44.51% / 98.63% | 23.81 | 189.2 |
| Intel 3 | reconnected | 41.405 | 30.19% / 41.62% | 36.95% / 51.81% | 24.39 | 1941.2 |

In the first Intel run, pair 2 delivered the first transfer at 41.324 Mbit/s,
outside the 1% tolerance around 41.94304. Both five-second windows exceeded
the residual CPU limit at 51.11% and 50.32%. No completed GC cycle, bridge
backpressure wait, TCP retransmit or out-of-order byte was recorded during
that transfer. System CPU averaged approximately 47.5% across these windows,
versus 26.8% for the other first connections. The synthetic client and
origin also used more CPU. These counters do not isolate a product cause.
The CPU check now reports all offending windows even if throughput also
fails. Its regression test contains the two original CPU readings.

Intel attempt 2 built the expected binaries, then timed out in the IPv4
UDP check before TCP testing. The origin verified and submitted all 3972
bytes of its reply. The reverse UDP packet did not pass the receiver's
checks within five seconds. This attempt has no TCP result.

On [Intel attempt 3](https://github.com/XIIIFOX/flutter_vless/actions/runs/49004556741/attempts/3)
the CPU peaks in the first three first-connect phases were 58.02%, 76.90%
and 60.78%. No Go GC cycle completed in any of those phases. The 76.90%
sample lasted 4.93 s. The whole process used 98.63% including 86.3% in
system time and the HEV thread used 17.27%. These figures overlap.
On reconnect 7 the client paused within block 623 for 1.941 s, reducing
that transfer to 37.19 Mbit/s. The utun adapter also recorded 1.936 s
between completed writes. No send retry, completed GC cycle or client
TCP retransmit was observed. This narrows the gap to forwarding or
scheduling before completion of the next utun write. It does not identify
the responsible component. There was no crash, all bytes arrived and
the worker stopped cleanly. Rechecking all windows catches trials 1
and 3 even when their ten-second averages pass.

##### Maximum-size UDP replies

Each test used a fresh Xray and HEV process, a single application datagram and a five-second reply deadline. FakeDNS cases resolved the address first. IPv4 replies carried 3972 bytes and IPv6 replies 3952. The first run used full-size requests. Every fourth request in the second run was 32 bytes. Each cell shows successful exchanges / attempts.

| Run | Runner | Go policy | IPv4 | IPv6 | FakeDNS A | FakeDNS AAAA | Total |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| [49009630486](https://github.com/XIIIFOX/flutter_vless/actions/runs/49009630486) | Apple Silicon | 30 MiB / 10 | 30/30 | 30/30 | 30/30 | 30/30 | 120/120 |
| [49009630486](https://github.com/XIIIFOX/flutter_vless/actions/runs/49009630486) | Apple Silicon | 192 MiB / 100 | 30/30 | 30/30 | 29/30 | 30/30 | 119/120 |
| [49009630486](https://github.com/XIIIFOX/flutter_vless/actions/runs/49009630486) | Intel | 30 MiB / 10 | 30/30 | 30/30 | 30/30 | 30/30 | 120/120 |
| [49009630486](https://github.com/XIIIFOX/flutter_vless/actions/runs/49009630486) | Intel | 192 MiB / 100 | 30/30 | 30/30 | 30/30 | 30/30 | 120/120 |
| [49010908312](https://github.com/XIIIFOX/flutter_vless/actions/runs/49010908312) | Apple Silicon | 30 MiB / 10 | 80/80 | 80/80 | 80/80 | 80/80 | 320/320 |
| [49010908312](https://github.com/XIIIFOX/flutter_vless/actions/runs/49010908312) | Apple Silicon | 192 MiB / 100 | 80/80 | 80/80 | 80/80 | 80/80 | 320/320 |
| [49010908312](https://github.com/XIIIFOX/flutter_vless/actions/runs/49010908312) | Intel | 30 MiB / 10 | 80/80 | 80/80 | 80/80 | 80/80 | 320/320 |
| [49010908312](https://github.com/XIIIFOX/flutter_vless/actions/runs/49010908312) | Intel | 192 MiB / 100 | 80/80 | 80/80 | 80/80 | 80/80 | 320/320 |

The fixture originally used the mobile Go policy (30 MiB, GOGC 10).
The release workflow now requires the desktop policy (192 MiB, GOGC 100)
for its UDP probe. Both policies remain in the separate repeat matrix.
In the first series, Apple Silicon trial 28 with FakeDNS A on the desktop
policy timed out despite an exact origin request and a successful send
of 3972 bytes. HEV and the bridge each reported two downlink packets,
the bridge queue was empty and a 64-byte unmatched packet was pending.
The original receipt lacks header information. Its length alone cannot
establish whether it was related control traffic or an invalid reply.
A follow-up diagnostic identifies IP versions and ICMPv6 types even in
IPv4 tests. The later 1280 successful exchanges leave the cause of the earlier
timeouts unresolved. Both policies saw a timeout across the two fixtures. UDP failures in
the Release setup are counted separately from these controlled series.

##### Standalone TCP waves without video

Each run completed three 20-second waves of 10 connections per second
with the published r2 Xray and instrumented HEV. Each wave returned to
zero live sessions and zero allocated ring bytes at the 60-second
checkpoint. Values follow the three waves in chronological order.
CPU covers the whole fixture during a wave. The iOS simulator measurement
starts at the first burst sample and ends at the start of idle. It does
not establish CPU or memory limits for an installed iPhone extension.

| Run | Runner | Mean CPU per wave (%) | Peak footprint per wave (MiB) | Footprint after each 60 s drain (MiB) |
| --- | --- | ---: | ---: | ---: |
| [49009630123](https://github.com/XIIIFOX/flutter_vless/actions/runs/49009630123) | Intel | 10.16 / 9.04 / 10.64 | 15.57 / 15.70 / 15.92 | 15.21 / 15.29 / 15.39 |
| [49009630123](https://github.com/XIIIFOX/flutter_vless/actions/runs/49009630123) | Apple Silicon | 3.27 / 4.17 / 4.94 | 16.28 / 16.56 / 16.70 | 16.28 / 16.53 / 16.49 |
| [49010908091](https://github.com/XIIIFOX/flutter_vless/actions/runs/49010908091) | Intel | 9.92 / 9.17 / 10.43 | 15.40 / 15.95 / 15.84 | 15.25 / 15.84 / 15.69 |
| [49010908091](https://github.com/XIIIFOX/flutter_vless/actions/runs/49010908091) | Apple Silicon | 5.24 / 5.73 / 6.21 | 15.99 / 16.83 / 17.08 | 16.00 / 16.78 / 17.03 |
| [49009630087](https://github.com/XIIIFOX/flutter_vless/actions/runs/49009630087) | iOS simulator | 5.83 / 8.57 / 9.45 | 24.27 / 25.02 / 25.21 | 24.30 / 24.49 / 24.91 |
| [49010908077](https://github.com/XIIIFOX/flutter_vless/actions/runs/49010908077) | iOS simulator | 8.71 / 11.47 / 12.02 | 24.52 / 24.83 / 25.49 | 24.52 / 25.01 / 25.07 |

[Detailed measurements and archive hashes](evidence/macos-release-candidate-2026-12-12.json)

#### Measured results on 10–11 December 2026

Each row sustained the video stream for an hour. Each runner verified
5,918,985,642 downstream and 196,709,143 upstream video bytes end to end,
plus 600 short exchanges. All 601 HEV sessions were destroyed, live rings
and the bridge queue drained to zero, and the original routes were restored.
The last three waves and the 60-second natural cooldown were sampled with a
maximum interval of 1.25 seconds on all three runs. No 4 MiB rolling threshold
was crossed after warmup. Each runner kept 18 paired Go/Darwin profiles.

| Runner and outcome | Field-aligned 50 s Δ footprint (MiB) | Largest observed warmed 50 s Δ (MiB) | Peak video RSS (MiB) | Mean CPU (% of one core) | p95 / max CPU over ~1 s (%) | Max CPU over ~5 s (%) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon, passed | +0.92 | +1.38 | 39.47 | 5.62 | 20.05 / 38.59 | 33.22 |
| Intel, first, timing failed | +1.21 | +2.10 | 30.41 | 15.13 | 54.26 / 108.69 | 82.60 |
| Intel, repeat, timing failed | +1.03 | +2.10 | 30.66 | 9.44 | 33.39 / 79.18 | 57.67 |

The fixed window runs from approximately 59:15 to 60:05. The signed M5
rose from 42.64 to 59.70 MiB over the equivalent 50.004 seconds. CPU uses
actual wall-clock intervals, 0.75–1.25 s and 4.5–5.5 s respectively. The
stated Intel maxima occurred outside the profiles and the following five
seconds. The Apple Silicon one-second maximum included the warm snapshot.
Its highest one-second CPU outside those intervals was 36.34%.

| Runner | Footprint before first wave → after 60 s of drain → after forced GC → after page return (MiB) | Go last-GC live heap before first wave → after drain (MiB) | Natural GC cycles / CPU-s during video | Mean CPU over waves 1 / 2 / 3 (%) |
| --- | --- | --- | --- | --- |
| Apple Silicon | 16.05 → 18.10 → 17.44 → 17.17 | 1.70 → 2.26 | 110 / 0.85 | 10.60 / 10.70 / 8.17 |
| Intel, first | 15.05 → 17.49 → 15.89 → 14.15 | 1.76 → 2.44 | 112 / 1.33 | 27.20 / 31.37 / 18.08 |
| Intel, repeat | 15.34 → 17.57 → 15.29 → 14.27 | 1.77 → 2.34 | 116 / 0.71 | 13.44 / 19.09 / 12.59 |

Across all three runs most of the roughly 2 MiB growth from before wave one
through the natural cooldown was in dirty, writable anonymous mappings. Go
runtime memory rose, and post-run GC/page return reduced physical footprint.
On ARM the two sampled Go stacks with positive retained estimates included
certificate parsing and the Xray timeout reader. The second Intel run showed
a 0.50 MiB sampled estimate at the Xray byte pool. It disappeared after
forced GC. Both Intel processes finished the page-return diagnostic below
their respective pre-wave footprints. Mach tag 0 cannot assign each page to an allocator, and
pprof provides sampled estimates. There was no accumulation of live HEV
sessions at the end. The cause of the 17.06 MiB jump in the signed extension
remains open. The hosted runner uses one continuous owned peer; the field
session changed peer and process mid-hour.

[Field and hosted footprint graph](evidence/macos-video-churn-2026-12-10.png)
· [Per-run CPU, Go, session, timing and memory tables](evidence/macos-video-churn-2026-12-10.json)
· [All three original Actions archives with profile hashes and raw observations](evidence/macos-video-churn-raw-2026-12-10.zip)
· [GitHub Actions](https://github.com/XIIIFOX/flutter_vless/actions/runs/48620508064)

#### First Intel attempt and repeat criteria

The [first Intel job](https://github.com/XIIIFOX/flutter_vless/actions/runs/48620508064/job/149417226324)
completed the hour. Both endpoints validated every byte and agreed on EOF,
and all 601 sessions closed. Three five-second video windows exceeded the
two-second delivery allowance. The worst downstream window finished 6.84 s
late. A 5.27 s sampling gap at about 16:09 coincided with the largest traffic
delay. There was no profiler capture or GC cycle in that sampling gap.

A separate 7.07 s gap at the 20-minute warmup snapshot included 6.93 s in
the Mach region walk and 0.14 s writing the Go profile. The measured process
used 12.79 CPU seconds in that interval, including 0.012 CPU seconds of Go GC.
That CPU reading includes ongoing forwarding and diagnostics. Outside the
captures and the next five seconds, there were also peaks of 108.69% over
0.90 s and 82.60% over 5.00 s. CPU is expressed relative to one logical core.
The original job and its profiles are preserved with their failed timing
outcome. The repeat uses the same commit, SDK, traffic trace and tolerances.

In the [Intel repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/48620508064/job/149467610407),
all 720 windows in both directions met the delivery deadline. The sender
missed its schedule by up to 1.741 s against a 1.0 s limit. The warm VM
snapshot again caused a gap in resource sampling, 7.327 s against a 4.0 s
limit. There were no other gaps above 4 s. The jobs retained their original
outcomes. Both Intel jobs completed the late waves and produced profile
pairs before and during each wave, with further profiles at stream end and
after natural drain. The two timing failures prevent a
claim that Intel met all performance criteria.

### macOS published Xray and instrumented HEV

Each cell with three values follows the same process through successive
bursts. Memory is in MiB; cooldown is 60 seconds. CPU is the mean percent
of one logical core during each burst. GC counts and GC CPU seconds below
refer to the load phase only.

| Runner | Physical footprint, initial → three cooldowns | Go live heap, initial → three cooldowns | Outer median TCP lifetime (ms) | CPU during load (%) | GC cycles | GC CPU (s) | HEV peak → idle |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Intel x86-64 | 11.59 → 15.47 / 15.67 / 15.61 | 1.56 → 1.92 / 1.92 / 1.94 | 328 / 330 / 327 | 10.6 / 14.6 / 9.2 | 22 / 19 / 18 | 0.103 / 0.108 / 0.065 | 4 → 0 in every burst |
| Apple Silicon arm64 | 11.30 → 15.83 / 16.24 / 16.78 | 1.51 → 1.87 / 1.87 / 1.86 | 324 / 326 / 327 | 4.0 / 4.8 / 5.0 | 20 / 21 / 18 | 0.073 / 0.070 / 0.088 | 4 → 0 in every burst |

Both runners verified 600 of 600 requests with independent origin and client
receipts and an orderly application EOF. In the wire trace every connection
had a FIN, with zero resets before its first FIN. Most outer connections
also showed a later RST. With the controlled peer's post-response grace
removed, the first FIN matches the field timing. The trace establishes
application integrity and reports no capture drops; it does not measure IP
packet loss on the public Internet. The HEV rings peaked at 0.25 MiB and
returned to zero. The bridge queue contained zero bytes at each cooldown.
From the first cooled wave to the third, physical footprint changed by
+0.13 MiB on Intel and +0.95 MiB on arm64. The prior 17.06 MiB late
increase was not reproduced in either published Xray process.
[Matched Intel and Apple Silicon matrix](https://github.com/XIIIFOX/flutter_vless/actions/runs/48604327513)

#### Controlled allocator measurements

Each cell gives the baseline, the 60-second cooldown after burst three, then
the reading five seconds after forced GC and five seconds after explicitly
returning Go pages. These are separate diagnostic processes from the
published Xray runs. The ARM runners reused the identical SHA-256 verified
universal diagnostic SDK built for Intel. A hosted macOS 26 ARM runner
initially went unassigned; the dedicated ARM retry completed on both OS
images. Each completed process verified 600 connections.

| Runner | Physical footprint (MiB) | Go runtime excluding released pages (MiB) | Last-GC live heap (MiB) | Go heap pages reported released, natural → after page return (MiB) |
| --- | --- | --- | --- | --- |
| Intel, macOS 26 | 11.79 → 15.48 → 13.46 → 13.20 | 9.88 → 12.18 → 10.37 → 9.83 | 1.55 → 1.96 → 1.69 → 1.69 | 5.69 → 8.04 |
| ARM, macOS 26 | 11.94 → 16.86 → 17.16 → 17.19 | 9.67 → 12.23 → 10.43 → 9.92 | 1.51 → 1.86 → 1.60 → 1.60 | 5.71 → 8.02 |
| ARM, macOS 15 | 12.38 → 16.59 → 16.30 → 16.24 | 9.85 → 12.28 → 10.20 → 10.02 | 1.51 → 1.88 → 1.60 → 1.59 | 5.66 → 7.92 |

On Intel, collection and page release reduced the process footprint by
2.28 MiB from the final natural checkpoint. On arm64, Go returned about
2.3 MiB on both OS versions, while the macOS 26 process footprint remained
about 17 MiB. The native malloc in-use counter on macOS 26 ARM moved only
from 0.47 to 0.49 MiB between baseline and the last natural checkpoint.
The HEV session count, ring bytes and bridge backlog had already drained.
Sampled natural Go profiles included TLS and Xray buffer-pool sites.
At matched post-GC state the profiles showed mostly small startup and
configuration differences. Such samples give neither an exact allocation
count nor a byte-for-byte explanation of the residual footprint.
The historical process reached 42.64 MiB **before** its late rise, with
mixed video traffic. No original-process Go profile was available.
[ARM diagnostic repeats](https://github.com/XIIIFOX/flutter_vless/actions/runs/48611384802) · [Per-burst memory classes, GC and HEV](evidence/macos-tcp-churn-2026-12-10.json) · [Time series](evidence/macos-tcp-churn-2026-12-10.png) · [Raw profiles and measurements](evidence/tcp-churn-raw-2026-12-10.zip)

#### Which Darwin memory categories retained the footprint on arm64?

A separate repeat sampled the Darwin task ledger and VM regions at seven
checkpoints in the measured process and at three in a fresh idle control.
The table reports **changes relative to the same process immediately before
its first burst**. The second checkpoint is five seconds after forced GC and
subsequent explicit return of Go pages. Values are MiB. The kernel's
internal and compressed values are reported independently of the VM-region
breakdown.

| ARM runner and checkpoint | Footprint change | Internal memory change | Compressed memory change |
| --- | ---: | ---: | ---: |
| macOS 26, 60 s after third burst | +5.39 | +2.27 | +3.12 |
| macOS 26, after GC and page return | +5.64 | +2.58 | +3.06 |
| macOS 15, 60 s after third burst | +4.45 | +1.78 | +2.66 |
| macOS 15, after GC and page return | +3.69 | +1.05 | +2.62 |

On macOS 26, after page return, the largest region change was in anonymous
writable memory with user tag zero. Across those mappings, dirty pages
increased by 2.42 MiB and pages reported as swapped out by Mach increased
by 2.53 MiB. The latter figure alone cannot establish disk I/O. Smaller
changes appeared in MALLOC_SMALL and stack mappings. These region counts
describe another view of the same memory; adding them to the task ledger
would double count. The Go runtime counter fell from 12.74 to 10.35 MiB
across the intervention, while current Go heap objects fell from 2.29 to
1.61 MiB. HEV had zero live sessions and zero live ring bytes.

This locates the retained footprint in internal and compressed pages on
these runners. A writable anonymous VM mapping has no allocation-site
identity, so the data cannot split all those pages among Go, C and Swift.
The short idle control had no increase in compressed bytes across its GC.
It measures observer overhead and does not replicate four minutes of
system-wide compression pressure. Neither architecture reproduced the
late 17.06 MiB increase seen in the signed extension. The profiling
interventions are test operations only.
[Darwin VM measurements on macOS 15 and 26](https://github.com/XIIIFOX/flutter_vless/actions/runs/48613660985) · [Task and region deltas](evidence/macos-tcp-churn-2026-12-10.json)

### iOS simulator

The simulator links the published iOS Xray r2, the iOS HEV r1 with session
counters, and the fixture's Swift packet-flow adapter. The local test client
and origin run inside the process whose footprint and CPU are measured.
These observations cover the iOS libraries on arm64. A physical iPhone and
a signed, OS-installed packet tunnel were outside the run.

| Run | Verified per burst | Footprint, initial → three cooldowns (MiB) | Go Alloc after each cooldown (MiB) | Peak HEV sessions → idle | Notes |
| --- | --- | --- | --- | --- | --- |
| First | 200 / 200 / 200 | 19.52 → 24.55 / 25.07 / 25.08 | 2.28 / 2.21 / 2.02 | 5 → 0 | Median stream lifetime 333–336 ms. CPU 8.6 / 12.4 / 12.5% of one core. |
| Independent repeat | 200 / 200 / 200 | 19.68 → 24.63 / 25.19 / 25.55 | See phase coverage in the evidence | 11 → 0 | The external Go observer missed the first burst. HEV and the native process were sampled throughout. |
| With observer readiness confirmed | 200 / 200 / 200 | 21.27 → 24.35 / 24.61 / 24.93 | 2.32 / 2.04 / 2.11 | 5 → 0 | Nine Go readings per active burst. CPU 7.2 / 7.8 / 11.1%. |

In all three runs the 5, 30 and 60 second cooldowns recorded zero live HEV
sessions and zero bytes in their rings. In the first run the serving Xray
reported 14 additional GC cycles; Go Alloc peaked at 2.52 MiB among the
external samples. Process footprint includes simulator and fixture allocations.
The same native/Swift residual cannot be assigned to an individual allocator
from this run.
[Final iOS run](https://github.com/XIIIFOX/flutter_vless/actions/runs/48608684839) · [First run](https://github.com/XIIIFOX/flutter_vless/actions/runs/48601239249) · [Independent repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/48603266253) · [iOS measurements](evidence/ios-tcp-churn-2026-12-10.json)

### Windows Wintun

The published Xray and tun2socks workers forwarded 600 of 600 verified
exchanges in each of the three configurations. The table shows Xray
`ReadMemStats.Alloc` and worker working sets, in MiB. It records the initial
sample and the sample sixty seconds after each series. CPU is the sum of the
two workers' CPU time during the offered load, as a percentage of one core.
The CLI observer and traffic generator run in separate processes.

| Transport | Xray Go Alloc, initial → three cooldowns | Xray working set, initial → three cooldowns | tun2socks working set, initial → three cooldowns | GC cycles, all three series and cooldowns | Worker CPU during load |
| --- | --- | --- | --- | ---: | ---: |
| REALITY/Vision | 2.69 → 5.23 / 5.63 / 4.88 | 25.85 → 33.29 / 26.90 / 23.04 | 36.58 → 43.82 / 32.40 / 26.21 | 34 | 11.8–13.8% |
| WebSocket/TLS | 3.27 → 3.31 / 3.09 / 4.48 | 26.68 → 31.57 / 27.10 / 22.01 | 36.65 → 42.48 / 33.77 / 25.37 | 44 | 4.8–11.1% |
| XHTTP/H2/TLS | 4.12 → 21.10 / 21.13 / 21.41 | 27.65 → 37.61 / 37.80 / 30.43 | 36.59 → 43.58 / 33.73 / 25.80 | 5 | 7.9–9.9% |

Each series offered 200 connections over twenty seconds. Median client
lifetimes through orderly EOF were 2.34 s on Vision and XHTTP, and 1.34 s
on WebSocket. The Windows run verified the burst rate and all application
bytes. Only the macOS run timestamps the outer VLESS connection. Windows
uses tun2socks in its own process. Its OS working set and private bytes are
available separately from the Xray Go metrics.
[Windows Actions run with per-connection receipts](https://github.com/XIIIFOX/flutter_vless/actions/runs/48601239292)

The XHTTP diagnostic repeat used the same published binary with its loopback
heap profiler enabled. At the final natural checkpoint, Go HeapAlloc was
16.04 MiB. It fell to 4.31 MiB after one forced collection and 4.11 MiB
after two, from a 4.73 MiB baseline. In the sampled in-use difference before
collection, 9.49 MiB originated in the HTTP/2 client stream's
`writeRequestBody`, 1.51 MiB in Xray's byte pool and 0.52 MiB in gRPC's
buffer pool. The post-GC sampled difference contained 0.50 MiB in the Xray
byte pool. This accounts for a repeatable, largely reclaimable XHTTP spike.
An independent repeat measured 16.13 → 4.37 → 4.07 MiB across the same
checkpoints, again with HTTP/2 request bodies the largest pre-GC sample.
The standalone tun2socks process contributed only OS counters to this test.
[Independent repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/48604327426) · [Heap-profile run](https://github.com/XIIIFOX/flutter_vless/actions/runs/48602989481) · [Windows observations](evidence/windows-tcp-churn-2026-12-10.json)

### Android VpnService

The API 35 x86-64 emulator used the consumer's published native binaries on
validated Wi-Fi. Each configuration verified a separate 200-connection
direct control before VPN startup. The table excludes those controls.
The Android port runs tun2socks, so its native socket descriptors and GC
trace are recorded separately from Xray's StatsService.

| Transport | Verified per burst | Xray Go Alloc, initial → three cooldowns (MiB) | Xray GC cycles from start through last cooldown | Xray RSS, initial → final (MiB) | tun2socks RSS, initial → final (MiB) |
| --- | --- | --- | ---: | --- | --- |
| REALITY/Vision | 200 / 200 / 200 | 3.11 → 3.25 / 2.42 / 3.73 | 37 | 39.62 → 47.25 | 15.25 → 22.38 |
| WebSocket/TLS | 200 / 200 / 180 | 3.09 → 2.51 / 2.60 / 3.52 | 41 | 39.62 → 48.12 | 15.12 → 22.00 |
| XHTTP/H2/TLS | 200 / 200 / 200 | 3.13 → 8.94 / 5.36 / 6.42 | 9 | 39.50 → 49.38 | 15.38 → 22.50 |

Vision completed 600 separate outer TCP connections. XHTTP carried its
600 application flows over three reusable HTTP/2 TCP connections. On
WebSocket 20 attempts in the third burst failed to reach the peer. The verifier recorded 20 guest connect timeouts before TLS and 580
complete external connections. The two cellular emulator WebSocket controls
had passed all 600 exchanges. An independent cellular XHTTP run instead
lost six guest connects. The transport-specific successes and failures
remain visible in the receipts.
[Wi-Fi matrix](https://github.com/XIIIFOX/flutter_vless/actions/runs/48604228140) · [Android measurements and cellular controls](evidence/android-tcp-churn-2026-12-10.json)

Two further WebSocket Wi-Fi runs verified 600 of 600 VPN exchanges each.
The first completed the application workload while its guest SYN observer
failed its coverage check. In the final repeat both the guest tun0 observer
and the external peer recorded 200 TCP handshakes per burst. The external
median lifetimes were 360 / 359 / 358 ms. The guest capture reported zero
drops, zero unanswered SYNs and one interface generation. Xray Go Alloc
ended at 2.98 MiB from 3.18 MiB initially. Xray RSS rose from 40.00 to
48.50 MiB, and tun2socks RSS from 15.12 to 22.25 MiB. The tun2socks socket
descriptor count returned to three after every minute of idle. The earlier
twenty timeouts can be located before TLS at the guest's connect call.
The two successful repeats cannot identify which side of that packet path
was responsible in the earlier run.
[First repeat and capture failure](https://github.com/XIIIFOX/flutter_vless/actions/runs/48609137259) · [Final WebSocket repeat with guest and peer verification](https://github.com/XIIIFOX/flutter_vless/actions/runs/48611918945)

## Released runtimes in Example

The numbers below the [baseline](#symptoms-and-baseline) heading describe
the versions tested at the time. In particular, the older published macOS
pair used a 1500-byte MTU and lacked the desktop memory policy. Those
measurements remain useful controls.

The [release catalog](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/release/README.md#native-runtimes)
lists the pinned libraries. Their upstream Xray version is unchanged, so
the version string alone cannot distinguish the new builds. We compared
the public downloads with their build outputs. For macOS we also verified
the contents of the bundled XCFramework and the HEV package resolved by
Xcode, then inspected the compiled host and packet tunnel.

The [initial Release build](https://github.com/XIIIFOX/flutter_vless/actions/runs/47541832011)
and [linker trace](https://github.com/XIIIFOX/flutter_vless/actions/runs/47542528820)
found weak, empty desktop memory functions inside the extension. In a
minimal executable linked to a dynamic library those functions could mask
the real implementations. With a full r2 framework an isolated setter
probe reached 192 MiB with both linkage patterns. The earlier CPU spike
cannot be attributed to shadowing from this evidence.

The revised Apple packages omit local fallbacks for entry points supplied
by a complete SDK. The test checks that the macOS extension defines the
real functions or imports them directly from the inspected plugin framework.
The compatibility tests still exercise older and partial SDKs. The same
change protects iOS routing and diagnostics. iOS retains its mobile Go
limit of 30 MiB.

Hosted Macs built unsigned Release apps. The transfer fixture uses the
resolved libraries, the production Swift bridge, a dedicated utun interface
and an owned REALITY/Vision peer. It cannot activate a signed Apple Network
Extension. Each run checks a first session and a separate ten-second
reconnect. These measurements exclude the Flutter UI and cannot rule out
spikes from other traffic patterns or real server failures.

### macOS with published Xray r2 and HEV r2

On 5 December the Release Example build 151 resolved Xray `26.11.9-r2` and
HEV `2.15.0-r2` from consumer commit `b7ae98ff`. All six runner artifacts
matched their GitHub digests. The first two tables report the hour of ordinary
REALITY/Vision traffic and the 45-minute run with 770,000 routing domains.
Each long run was followed immediately by a ten-second reconnect.
[One-hour results](https://github.com/XIIIFOX/flutter_vless/actions/runs/47563342835) · [Routing pressure results](https://github.com/XIIIFOX/flutter_vless/actions/runs/47563342721)

All rates use verified payload bytes. First-block time includes worker startup.
CPU is a percentage of one logical core, sampled about every five seconds.
Residual CPU subtracts the measured client and traffic generator threads from
the full test process and includes the packet adapter. RSS covers the whole
process. The first and last values are taken during active traffic.

| Architecture, first connection | Verified bytes | Rate, Mbit/s | First block, ms | Residual CPU mean / peak | Whole CPU mean / peak | RSS first / peak / last, MiB | Longest delivery gap, ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon, 60 min | 18,874,368,000 | 41.942 | 19 | 10.61 / 15.21% | 13.95 / 19.72% | 33.94 / 39.22 / 39.22 | 821 |
| Intel, 60 min | 18,874,368,000 | 41.942 | 31 | 16.65 / 22.82% | 20.10 / 27.39% | 22.98 / 29.97 / 29.97 | 366 |
| Apple Silicon, 45 min pressure | 14,155,776,000 | 41.943 | 4454 | 11.46 / 20.15% | 14.97 / 24.51% | 509.41 / 510.83 / 291.62 | 837 |
| Intel, 45 min pressure | 14,155,776,000 | 41.943 | 5218 | 16.97 / 29.08% | 20.53 / 35.99% | 475.01 / 478.28 / 478.28 | 540 |

| Same runner, reconnect | Verified bytes | Rate, Mbit/s | First block, ms | Residual CPU mean / peak | Whole CPU mean / peak | Peak RSS, MiB | Longest delivery gap, ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon, 60 min | 52,428,800 | 41.939 | 56 | 11.59 / 12.78% | 14.18 / 15.73% | 41.61 | 117 |
| Intel, 60 min | 52,428,800 | 41.808 | 11 | 16.25 / 16.44% | 19.59 / 19.87% | 30.45 | 105 |
| Apple Silicon, 45 min pressure | 52,428,800 | 41.946 | 3829 | 14.62 / 15.33% | 17.73 / 18.20% | 608.16 | 120 |
| Intel, 45 min pressure | 52,428,800 | 41.940 | 3596 | 16.63 / 16.76% | 20.12 / 20.26% | 576.04 | 109 |

| Long session | Mean residual CPU by successive 15-minute periods | Go GC CPU seconds | Go collections |
| --- | ---: | ---: | ---: |
| Apple Silicon, 60 min | 10.35 / 10.85 / 10.68 / 10.55% | 1.186 | 84 |
| Intel, 60 min | 16.66 / 16.51 / 16.45 / 16.99% | 0.218 | 84 |
| Apple Silicon, 45 min pressure | 11.41 / 11.23 / 11.74% | 6.321 | 22 |
| Intel, 45 min pressure | 17.07 / 16.82 / 17.02% | 1.898 | 22 |

Every five-second window made progress. Across the hour, residual CPU averaged
10.35% in the first quarter and 10.55% in the last on Apple Silicon. On Intel it
averaged 16.66% and 16.99%. Both machines held their offered rate during the
long transfer. The pressure profile took 3.6–5.2 s to reach the first verified
block across the initial and reconnected sessions, and used 576–608 MiB of
process RSS on reconnect. The ordinary reconnect used 30–42 MiB. The earlier hourly Vision run with the old defaults verified the same
18,874,368,000 bytes at 41.942 Mbit/s on each architecture. Its mean residual
CPU was 19.57% on Apple Silicon and 60.11% on Intel. A second Intel runner
averaged 46.45% with those old libraries. Against these hourly controls the
new averages are 45.8% lower on Apple Silicon and 64.2–72.3% lower on Intel.
The old and new complete bundles use different MTUs, and separate runners
contribute measurement variability. [Earlier hourly controls](https://github.com/XIIIFOX/flutter_vless/actions/runs/47526057270) · [Second Intel control](https://github.com/XIIIFOX/flutter_vless/actions/runs/47532475994)

A third run started twelve fresh processes per architecture. Each process
verified 50 MiB on first connection and again after restarting the tunnel.
Across all three runs, the application received all 68,786,585,600 offered
bytes. The sampled socket counters recorded zero retransmitted uplink bytes
and zero out-of-order downlink bytes. All workers shut down and each test
restored its owned route. The four UDP checks exercised IPv4, IPv6 and their
FakeDNS cases. [Twelve connection pairs per architecture](https://github.com/XIIIFOX/flutter_vless/actions/runs/47563342792)

| Published worker, 12 transfers per phase | Mbit/s range | First block range, ms | Residual CPU mean / peak | Whole CPU mean / peak | Peak RSS, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon, first connection | 41.700–41.987 | 8.8–24.9 | 9.91 / 12.00% | 11.93 / 14.38% | 35.78 |
| Apple Silicon, reconnect | 41.578–41.974 | 7.3–22.3 | 10.03 / 11.77% | 11.98 / 13.99% | 36.53 |
| Intel, first connection | 41.635–41.959 | 20.4–43.8 | 27.82 / 46.78% | 33.76 / 61.75% | 23.82 |
| Intel, reconnect | 41.702–41.982 | 18.6–29.8 | 28.30 / 39.52% | 34.28 / 49.26% | 24.66 |

The largest five-second residual CPU interval across all these runs was
46.78%, during an Intel first connection. That same window used 61.75%
of one core in the entire test process. The ordinary hour reached a peak RSS
of 29.97 MiB on Intel and 39.22 MiB on Apple Silicon. End-of-hour RSS exceeded
the first active sample by 6.99 MiB and 5.28 MiB, respectively. The measured
interval covers the hosted packet fixture. [Phase results and digests](evidence/macos-hev-r2-published-2026-12-05.json) · [Five-second windows](evidence/macos-hev-r2-windows-2026-12-05.jsonl)

### Earlier macOS baseline with Xray r2 and HEV r1

The [one-hour traffic test](https://github.com/XIIIFOX/flutter_vless/actions/runs/47542902895)
and [45-minute memory-pressure test](https://github.com/XIIIFOX/flutter_vless/actions/runs/47542906811)
used fresh hosted Macs and the same offered rate of 41.94304 Mbit/s. A value
before the slash reports the first session and the second value reports the
ten-second reconnect, except in the two CPU columns, which show mean and
peak for each session. Time to first block includes starting Xray and HEV.
CPU excludes the measured traffic generator and receiver threads. RSS
includes the entire process.

| First attempt | First verified block, ms | Mbit/s | Initial CPU mean / peak | Reconnect CPU mean / peak | Peak RSS, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon, 45 min under pressure | 6583 / 3684 | 41.942 / 41.473 | 9.07 / 17.95% | 10.37 / 11.23% | 561.06 / 603.14 |
| Intel, 45 min under pressure | 5829 / 9140 | 41.941 / 41.538 | 21.73 / 45.38% | 23.00 / 24.28% | 512.05 / 611.46 |
| Apple Silicon, 60 min | 128 / 196 | 41.943 / 41.292 | 8.94 / 11.48% | 11.13 / 11.29% | 38.98 / 41.63 |
| Intel, 60 min | 57 / 117 | 41.943 / 41.968 | 16.20 / 24.47% | 21.14 / 23.56% | 29.85 / 30.28 |

Both Intel cases passed on the first attempt. On Apple Silicon the long
phase passed in each case and all bytes arrived, including the reconnect.
Both reconnect rates missed the 1% tolerance. The original measurements
remain in the [raw records](evidence/macos-default-r2-2026-12-05.json).
On Intel under pressure the whole process briefly reached 98.01%. The
generator and receiver accounted for 52.63 percentage points in that
window. The recorded Go counters showed zero collections in the surrounding
minute.

On Apple Silicon the second 45-minute pressure run reached 41.941 Mbit/s
and reconnected at 41.927 Mbit/s. Residual CPU averaged 11.49% and peaked
at 19.34%. Peak process RSS was 575.31 MiB in the long session and
602.61 MiB after reconnect. The second ordinary one-hour run on Apple
Silicon delivered 41.942 Mbit/s, then 41.939 Mbit/s on reconnect. Residual
CPU averaged 10.78% and peaked at 15.36%. Peak RSS was 38.72 MiB during
the hour and 41.31 MiB after reconnect.

In the [short transfer control](https://github.com/XIIIFOX/flutter_vless/actions/runs/47551131789)
the final 2648-byte segment followed an acknowledgement for 3960 bytes
after a gap of about 102 ms. On the [corrected origin-socket comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/47553435281)
all six first sessions and all six reconnects passed with the published
libraries, including the three runs with default socket options.

A separate [HEV experiment](https://github.com/XIIIFOX/flutter_vless/actions/runs/47554559952)
compared the published worker against a test build with Nagle disabled
on its lwIP socket. On Apple Silicon the control missed the rate budget in
one first session and one reconnect. The experimental version passed all
three pairs. The published r1 uses the default lwIP socket setting.
On Intel, during trial four, the control verified 52,428,800 bytes and
stopped HEV cleanly. After Xray restarted, the process exited with status
139 before a second stream reached the remote peer. No usable stack was
captured in that run. It cannot establish a crash in an installed extension
or identify the component at fault. The [instrumented repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/47557233139)
encountered the same exit during its first Intel control reconnect. macOS
did not return a matching crash report. Apple Silicon completed the repeat.

### Intel reconnect crash

The [debugger run](https://github.com/XIIIFOX/flutter_vless/actions/runs/47560755686/attempts/2)
captured the first memory access fault after the third initial connection.
The trace reaches Darwin's stack checker from the HEV session coroutine.
In the published Intel archive, `hev_socks5_session_tcp_splice` reads the
configured TCP buffer size, adds 40 bytes of metadata and immediately calls
`___chkstk_darwin`. The 65,576-byte allocation uses an 86,016-byte task
stack. This establishes which allocation faulted on Intel. The trace
does not identify a Go garbage collection failure.

The [worker-stop comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/47560758845)
captured the crash in two of six original trials and three of six trials
that also waited explicitly for the HEV quit call to finish. Both groups
used Xray r2 and HEV r1. Unrelated network failures, user-initiated tunnel
stops, and the historical CPU spikes require their own evidence.

The HEV r2 update puts the session buffers on the heap. It also
disables Nagle on the accepted lwIP session to address the measured delay
of a final partial TCP segment. The [producer](https://github.com/XIIIFOX/flutter_vless/actions/runs/47562276532)
checks stack use at compile time. The
[repeated connection test](https://github.com/XIIIFOX/flutter_vless/actions/runs/47562280039)
uses the combined candidate with the same Xray release, MTU and payload as
the archived controls. Twelve separate processes on each architecture
completed both 52,428,800-byte transfers. All 48 phases met the original
rate and continuity checks. The table shows wall-time-weighted residual
CPU across trials and the maximum sampled interval. Each pair of values
in the last four columns describes the first connection and reconnect.

| Candidate | Verified rate range, Mbit/s | Mean residual CPU | Peak residual CPU | Peak RSS, MiB | Longest final block receive, ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Intel | 41.689–41.984 | 21.71 / 21.97% | 34.23 / 32.01% | 23.69 / 24.62 | 1.59 / 1.50 |
| Apple Silicon | 41.604–41.988 | 9.67 / 9.57% | 16.30 / 15.77% | 35.66 / 36.67 | 1.05 / 1.00 |

The existing iOS arm64 HEV library also allocates the 64 KiB TCP buffer on
the task stack. Its generated instructions adjust the stack pointer directly.
We have no matching fault trace from a physical iPhone.

### Proxy routing with the published desktop runtimes

The 10 December probe used the released managed Windows x64 executable and
the macOS Xray r2 static SDK selected by Example 151. On macOS it compared
every file in the bundled framework with the public release ZIP and linked a
small client against that library. Each of the four runners sent new HTTP
requests continuously for at least a minute per strategy, verified the
payloads, checked the direct route before and after load, then took one
group member offline and brought it back. Random selected both participants
and roundRobin alternated between them. The health-based strategies also
blocked the group when both peers went offline while the direct route kept
serving requests. [Published-runtime run](https://github.com/XIIIFOX/flutter_vless/actions/runs/48527029099)

CPU includes the Xray proxy process or SDK client. Each sample spans about
ten seconds. Memory is macOS RSS or Windows working set. The peer latency,
request size and number of concurrent HTTP clients determine the throughput
in this test. The separate VPN test above offers a fixed 41.94 Mbit/s.

| Platform | Strategy | Verified MiB / Mbit/s | Mean / peak CPU | Peak memory, MiB | First response, ms | Failover / recovery, ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | random | 124.00 / 17.30 | 1.11 / 1.23% | 32.61 | 108 | — |
| Apple Silicon | roundRobin | 122.00 / 17.01 | 1.15 / 1.20% | 31.98 | 117 | — |
| Apple Silicon | leastPing | 122.00 / 17.04 | 1.42 / 1.69% | 33.19 | 96 | 637 / 526 |
| Apple Silicon | leastLoad | 124.00 / 17.25 | 1.09 / 1.13% | 32.83 | 100 | 6018 / 4220 |
| Intel | random | 122.00 / 16.87 | 3.08 / 3.39% | 22.87 | 177 | — |
| Intel | roundRobin | 122.00 / 17.05 | 3.00 / 4.06% | 22.38 | 77 | — |
| Intel | leastPing | 126.00 / 17.46 | 2.82 / 3.13% | 22.82 | 77 | 131 / 636 |
| Intel | leastLoad | 126.00 / 17.45 | 2.30 / 2.90% | 22.84 | 69 | 9335 / 3782 |
| Windows Server 2022 | random | 126.00 / 17.60 | 3.04 / 6.09% | 24.66 | 535 | — |
| Windows Server 2022 | roundRobin | 128.00 / 17.65 | 1.85 / 3.03% | 24.43 | 509 | — |
| Windows Server 2022 | leastPing | 128.00 / 17.70 | 2.37 / 2.84% | 25.81 | 507 | 501 / 626 |
| Windows Server 2022 | leastLoad | 128.00 / 17.68 | 2.80 / 3.43% | 25.00 | 506 | 5621 / 10579 |
| Windows Server 2025 | random | 126.00 / 17.51 | 1.17 / 2.07% | 25.66 | 540 | — |
| Windows Server 2025 | roundRobin | 126.00 / 17.49 | 1.27 / 2.51% | 25.97 | 510 | — |
| Windows Server 2025 | leastPing | 126.00 / 17.56 | 1.48 / 2.22% | 27.07 | 509 | 378 / 502 |
| Windows Server 2025 | leastLoad | 126.00 / 17.57 | 0.73 / 1.18% | 26.05 | 509 | 11844 / 8216 |

The leastPing health-probe interval was 400 ms. With leastLoad the configured
probe interval was ten seconds, and the longest observed failover was
11.844 s. The route checks distinguish traffic through each group member
from the direct origin. The macOS test exercises the SDK's explicit HTTP
proxy. System proxy preference changes and signed extension activation have
separate integration coverage. [All samples, verified bytes and release digests](evidence/published-desktop-proxy-2026-12-10.json)

The full Windows Server 2022 and 2025 published binary checks also passed
191 VPN checks, 21 proxy checks, and 21 portable proxy checks per OS. Each
ran the typed leastPing route with uncached A and AAAA requests after
primary loss. Four roundRobin checks per OS verified Wintun traffic,
selection history, protected worker recovery and cleanup. The
macOS published SDK ran two generations of native routing, an owned drain,
FakeDNS, DNS data mapping and three balancer diagnostics checks.
[Windows integration](https://github.com/XIIIFOX/flutter_vless/actions/runs/47551090565) · [Apple SDK integration](https://github.com/XIIIFOX/flutter_vless/actions/runs/47563342616)

### Windows Server with the published r2 executable

The [45-minute Wintun run](https://github.com/XIIIFOX/flutter_vless/actions/runs/47543467517)
verified 14,155,776,000 bytes at 41.94 Mbit/s on each Windows Server 2022
machine. All 540 five-second samples per transport made progress. No
worker was replaced. CPU is the sum for Xray and tun2socks as a percentage
of one logical CPU. Peak means the highest sampled interval.

| Transport | CPU 0–15 / 15–30 / 30–45 min | CPU mean / p95 / peak | Peak / final RSS, MiB | Start / stop, ms |
| --- | ---: | ---: | ---: | ---: |
| Vision | 13.25 / 13.23 / 13.19% | 13.22 / 16.20 / 22.50% | 91.49 / 65.46 | 1492 / 461 |
| WebSocket TLS | 19.99 / 19.49 / 19.40% | 19.63 / 23.12 / 40.00% | 85.86 / 63.27 | 1780 / 719 |
| XHTTP H2 TLS | 18.91 / 18.60 / 18.81% | 18.77 / 22.19 / 25.94% | 96.79 / 73.62 | 1676 / 562 |

The [initial Windows 2025 recovery check](https://github.com/XIIIFOX/flutter_vless/actions/runs/47542298869/attempts/1)
failed on the first response after killing the Xray worker. The initial
trace could not distinguish a wrong route from an incomplete HTTP body.
One unchanged retry and [three runs with response and origin diagnostics](https://github.com/XIIIFOX/flutter_vless/actions/runs/47544318829)
passed, including the first request after recovery. Each instrumented run
verified 191 checks. The cause remains open.

The [Windows receipts](evidence/windows-published-r2-2026-12-05.json)
include every attempt, startup, reconnect, balancer recovery and five-second
samples. WebSocket and XHTTP used more CPU than in the earlier candidate run
on different machines. These comparisons cannot isolate the effect of r2.

### Android emulator with the signed protect2 Maven release

The [three 45-minute runs](https://github.com/XIIIFOX/flutter_vless/actions/runs/47548208393)
verified the library hashes in the installed APK. Each emulator transferred
14,155,776,000 verified bytes, reached EOF and kept one VPN session and
worker generation. The TUN counters reported zero drops and errors.
CPU and RSS sum the VPN service, Xray and tun2socks at each observation.
100% is one logical CPU. Timings and RSS include the instrumented service.

| Transport | Mbit/s | CPU 0–15 / 15–30 / 30–45 min | Mean / p95 / peak CPU | Peak / final RSS, MiB |
| --- | ---: | ---: | ---: | ---: |
| raw-reality-vision | 41.911 | 12.51 / 12.52 / 13.29% | 12.78 / 13.37 / 65.11% | 231.23 / 230.34 |
| websocket-tls | 41.926 | 12.56 / 12.31 / 11.90% | 12.25 / 13.38 / 15.40% | 183.68 / 182.46 |
| xhttp-h2-tls | 41.911 | 25.33 / 26.85 / 25.47% | 25.88 / 26.50 / 76.97% | 220.45 / 219.60 |

Vision and XHTTP reached 50% in three and five sampled intervals,
respectively. Both peaks involved the unchanged tun2socks worker and
Xray. The cause was not established. The [JSON receipt](evidence/android-protect2-load-2026-12-05.json)
and [individual CPU and TUN samples](evidence/android-protect2-load-2026-12-05.csv)
retain these peaks and the resident memory that remained after them.

#### Android 45-minute repeats with tun2socks GC measurements

On 10 December two fresh API 35 x86_64 emulators ran the signed protect2 native libraries from Example revision `b7ae98ff`. Each emulator used its cellular test network and one protected connection to a controlled peer. The diagnostic APK enabled GC logging for tun2socks. The installed native libraries and geodata matched the verified Maven inputs. Each receiver and sender confirmed all 270 consecutive 50 MiB checkpoints and 14,155,776,000 bytes. Each run retained one session and one worker generation, reached EOF and continued observing the connected service at idle for 120 s.
[Vision run](https://github.com/XIIIFOX/flutter_vless/actions/runs/48525939285) · [XHTTP run](https://github.com/XIIIFOX/flutter_vless/actions/runs/48526787368)

| Transport | Rate, Mbit/s | First / last 15 min mean CPU | Mean / peak CPU | Minutes 42–44 mean / peak CPU | Peak / final load RSS, MiB | Idle mean CPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| REALITY/Vision | 41.913 | 13.47 / 13.39% | 13.41 / 15.52% | 13.47 / 14.37% | 183.33 / 182.27 | 0.31% |
| XHTTP/H2/TLS | 41.911 | 25.05 / 25.39% | 25.12 / 27.41% | 25.50 / 27.00% | 185.55 / 184.46 | 0.36% |

CPU and RSS sum the VPN service, Xray and tun2socks in the same interval. Vision supplied 516 load intervals and XHTTP supplied 510. Both sampled TUN interfaces reported zero errors and drops. The Vision trace recorded 338 tun2socks collections and 0.551 CPU seconds spent in GC over the entire load. XHTTP recorded 307 collections and 0.786 CPU seconds. Both traces had consecutive collection numbers. The highest reported live Go heaps in tun2socks were 4 MiB and 3 MiB. These data describe the new runs, in which the combined CPU stayed below 50% in every measured window. The earlier 65.11% and 76.97% peaks remain in the 5 December baseline. The evidence available at those earlier peaks leaves their GC contribution open.
[Vision summary](evidence/android-vision-gc-2026-12-10.json) · [Vision samples](evidence/android-vision-gc-2026-12-10.csv) · [XHTTP summary](evidence/android-xhttp-gc-2026-12-10.json) · [XHTTP samples](evidence/android-xhttp-gc-2026-12-10.csv)

### Coverage of the Android peak measurements

In the published protect2 run of 5 December the service, Xray and tun2socks
exceeded 50% of one core in eight combined CPU windows. Five of those eight
windows lacked a matching single TUN counter interval. Only seven of the
1,522 lower-CPU windows had this gap. The available bounding reads span
10.52–15.86 s around the five affected peaks. Assigning a packet count from
one of those longer intervals to a single five-second CPU peak would
distort its cost per packet. The original logs record an absent read without
its cause. [Original samples](evidence/android-protect2-load-2026-12-05.csv)

Three peaks have consecutive TUN observations. The two examples below
compare each peak with the median of the preceding minute's ordinary intervals
with combined CPU under 40%, leaving a five-second gap before the peak.
The CPU and TUN read times differ by 190–220 ms at the window boundaries.
CPU cost divides the process CPU delta by total TUN packets in both directions.
An average packet size gives no individual packet or TCP flag information.

| Transport, CPU window end | Download Mbit/s before / during | Mean RX bytes per packet | TX packets/s | tun2socks CPU µs/packet | Xray CPU µs/packet |
| --- | ---: | ---: | ---: | ---: | ---: |
| Vision, 2,123.08 s | 43.52 / 44.84 | 1387 / 981 | 648 / 2575 | 18.91 / 50.24 | 7.55 / 21.95 |
| XHTTP, 1,007.18 s | 44.10 / 44.60 | 1417 / 1092 | 561 / 1906 | 30.32 / 61.70 | 26.58 / 37.39 |

Subsequent harness revisions record the TUN read stage or timeout plus its
host-side duration. A successful read also records the offset from the CPU
snapshot in guest uptime. The report counts excluded adjacent samples and
returns a null counter summary when no interval was observed. Valid adjacent
reads can independently establish zero traffic. The diagnostic replays
started on 10 December used earlier revisions of this measurement code.

## Symptoms and baseline

| Observed case | Baseline evidence |
| --- | --- |
| macOS 128/130, connected with no inbound data | HEV exited with code 0 after about 5½ minutes. The provider survived. The inbound counter stopped advancing for at least 295 seconds while the interface still sent packets. The unit test reproduced a pending read belonging to the old bridge. |
| macOS 131, HEV replacement | On Apple Silicon the provider and interface survived a requested HEV restart. Inbound bytes increased by the next five-second observation. |
| macOS 131, late CPU spike with traffic | The same live provider reached 430.6% of one logical core after about 42 minutes. CPU averaged 389.1% over 48 unprofiled seconds at or above 300%. Both directions progressed. Go GC dominated the sampled computational stack frames. RSS is whole-process memory, so the exact live Go heap at the time remains unknown. |
| macOS Intel at 1,460-byte MSS | At 41.94 Mbit/s the 20-minute loopback delivered 6,291,456,000 exact bytes. Tunnel CPU averaged 68.36%, and RSS ended at 27.67 MiB. The small Go heap and few GC records point to a separate packet-path investigation. |
| Controlled Vision GC pressure | Same 41.94 Mbit/s and about 132 MiB reachable Go heap. At 96 MiB the client used 84–85% CPU and collected 1,230–1,253 times per 40 seconds. At 192 MiB it used 5.53% CPU and collected three times. The desktop experiment has a memory tradeoff and does not qualify iPhone memory settings. |

The live build 131 trace includes three two-second windows on the same
provider and tunnel interface, outside profiler sampling. Downlink and
uplink packet rates and bitrates in the windows before and after the peak
each differ from the peak by less than 10%.

| Window relative to peak | Provider CPU | RSS | Down / up packets/s | Down / up Mbit/s |
| --- | ---: | ---: | ---: | ---: |
| 74 s before | 42.47% | 148.81 MiB | 2,586 / 1,535 | 63.96 / 0.802 |
| Peak | 430.59% | 165.45 MiB | 2,471 / 1,475 | 59.90 / 0.883 |
| 48 s after | 40.00% | 156.81 MiB | 2,363 / 1,358 | 58.97 / 0.810 |

A separate pre-peak window reached 178.16 MiB RSS at 50.50% CPU.
Aggregate interface traffic and process RSS alone cannot explain the
excursion. The live stack samples support GC involvement and do not
give the fraction of CPU spent in GC or the live heap and allocation
rate at the peak. For the signed test, synchronize Go CPU class, live
heap, heap goal and allocation counters with provider CPU and packet
rate. A controlled same-process budget reversal can check causality
before the full replay crosses minute 42.

The initial configuration matrix covered REALITY Vision, WS/TLS, XHTTP H2/TLS,
and routing through two round-robin peers with distinct byte receipts.
The matrix passed on [native Intel](https://github.com/XIIIFOX/flutter_vless/actions/runs/47214412248)
and Apple Silicon. The Vision parser regression checks fragmented and
malformed records and prevents a temporary full payload copy. The effect of
that copy in full-client CPU remained inside the spread of matched reference
runs.

## Follow-up verification

| Platform | Check under traffic | Failure or transition to cover |
| --- | --- | --- |
| macOS Apple Silicon | Observe the signed Example longer than the previous time to failure. Record Go heap, allocation and GC progress next to process CPU/RSS and interface bytes. Use same-profile short and long runs for a candidate. | HEV replacement on the same provider, prolonged zero inbound with outbound traffic, and a late CPU spike while packets continue flowing. |
| macOS Intel | Run both bridges in one hosted VM at matching bit rate, MSS, HEV and Xray policy. Record packets per second, whole-process and fixture-excluded CPU, RSS, exact bytes and restart. | The previous loopback exceeded the CPU target despite passing byte integrity. Signed Network Extension validation requires provisioning for the hosted runner. |
| iPhone | Use an owned signed test configuration with diagnostics, then validate the handset for sustained traffic and memory. Retain the mobile memory budget until there is device evidence for a change. | HEV uses a direct `utun` descriptor on iOS. Check end-to-end forwarding after worker replacement even when local HEV and SOCKS readiness pass. |
| Android | Test in an owned emulator at matched traffic and poll deadlines. Measure the independent native workers and health checks under load. | An alive tun2socks worker can stop making progress. Verify a monotonic health deadline and a protected data-path recovery. |
| Windows | Run the owned workers and Wintun at fixed speed in Actions, recording process CPU, RSS, private bytes, handles and threads. | Keep test workers alive while suspending forwarding. Check readiness, WFP retention, replacement worker identity and exact data after recovery. Include IPv6 and UDP coverage alongside the periodic IPv4 TCP probe. |

Tests should report time and per-core CPU, resident memory and the maximum
observed values, exact payload, transfer rate, progress per window, and
recovery latency where applicable. A build or loopback test qualifies the
paths it runs. The installed VPN and a representative sustained workload
remain separate acceptance checks where the platform requires installation
or consent.

## Connected indicator

The shared Flutter view keeps the left-to-right sweep during Connected and
limits repaints to about 16 frames per second. It pauses when its bounds
leave the viewport or the app goes inactive. Reduced-motion mode shows the
static indicator. All 15 Example status tests passed, including frame
position, traffic updates during the sweep and those pause/resume cases.

| macOS foreground Example mode | Frames/s | Median CPU early / late | Peak CPU | Peak RSS |
| --- | ---: | ---: | ---: | ---: |
| First animation-off control | 1.0 | 0.40% / 0.40% | 0.78% | 146.41 MiB |
| Legacy animation | 60.5 | 9.16% / 9.21% | 10.10% | 147.83 MiB |
| Rate-limited animation | 16.0 | 2.63% / 5.67% | 7.02% | 146.16 MiB |
| Final animation-off control | 1.0 | 0.60% / 0.60% | 1.37% | 147.06 MiB |

These are historical hosted Example UI measurements from the synthetic
Connected fixture. They count the frontend process and exclude VPN traffic.
The controls ran for 45 seconds each and the limited animation for 180.

The [Windows Server 2025 repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/47515781116)
used the same four modes. The visible Example owned the foreground window
in all 63 five-second samples. Its Flutter lifecycle value was unset, so
the observer checked Win32 process ownership, visibility, minimized state
and actual frame rate. All 15 widget tests passed. CPU is relative to one
logical core. The early and late columns show 30-second medians.

| Windows foreground Example mode | Frames/s | Median CPU early / late | Peak CPU | Peak RSS |
| --- | ---: | ---: | ---: | ---: |
| First animation-off control | 1.00 | 2.34% / 3.13% | 4.06% | 105.29 MiB |
| Legacy animation | 63.31 | 141.83% / 144.86% | 153.75% | 108.28 MiB |
| Rate-limited animation | 15.98 | 36.40% / 35.31% | 45.62% | 105.79 MiB |
| Final animation-off control | 1.02 | 2.50% / 0.63% | 3.75% | 105.83 MiB |

The sweep still carries a substantial rendering cost on this VM.
The frontend runs independently of the Wintun workers. Their numbers come
from separate workloads and cannot be added to infer simultaneous CPU use.
[Windows per-window CPU, memory and focus](evidence/windows-example-ui-2026-12-05.json)

The [minimize and restore replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/47517010175)
reported a Microsoft Hyper-V Video adapter. Across the full visible
interval, the limited animation averaged 36.87% of one core at 16.04
frames/s. The legacy animation averaged 161.45% at 63.27 frames/s.
Peak RSS was 105.19 and 108.55 MiB respectively. During ten seconds
minimized, there were zero animation timer callbacks and zero frames,
with 0.47% CPU. After restore, 157 callbacks and 166 frames were
recorded over ten seconds at 34.62% CPU. The lifecycle moved from
`hidden` to `resumed`. This verifies that the real Windows window
can suspend and restart the sweep even when its initial state is unset.

On December 2 the two mobile devices each completed two connections with
the indicator in view. Each result averages two 18-second windows in the
Example process. Memory averages the per-window medians. iOS reports physical
footprint and Android reports RSS. The HTTP source ran inside Example, so
the loaded figures include application work at different achieved rates.

| Platform and activity | CPU off / legacy / limited | Memory off / legacy / limited, MiB | HTTP off / legacy / limited, Mbit/s |
| --- | ---: | ---: | ---: |
| iPhone 13 Pro Max, connected idle | 1.38 / 29.62 / 7.64% | 130.97 / 131.65 / 131.91 | — |
| iPhone 13 Pro Max, HTTP | 12.75 / 34.53 / 18.73% | 133.10 / 132.66 / 132.10 | 17.82 / 10.13 / 14.67 |
| Android API 35 emulator, connected idle | 0.47 / 11.74 / 5.08% | 175.99 / 172.99 / 173.66 | — |
| Android API 35 emulator, HTTP | 2.55 / 10.10 / 4.75% | 173.25 / 173.64 / 173.82 | 27.25 / 23.40 / 20.61 |

Example reached Connected and then the first HTTP response in 992 / 1,132 ms
on iPhone and 772 / 779 ms on Android. The second connection took 854 / 901 ms
and 794 / 802 ms respectively. The visible sweep costs an extra 6.26 CPU
points on iPhone and 4.61 on Android at idle. A matched-rate test would be
needed to isolate its effect while transferring data.

## Confirmed mobile findings

On the owned Android API 35 arm64 emulator, suspending the test tun2socks
child kept the PID alive and stopped forwarding while VPN capture persisted.
The previous periodic check counted completed telemetry ticks, making its
deadline drift when a statistics command took longer. After moving the check
to a monotonic interval, recovery reached the child but did not replace it.
Android's default graceful signal used by this Process implementation did not
reap a stopped child. The fixed service checks the launch identity and sends a
bounded forced signal only to its owned worker after graceful shutdown times
out. The test received its exact marker again in 42.0 seconds and confirmed
capture throughout the recovery. The baseline remained stalled at the test's
51.7-second limit. A separate guest sample measured roughly 8 ms CPU per
statistics subprocess on a quiet emulator.

The same emulator reproduced a separate stuck Xray process. The old VPN
could not reap the stopped-but-live Core and never resumed delivery in the
test window. The ordinary VPN launcher now uses the same process-identity
receipt and bounded reap for both children. The new Core restored the exact
test response in 38.106 seconds with capture preserved. The re-run for
paused tun2socks recovered in 38.916 seconds. Quick Start and proxy-only keep
their existing launch path. The device run used the published Android
runtime and covered the standard VPN path.

A separate fixed-rate Android stream verified 2,936,012,800 bytes and passed
18 pairs of private and routed health checks, then stopped at 9 minutes 24
seconds. The private read got EOF before the owned listener accepted it.
Android recovered to a new generation and the active stream was interrupted.
Observed peak CPU was 2.77% for Xray and 5.35% for tun2socks on measured windows.
The temporary process monitor had a gap, and the tunnel showed no signs of
sustained CPU escalation in the recorded windows. A subsequent 60-second
test checked all 314,572,800 bytes with the same worker generation.

A native Classic Core regression confirms that the managed SOCKS listener
can acknowledge an authenticated `CONNECT` and then return a zero-byte EOF.
It tests a working private listener, a denied socket-controller operation, and
a refused TCP connection after the controller permits the socket. Both failure
cases completed five outbound dial attempts.

Two follow-up emulator replays correlated the readiness EOF with socket FD
protection. After 314,572,800 bytes, the captured tunnel probe failed while
the preceding private probe had passed. Four broker ACK reads failed and one
descriptor transfer failed. After 157,286,400 bytes in the next replay, the
private probe itself reproduced the earlier EOF. All five outbound attempts
selected the correct Freedom route and then failed before TCP connect. The
broker rejected the handoffs while all eight workers were occupied by physical
DNS requests. These DNS requests may take up to ten seconds on API 35. The
original direct-handoff executor closed incoming protection connections when
its threads were busy. Readiness then restarted both workers and interrupted
the established download.

The fix keeps frame validation, UID checks, descriptor validation and
protection on the original executor. A complete DNS request transfers to a
separate bounded executor. A device regression holds eight DNS jobs in
resolution and verifies protection ACKs for real UDP and TCP descriptors
before releasing DNS. The old broker returned EOF in the same test. A DNS
job that fails admission still closes its own request.

The candidate replay checked every one of 3,145,728,000 bytes offered over
600 seconds at 41.94 Mbit/s. From request start through EOF it took 601.030
seconds. The worker generation stayed at one, all 40 private and captured
probe attempts succeeded, and the socket-protection executor rejected no
admissions while the DNS executor rejected 208 requests at capacity. The
diagnostic device APK used a test-only Core trace for that verification.

| Android API 35 process | Mean / peak CPU | RSS first / last / peak | Peak threads |
| --- | ---: | ---: | ---: |
| VPN service | 0.13% / 0.40% | 115.04 / 114.55 / 116.17 MiB | 35 |
| Xray | 1.62% / 2.78% | 37.88 / 45.12 / 45.12 MiB | 8 |
| Tun2socks | 4.54% / 5.73% | 19.25 / 34.38 / 34.38 MiB | 9 |

The table uses about 596 seconds of qualified sample intervals. Both native
workers grew in RSS over those intervals. Their late 50-second CPU means were
2.14% and 4.44%, respectively. The earlier failed replay has gaps in its
resource monitor, so it remains a separate measurement.

All seven broker device tests passed on the clean code, including allowlist
revocation while DNS is in flight and wakeup during broker shutdown. A
separate Android HTTPS connectivity check returned 204 with the test VPN
disconnected. The test emulator needed its own DNS startup setting to use
the Mac's configured resolver. The Mac VPN remained connected.

A follow-up used the same broker fixes and the packaged Android Core, with
the trace override disabled. It checked 3,145,728,000 exact bytes in 601.018
seconds including EOF. The worker generation stayed at one, with zero
readiness failures, worker exits or recoveries. Xray used 1.06% average CPU
and 54.75 MiB peak RSS. The Go-based tun2socks used 4.75% average CPU and
62.75 MiB peak RSS. The VPN service averaged 0.15% CPU and peaked at 114.82
MiB RSS. Each worker had 118 qualified CPU windows.

Tun2socks RSS grew from 20.50 to 62.75 MiB. Its resident file-backed pages
stayed at 11,392 KiB in the available mid/late samples. Anonymous resident
pages rose from 45,184 to 52,736 KiB, then stayed at that level for the last
observed 104 seconds. Those counters identify resident page types. A
separate diagnostic used the same two native binary hashes and added Go
collection traces to tun2socks. It checked the same 3,145,728,000 bytes in
601.026 seconds and held the VPN connected for 120.215 seconds of idle.
One worker generation remained throughout. Tun2socks CPU averaged 4.44%
under load and 0.05% during idle. Its live heap after collection peaked at
7 MiB, was 3 MiB at the last load collection, and 5 MiB at the idle collection.
RSS and anonymous resident pages ended at 33,024 and 21,248 KiB and held
those values during idle. The earlier 62.75 MiB peak did not recur, so its
cause remains open. Both runs retained the shipped Go memory policy.

### Android ten-minute VLESS transport matrix

The Android API 35 x86_64 emulator ran the release native workers through
VPN capture. Each profile verified 3,145,728,000 bytes in both guest and
origin receipts. The load target was 41.94 Mbit/s for 600 seconds. The
reported goodput includes connection setup and the final EOF. The worker
identities and ready generation stayed the same throughout each test.

| Transport | Measured seconds / Mbit/s | Initial / middle / final mean CPU | Overall mean / peak CPU | Peak RSS (service / Xray / tun2socks) |
| --- | ---: | ---: | ---: | ---: |
| REALITY Vision | 602.534 / 41.77 | 34.61% / 34.68% / 34.47% | 34.57% / 37.20% | 114.25 / 43.12 / 22.38 MiB |
| WebSocket/TLS | 601.040 / 41.87 | 8.85% / 8.68% / 8.82% | 8.78% / 9.82% | 116.38 / 43.88 / 24.25 MiB |
| XHTTP H2/TLS | 602.544 / 41.77 | 45.60% / 46.11% / 46.33% | 45.97% / 50.88% | 114.87 / 45.00 / 22.88 MiB |

CPU sums the three workers within each sampling window and uses one guest
vCPU as 100%. The reports contain 117, 117 and 116 usable CPU windows and
zero failed resource samples. Each transport used a separate hosted runner,
so compare the time trends within a transport. The trials do not isolate
the transport's contribution to differences between runners.

### Android 45-minute VLESS transport matrix

The Vision, WebSocket and XHTTP API 35 x86_64 tests each verified
14,155,776,000 bytes and 270 consecutive 10-second payload checkpoints
in the guest and the fixture. Each used one forwarding generation.
The CPU observer qualified 528–529 windows per transport with no
collection failures. XHTTP finished on its targeted rerun after the
original job failed to install the pinned NDK before starting any traffic.

| Transport | Measured Mbit/s including EOF | Mean CPU by 15-minute window | Overall mean / peak CPU | Peak RSS (service / Xray / tun2socks) |
| --- | ---: | ---: | ---: | ---: |
| REALITY Vision | 41.90 | 14.63% / 15.47% / 17.73% | 15.94% / 61.52% | 114.41 / 46.13 / 74.00 MiB |
| WebSocket/TLS | 41.92 | 15.29% / 15.34% / 15.44% | 15.35% / 17.09% | 114.36 / 44.75 / 22.38 MiB |
| XHTTP H2/TLS | 41.90 | 32.89% / 32.58% / 32.86% | 32.77% / 35.83% | 115.00 / 48.63 / 24.00 MiB |

Vision had four windows above 50% CPU, two pairs around 42:16–42:27 and
43:27–43:39. At the maximum, tun2socks used 41.41% CPU and Xray used
19.73%. During the first pair, tun2socks RSS stepped from 23.50 to 36.00
to 53.00 MiB. It reached 74.00 MiB near EOF while CPU repeatedly returned
to its lower range. The longest interval between complete 50 MiB guest
checkpoints was 10.034 seconds. Forwarding and worker identities persisted
throughout. The process-level RSS leaves the cause open.

The packaged x86_64 TUN executable matches the published AAR
`26.11.9-protect1`. Its build metadata reports Go 1.25.4, tun2socks
`57550350c847+dirty` and gVisor `1f30edfbb5d4`. The shipped local changes
behind that dirty flag are unknown. The VPN service passes MTU 1500 and an
authenticated loopback SOCKS endpoint and uses the runtime defaults for TCP
buffers and Go GC. The median Xray-to-tun2socks CPU ratio was 0.458 before
the episode and 0.464 across its four high windows. Both native workers
scaled together while higher tun2socks RSS persisted after the bursts.

An independent check aligned Android's application receipts with worker
CPU and RSS across five 45-minute runs. Each run crossed the 4, 8 and
12 GiB payload marks. All 15 marks had zero change in median tun2socks
RSS between the adjacent 30-second periods. Combined CPU changed by
−1.09 to +0.61 percentage points. In the original Vision run, the
12 GiB receipt interval ended at 2,460.60 seconds. The 61.52% peak
arrived at 2,541.57–2,546.69 seconds, with 12.40–12.45 GiB delivered
and a 17 MiB single-window rise in tun2socks RSS. A repeatable wrap at
exactly 4 GiB of cumulative application data does not fit the timing.
The original episode still lacks native-heap and raw-packet counters.

A diagnostic repeat used the same pinned tun2socks executable, the same
Vision fixture and the default GC policy. It verified 14,155,776,000
bytes in 2,702.492 seconds, followed by 120.104 seconds of connected
idle. The TUN worker kept one process identity. Combined CPU averaged
15.32% and peaked at 17.32%. The TUN worker averaged 10.36% under load,
peaked at 11.81% and averaged 0.05% during idle. TUN RSS rose from 17.0
to 23.5 MiB and remained at 23.5 MiB through idle. Anonymous RSS rose
from 5.5 to 11.5 MiB and also held through idle.

The TUN trace captured 420 collections during load and one during idle.
One sequence number was missing. The live Go heap after load collections
peaked at 3 MiB. The load collections reported 797.3 ms of aggregate GC
CPU across the 45-minute run. About 1.49 ms of reported GC CPU overlapped
the highest sampled process-CPU window. Between 42:00 and 43:00 the
combined CPU peaked at 16.08%, anonymous TUN RSS held at 11.5 MiB and ten
collections reported 20.13 ms of CPU. The trace describes this stable
repeat. The original late Vision CPU/RSS burst did not recur, so its cause
remains open.

The resource observer now records RX and TX byte, packet, error and drop
counters for the interface attached to the owned tun2socks descriptor.
The Android shell could read the interface's `/proc/net/dev` counters in the
local API 35 check. The owned test package's `run-as` identity supplied
the descriptor name. Process birth tick, network namespace and interface
inode checks keep samples from different workers or interfaces separate.
The observer reports CPU time per combined RX and TX packet for aligned
intervals with stable worker identities.

A local 60-second ARM64 regression passed with the pinned Android runtime
and controlled SOCKS traffic. It verified 314,572,800 bytes over one
generation. The observer attributed 11 load intervals covering 56.32
seconds, with 221,549 RX and 19,983 TX packets and zero interface errors or
drops in those intervals.

The hosted Vision replay with TUN counters verified 14,155,776,000
bytes at 41.904 Mbit/s over one generation, followed by 120.103 seconds
of connected idle. The observer obtained 510 aligned CPU/packet
intervals covering 99.50% of the load. It counted 12,120,398 RX and
3,406,039 TX packets without interface errors or drops.

| Load interval | Combined CPU mean / peak | Combined TUN packets/s | Total CPU per TUN packet |
| --- | ---: | ---: | ---: |
| Whole load | 33.71% / 37.64% | 5,774 | 58.39 µs |
| Minutes 38–42 | 33.51% / 37.64% | 5,755 | 58.22 µs |
| Minutes 42–44 | 34.02% / 36.35% | 5,718 | 59.51 µs |

During minutes 42–44, tun2socks RSS held at 23.61 MiB and anonymous RSS at
11.61 MiB. The trace captured 484 collections during the load and one
during idle with no missing IDs. The live Go heap peaked at 3 MiB. During
idle, RSS stayed at 23.61 MiB while combined CPU averaged 0.33%. The
previously observed spike was absent from this replay. The first run's
missing packet and GC counters leave the original cause open.

### Android tun2socks anonymous memory under load

An ARM64 API 35 emulator received exactly 209,715,200 bytes over REALITY
Vision. End-to-end throughput including connection and EOF was 39.88 Mbit/s
over 42.07 seconds. Twenty app-UID snapshots fell between 1.55 and 41.16
seconds of that transfer. The UID, parent, PID, start ticks and executable
hash matched the test worker before and after each read.

| tun2socks counter | First, KiB | Last, KiB |
| --- | ---: | ---: |
| smaps RSS | 21,016 | 33,536 |
| smaps anonymous / private dirty (each) | 9,272 | 21,724 |
| status anonymous RSS | 9,088 | 21,632 |
| status file-backed RSS | 11,392 | 11,520 |
| status shared-memory RSS | 128 | 128 |

The short run shows an increase in resident anonymous pages. Determining
the live Go heap requires its own measurements. The original late spike
occurred on x86_64. The optional emulator diagnostic now records five
aggregate smaps counters at worker startup, every 60 seconds, and after
an 8 MiB change in status RSS. It records unavailable samples separately.

The first hosted x86_64 replay with smaps ended on a TLS body read timeout
after roughly nine minutes. The last saved checkpoints confirmed
2,778,726,400 verified bytes on the guest and 2,831,155,200 sent on the
origin. Checkpoints were spaced 50 MiB apart, so subtracting the two does
not measure lost bytes. All three native process identities stayed stable.
CPU peaked at 36.14% across the sampled intervals, tun2socks RSS peaked at
22.5 MiB, and the 96 GC records reported at most 2 MiB of live Go heap.
All nine smaps reads succeeded. Anonymous RSS reached 11,280 KiB.

In the last two complete samples TUN RX fell from 29,620,268 to 1,104,298
bytes and combined CPU from 34.08% to 3.39%. The crash buffer was empty.
The test did not reach its 45-minute checkpoint. The cause of the data
pause remains open. Sender and receiver now preserve a failed block's
complete-byte lower bound and timing before teardown.
[Android stalled Vision transfer](https://github.com/XIIIFOX/flutter_vless/actions/runs/47401619089)

### One Android TLS flow stops while new connections succeed

The controlled origin offered 5 MiB/s. CPU sums the VPN service, Xray and
tun2socks over complete guest intervals inside each transfer. For a timeout
the byte count includes only completely verified 1 MiB blocks. The elapsed
time includes the final read deadline. Each worker kept one identity, with
zero observed TUN errors or drops during the sampled intervals.

| Run | smaps | Elapsed | Verified bytes | CPU mean / peak | Peak tun2socks RSS | Result |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| [47405140009](https://github.com/XIIIFOX/flutter_vless/actions/runs/47405140009) | On | 521.478 s | 2,680,160,256 | 33.76% / 37.90% | 22.38 MiB | Read timeout |
| [47510958199](https://github.com/XIIIFOX/flutter_vless/actions/runs/47510958199) | On | 602.517 s | 3,145,728,000 | 25.13% / 28.30% | 21.88 MiB | Exact EOF, 41.77 Mbit/s |
| Same matrix, separate VM | Off | 510.729 s | 2,621,440,000 | 45.34% / 52.22% | 22.75 MiB | Read timeout, fresh TLS verified after 2.516 s |
| [47511839132](https://github.com/XIIIFOX/flutter_vless/actions/runs/47511839132) | On | 508.839 s | 2,614,099,968 | 39.80% / 44.53% | 23.88 MiB | Read timeout, fresh TLS verified after 2.522 s |

Both fresh probes matched the origin token and EOF while the original socket
was still open. There was one Connected event and zero local probe failures.
The maximum live TUN heap reported by GC was 2–3 MiB. Removing smaps collection
was insufficient to prevent the timeout.

The final run sampled three host TCP sockets. The emulator-facing socket
stopped acknowledging new data and entered TCP persist with 4,172,621 bytes
queued. Next, the peer accumulated 11,656,011 unread bytes from the origin.
The origin entered persist with 3,030,175 bytes queued. Its write then timed
out. This sequence locates the initial backpressure downstream of the host
peer. The guest log records a Wi-Fi scan within ten seconds before each
read timeout. The time correlation alone leaves the cause open.
[Measurements and TCP queues](evidence/android-vision-stalls-2026-12-05.json)

The [Wi-Fi scan control](https://github.com/XIIIFOX/flutter_vless/actions/runs/47513307490)
requested scans after 100 and 200 MiB on separate API 35 guests. Both scans
completed in both guests. With VPN capture absent, the second scan coincided
with a stalled direct TLS read. The last complete block brought the verified
total to 211,812,352 bytes. The host socket entered TCP persist and a fresh
TLS connection verified the token and EOF 486 ms after timeout. The Vision
guest verified all 314,572,800 bytes and EOF in 62.530 seconds. Its three
processes averaged 21.19% CPU with a 25.73% peak across 11 intervals.
This reproduces a single-flow timeout on the emulator independently of the
VPN. The experiment leaves the cause of each earlier timeout open.

The scan-only fixture now observes the same TLS stream for up to 20 seconds
and fails the check if a 1 MiB block takes five seconds or more. All ordinary
read deadlines stay at five seconds. In the
[timed scan repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/47515262006)
the Vision stream recovered on its own after slow blocks of 4,736 and
4,729 ms immediately following the two scans. One generation verified
314,572,800 bytes and EOF in 62.530 s. Combined CPU averaged 22.36%
and peaked at 27.67%. The direct guest's longest block took 371 ms
and it verified the same body in 60.685 seconds. The Vision job needed
a retry after a Maven dependency download returned HTTP 429. An
[earlier diagnostic](https://github.com/XIIIFOX/flutter_vless/actions/runs/47514593809)
finished its direct transfer in 60.647 s with a 1,733 ms maximum block,
but the harness counted a second test completion for the EOF notification.
The corrected fixture writes the receipt to the device log.

The [cellular emulator control](https://github.com/XIIIFOX/flutter_vless/actions/runs/47514093023)
carried REALITY Vision over the simulated mobile network. The hosted
guest verified 14,155,776,000 bytes over 270 consecutive 50 MiB checkpoints
and EOF in 2,702.007 seconds, including startup and shutdown at the stream.
The rate was 41.912 Mbit/s. The largest interval between checkpoints was
10.047 seconds. One VPN generation completed the transfer and another
120.104 seconds of connected idle. The 517 complete load samples counted
10,778,246 RX and 1,715,195 TX packets with zero TUN drops or errors.

| Interval | Service + Xray + tun2socks CPU mean / peak | tun2socks RSS at last sample |
| --- | ---: | ---: |
| Minutes 0–15 | 13.41% / 14.97% | 24.50 MiB |
| Minutes 15–30 | 13.38% / 15.55% | 25.00 MiB |
| Minutes 30–45 | 13.33% / 14.97% | 25.50 MiB |
| Minutes 42–44 | 13.56% / 14.75% | 25.50 MiB |
| Connected idle | 0.31% / 0.96% | 25.50 MiB |

CPU averaged 13.37% overall. Peak RSS by process was 112.72 MiB for the
service, 44.50 MiB for Xray and 25.50 MiB for tun2socks. All 344 consecutive
TUN collections reported 505 ms total GC CPU and at most 4 MiB of live heap.
Different VM hardware, network and packet rates preclude attributing
the CPU difference between the Wi-Fi and cellular runs to a code change.

### Android Vision at two packet rates

The owned ARM64 API 35 emulator ran three 120-second full-tunnel Vision legs
on the same pinned runtime. The test socket advertised its default TCP MSS,
then 1,024 bytes, then its default again. Each leg verified all 629,145,600
payload bytes with the same SHA-256, kept one ready generation and recorded
zero TUN errors or drops during sampled load. Throughput comes from body
checkpoints and excludes TLS setup and the final EOF.

| TCP MSS | Verified Mbit/s | TUN RX / TX packets/s | Combined CPU mean / peak | Combined CPU per packet | Steady / full-load peak tun2socks RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default before | 41.945 | 4,195 / 889 | 6.09% / 6.64% | 11.99 µs | 31.88 / 34.00 MiB |
| 1,024 bytes | 41.945 | 5,461 / 873 | 6.98% / 7.59% | 11.01 µs | 36.88 / 36.88 MiB |
| Default after | 41.939 | 3,949 / 430 | 5.24% / 5.65% | 11.95 µs | 37.13 / 40.00 MiB |

CPU and packet rates use 18 aligned sample windows between seconds 10 and
110 in each leg. CPU sums the service, Xray and tun2socks as a share of one
guest vCPU. The smaller MSS raised the combined packet rate by 25% and 45%
against the controls. Both controls were lower in CPU, while the largest
RSS peak occurred in the final default-MSS leg. This bounds the effect of
packet rate in a short matched ARM64 run. The earlier x86_64 event at minute
42 still lacks evidence that attributes its CPU and RSS rise to packet rate
or to GC.

The Android instrumentation test accepts `fixtureTcpMaxSeg=0` for the
default socket and `fixtureTcpMaxSeg=1024` for the smaller MSS. The option
applies only to the owned Vision test fixture on API 29 or later. A
ten-second API 35 smoke of the checked-in test verified all 52,428,800
expected bytes by both content and SHA-256, with one ready generation.

### Android proxy, routing, and failover

The current-source API 35 test suite passed explicit proxy-only capture
exclusion, Classic domain split routes across a real Xray worker restart,
and bidirectional traffic through the typed VPN routes with matching
counters. The typed leastPing case passed in 8.927 seconds. It routed HTTP
and uncached A/AAAA lookups through the primary and then the fallback,
verified blackhole behavior with both peers down and kept the direct path
working.

The checked-in API 35 regression also exercised all four strategies
through both start modes using the packaged stock Core. The entire
`CallerRootDnsDeviceTest` class passed 8/8 with no skips.

| Strategy | Proxy-only case time | VPN case time | Selection check |
| --- | ---: | ---: | --- |
| random | 0.184 s | 0.881 s | Both exit markers across 32 new sockets |
| roundRobin | 1.095 s | 0.889 s | Strict alternation for 12 new sockets |
| leastPing | 2.314 s | 2.395 s | Both peers probed, fallback and primary restoration |
| leastLoad | 29.036 s | 20.050 s | Both peers probed, fallback and primary restoration |

These are functional case times including start and scheduled probes. For
both measured strategies, the direct route stayed available when group
traffic was blocked, and traffic returned to the primary after health
recovery. The regression uses actual proxy and VPN entry points and owned
loopback peers. A separate preceding failure of a test-authored random
profile came from specifying fallback without an Observatory. Example
only adds fallback to the two measured strategies.

An earlier signed Example test used the stock Core and positively verified
all four strategies over proxy-only on the API 35 emulator. Random reached
both marked exits in twenty new connections. Round robin alternated twelve
consecutive connections after a startup retry. LeastPing and leastLoad
each selected the faster exit in eight out of eight connections after the
Core probed both peers. A separate five-minute proxy-only round-robin run
verified 1,275,068,416 bytes at 33.923 Mbit/s, with 304 connections on each
exit and zero recoveries. These runs precede the current-source VPN matrix.

### iOS diagnostic log writes

iOS provider diagnostics rewrote the whole bounded App Group log after every
message. A regression now verifies immediate in-memory visibility, burst
coalescing, shutdown flush behavior and stale scheduled-write invalidation.
The host Swift suite covered 330 tests with one pre-existing skip. The
instrumented 30 MiB policy comparison on a standalone ARM client measured
fewer GC cycles for lean Vision and a small WS profile after increasing GOGC.
Near or beyond the 30 MiB budget, XHTTP and round robin still collected
frequently. The iPhone candidate retains the existing Go policy.

### macOS diagnostic log writes

The macOS provider also rewrote its entire App Group log at each callback.
The release change reuses the bounded iOS batching behavior. The in-memory
snapshot is current on each call. The first entry, provider admission and
HEV exit write immediately. Stop flushes pending entries after its teardown
callbacks. Pending jobs from the previous configuration cannot overwrite the
current buffer. The live diagnostics and balancer-selection settings still
gate the separate balancer snapshot.

One Apple Silicon process ran the old and new stores in A/B/B/A order against a
temporary directory. The dense test produced 200 synthetic messages in each
of 12 flush windows. Both implementations retained the same 51 final messages
after normalizing timestamps. The file was 16,177 bytes in all four runs.

| macOS store workload | Successful writes, old → new | Bytes submitted to file writes, old → new | Process CPU time, old / new |
| --- | ---: | ---: | ---: |
| 2,400 messages in 12 windows | 2,400 → 13 | 38,389,744 → 194,090 | 587–621 ms / 4.55–4.67 ms |
| 30 messages in 30 windows | 30 → 30 | 141,234 → 141,234 | 6.85–7.37 ms / 4.90–5.33 ms |

These measurements isolate the store. The late 430.59% sample was taken in
a signed VPN process, where Go GC stacks were observed. Its log rate was
not established. An abrupt termination can lose pending ordinary messages
before the next scheduled write. The app snapshot, store regression tests
and independent unified logs cover different parts of shutdown.

The hosted Apple startup and session suites passed on both architectures.
They include live log policy changes, retention bounds and explicit stop.
The diagnostic build also read process CPU and RSS in the native unit test.
[Apple Silicon checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/47396442990) ·
[Intel checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/47396435295)

## Earlier iPhone device baseline

The December 2 baseline used the signed release Example on the iPhone 13 Pro
Max, the same VLESS/TCP profile, and two controlled download streams. It
verified 397,388,260 bytes in 46 completed requests over about 210 seconds
(15.1 Mbit/s), with zero failed requests. A separate three-connection test
verified an exact 8 MiB each time. Physical memory is the iOS provider's
`phys_footprint`. The connection CPU figures summarize roughly eight seconds
around each attempt. The load figures use the measured resource windows in
each phase.

| Phase | First exact transfer or load interval | XrayTunnel mean / peak CPU | Peak physical footprint |
| --- | ---: | ---: | ---: |
| First connection | 989 ms | 8.16% / 12.22% | 15.24 MiB |
| Second connection | 1,129 ms | 8.67% / 13.36% | 16.06 MiB |
| Third connection | 1,143 ms | 8.79% / 13.43% | 16.06 MiB |
| Start of load | 0–30 s | 22.12% / 31.53% | 17.60 MiB |
| Sustained load | 30–180 s | 21.36% / 37.18% | 18.00 MiB |
| End of load | 180–210 s | 19.36% / 27.91% | 16.83 MiB |

The earlier native iPhone `proxyOnly` leastPing A/B delivered 400,556,032 bytes
per leg for 180 seconds. That scope includes the Example, embedded Xray and the
traffic generator in one process. CPU and footprint from that run should be
compared with the same proxy setup.

## Diagnostic builds

macOS Example 132 was signed separately. Its VPN provider uses the test-only
192 MiB budget and exposes runtime metrics at the existing traffic-log
cadence. Its proxy path continues to use the original 30 MiB policy. The
installed Example remained on build 131 while testing on isolated fixtures.

macOS Example 136 is a signed arm64 diagnostic build with the same 192 MiB
VPN policy and both packet queues enabled. The packaged provider includes
both queue and Go runtime metric symbols. It remains in the build directory.
The active desktop VPN remained connected through compilation and signing.

macOS Example 137 is a signed arm64 Release for the local Mac. It uses
the 192 MiB Xray archive from 136 and the branch's newer HEV mailbox ABI.
Provider sources match `88c3be93`. Its existing watchdog now records current
resident bytes, cumulative process CPU microseconds, HEV packet and byte
counters, endpoint-plan generation and readiness. Ready samples also record
Go runtime counters at the same monotonic timestamp. The five-second minimum
interval uses watchdog ticks and continues independently of Flutter UI polls.
The separate Release built with the metrics flag off omitted the sampler.
The signatures and entitlements matched the existing provisioning scope.
The artifact was staged without starting or installing it.

iPhone Example 135 was signed, installed and launched on the attached test
phone. The diagnostic provider records cumulative CPU, physical footprint,
generation, forwarding state and byte counters at five-second intervals. The
measurement starts when the user connects Example and uses the existing
30 MiB Go policy. The 16:24–16:34, 17:39–18:31 and 18:56–19:41 Moscow
observations saw the Example app running without a provider process.
All three collectors ended with zero tunnel resource samples.

The iOS resource sampler is reproducible with the
`FLUTTER_VLESS_IOS_RESOURCE_DIAGNOSTICS` Swift compilation condition. It
samples the provider every five seconds and bounds a session to 1,441 rows.
Copy `fv-ios-provider-resources-v1.csv` from the Example App Group with
CoreDevice over USB and preserve each snapshot if the provider restarts.
`python3 tool/summarize_ios_provider_resources.py snapshot.csv ...` merges
overlapping copies from the same device boot, reports CPU as a percentage of
one core and physical footprint in MiB, and flags incomplete coverage around
process or generation changes, counter resets and gaps of at least ten seconds.
The longest zero-inbound window with positive outbound traffic reports an
observed forwarding symptom. Use the independent traffic fixture's digest and
byte count to establish end-to-end delivery. The iPhoneOS Release build passed
with and without the flag. The diagnostic binary contained the CSV marker and
the standard binary omitted it. Four parser regression tests cover USB
snapshot overlap, stalled forwarding, gaps, resets and invalid samples.

### Physical iPhone with a separate performance profile

A signed Example created a dedicated iOS VPN manager, initially disabled
with On Demand off. The test routes a single IPv4 host through the real
Packet Tunnel, HEV and Xray to a VLESS RAW/TCP peer on the local network.
The separate manager has its own Keychain reference. SHA-verified test and
ordinary builds preserve the existing profile selection. The first start
revealed that two system protocol exclusions defaulted to enabled and were
rejected by the provider. The test host saved explicit values on its own
manager, reloaded them and started the extension successfully.

Build 140 reached Connected in 315.46 ms and received response body data
355.69 ms after the start request. Sender and receiver independently
confirmed all 52,428,800 bytes, followed by EOF and a verified disconnect.
The origin averaged 37.51 Mbit/s and the phone averaged 28.56 Mbit/s from
request to EOF (14.69 s). Its longest observed delivery gap was 226 ms.
Across two provider CPU windows (10.49 s total), the mean was 23.83% of
one core and the peak was 24.36%. Physical footprint rose from 9.66 to
13.44 MiB. The one five-second window wholly inside payload verification
averaged 23.25% CPU. The short run missed the offered 41.94 Mbit/s.

In the next session on build 142, Connected took 203 ms. A manual pause
ended the run after 1,052.83 seconds. The iPhone verified 3,552,675,988 bytes
at 27.00 Mbit/s, with a maximum delivery gap of 3.50 s. Provider CPU averaged
32.53% of one core and peaked at 51.92%. First and last minute means were
32.41% and 32.95%. Physical footprint went from 9.56 to 14.13 MiB and peaked
at 14.19 MiB. The intentional shutdown interrupted the expected 45-minute
body. The sender and receiver counts at shutdown cannot measure packet loss.

Build 144 reached Connected in 317 ms and the first body byte in 343 ms.
The phone verified 8,166,138,904 bytes in 1,880.41 seconds at 34.74 Mbit/s
before reporting a transport error. The largest observed body gap was
2.91 seconds. CPU averaged 37.64% across 375 provider windows and peaked
at 49.88%. First and last minute means were 44.50% and 35.56%. Physical
footprint started at 9.88 MiB, ended at 14.69 MiB and peaked at 15.10 MiB.
The same HEV generation was ready at the last sample, 4.95 s before the
error. The app then disconnected and disabled its test manager. Sender
progress was 8,168,210,432 bytes at shutdown. The session missed its
duration, speed and full-payload targets. The transport error lacks the
socket code required to attribute it. The attempted direct Wi-Fi control
reported `localNetworkDenied` before receiving any payload.
[Device measurements and sender progress](evidence/ios-physical-lan-2026-12-05.json)

#### Reproducing the iPhone run

The [device overlay](../../tool/fixtures/ios-owned-profile-142.patch)
recreates the five changed files for the build 142 fixture on test commit
`c1450dd94948b3aa8e50b2f238b922cdaee33bde`. The sixth source, the log
store, is already identical on that commit. In a separate checkout apply
the overlay and build the signed device Release with the existing Packet
Tunnel, Keychain and App Group entitlements. The two Swift conditions for
the measurement build are `FLUTTER_VLESS_IOS_RESOURCE_DIAGNOSTICS` and
`FLUTTER_VLESS_IOS_OWNED_PERF_RUNNER`. The standard restoration build
uses only the first condition.

1. Launch the signed Example with `--flutter-vless-owned-perf=preflight`.
   Copy its receipt from `tmp/fv-ios-owned-perf-result.json` in the
   Example app container via USB. The receipt contains its Wi-Fi address.
2. Run the [local peer](../../tool/fixtures/ios_owned_profile/ios_owned_traffic.py)
   in `prepare` mode with the host's existing en0 IPv4 address, the
   phone's Wi-Fi IPv4 address, and a new private state directory. Copy
   only its private `phone-input.json` to `tmp/fv-ios-owned-perf-input.json`
   in the Example container. Launch the `create` phase and verify the
   saved manager. Keep the peer state outside Git for repeat runs.
3. Start the peer in `serve --mode smoke` with that state directory and
   the local Xray executable. Run the phone phase `smoke`. The transfer
   phases take the additional launch argument
   `--flutter-vless-owned-perf-exclusive-vpn-confirmed`. For a full
   test, use `serve --mode soak` followed by the phone phases `first`
   and `reconnect`. The peer's help lists the bind and executable
   arguments. Each phase streams ordered 64 KiB blocks and checks EOF.
4. Save the phone's JSON receipt and the numeric resource snapshot from
   `tmp/fv-ios-owned-perf-provider.csv` before the next phase. The
   `collect` phase can export a saved snapshot after stopping. Compare
   phone and sender results with the
   [receipt checker](../../tool/fixtures/ios_owned_profile/audit_owned_traffic.py).
   Stop the local peer and restore the standard signed Example after the
   test provider has stopped. The saved test manager can be reused with
   the same peer address, credentials and port.
   If the first phase ends early, keep its partial receipt and run
   `serve --mode reconnect` separately after confirming the test tunnel
   stopped. Pass both origin receipts to the checker using
   `--reconnect-server`. It records the fresh peer process explicitly.

#### Isolating the provider from the Wi-Fi peer

Apply the [146 delta](../../tool/fixtures/ios-owned-profile-146-delta.patch)
after the 142 overlay. Add `FLUTTER_VLESS_IOS_LOOPBACK_FIXTURE` to both
existing fixture build conditions. The saved test manager still intercepts
only `198.18.0.10/32`. The separate Runner hosts an authenticated Xray
peer and a paced origin on loopback. A direct Wi-Fi comparison requires
Local Network permission for Example. The loopback phases are independent
of that permission. The delta records network error codes, path changes
and app background events for future interrupted runs.

1. Generate a two-hour certificate with
   [prepare_owned_tls.py](../../tool/fixtures/ios_owned_profile/prepare_owned_tls.py).
   Pass the pinned Xray executable and a new private output path.
   Copy the input over USB to `tmp/fv-ios-owned-loopback-tls-input.json`
   in the Example container before each TLS leg. Runner removes the file
   on read and sends only the leaf certificate pin to the provider.
2. Use `--flutter-vless-owned-loopback-transport=vision-tls`, `ws-tls`
   or `xhttp-h2-tls` with the owned profile consent argument and
   `--flutter-vless-owned-perf=loopback-smoke`, `loopback-first` or
   `loopback-reconnect`. These phases measure 10, 2,700 and 10 seconds
   respectively. The outer transport uses TLS. The inner HTTP body is
   plaintext, so the nested HTTPS fast path requires a separate test.
3. Select `loopback-balancer` with `vision-tls-balancer` to check two
   peers with distinct ports and replies. `loopback-replace` requests an
   HEV replacement and times delivery through the new generation. Preserve
   each `tmp/fv-ios-owned-loopback-origin-<node>-<attempt>.json` alongside
   the phone receipts and restore the ordinary build after the last phase.

The [host verifier](../../tool/fixtures/ios_owned_profile/verify_loopback_tls.py)
exercised all seven configurations against the pinned Core. Wrong certificate
pins blocked delivery on each TLS transport. The two-peer case reached
both distinct origins.

#### Recording Go pressure on iPhone

The signed 147 fixture adds one read-only runtime metrics getter to the
same iOS Core and retains the 30 MiB mobile policy. In a separate checkout
of `588fdd3c`, apply the [SDK delta](../../tool/fixtures/ios-owned-sdk-147-metrics.patch).
Build `ios/build_xray_ios.sh` with `XRAY_IOS_RUNTIME_METRICS=1`,
`XRAY_IOS_TARGET=ios/arm64` and `XRAY_BALANCER_DIAGNOSTICS=0`.
Apply the [provider delta](../../tool/fixtures/ios-owned-profile-147-metrics-delta.patch)
after the 142 and 146 overlays and use that SDK in the disposable signed
Example with `FLUTTER_VLESS_IOS_RUNTIME_METRICS` enabled.

The existing five-second sample records live heap, heap goal, allocations,
GC cycles and CPU classes. Match `fv-ios-owned-go-runtime-v1.jsonl` to
the provider CSV with [summarize_go_metrics.py](../../tool/fixtures/ios_owned_profile/summarize_go_metrics.py)
and `--require-mobile-limit`. Matching requires the same process, generation
and monotonic timestamp. Go's CPU-class estimates can include idle marking
and should be interpreted alongside the OS process CPU measurement.
The launch argument `--flutter-vless-owned-perf-disable-go-metrics`
turns off the additional sampler for an overhead control.

#### Signed iPhone 147 results

An iPhone 13 Pro Max received and verified 14,155,776,000 bytes and EOF
through the installed extension in 2,702.01 s. The on-device Vision TLS
peer sent 41.943 Mbit/s. The receiver averaged 41.912 Mbit/s including
stream closure. Its longest gap between body reads was 33.48 ms.
Connection took 210.31 ms and the first body byte arrived in 227.73 ms.
The provider kept the same process and HEV generation. Across 540
windows its CPU averaged 21.61% of one core and peaked at 22.46%.
Physical footprint started at 9.80 MiB, peaked at 14.88 MiB and
finished at 14.61 MiB.

| Minutes into transfer | CPU mean / peak | Estimated Go GC CPU | Peak footprint, MiB |
| --- | ---: | ---: | ---: |
| 0–15 | 21.86 / 22.46% | 0.059% | 14.33 |
| 15–30 | 21.12 / 22.30% | 0.056% | 14.78 |
| 30–45 | 21.85 / 22.32% | 0.061% | 14.88 |
| 42–44 | 21.97 / 22.21% | 0.064% | 14.66 |

Only complete sample pairs inside each interval enter its average.
The ready provider kept GOGC 10 and a 30 MiB limit. Its marked live
heap stayed between 1.87 and 1.92 MiB, and Go's GC CPU limiter never
activated. The first pre-start record can precede the mobile policy.

Each short connection verified 52,428,800 bytes and EOF. The sender
averaged about 41.98 Mbit/s. The receiver's timer included roughly
one or two additional seconds through EOF. This reduced short-transfer
rates as shown below. CPU peaks use the few five-second windows available.

| Profile | Connected / first byte, ms | Receiver Mbit/s | Max body gap, ms | CPU mean / peak | Peak footprint, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| reconnect | 203 / 219 | 34.93 | 16.42 | 21.32 / 21.84% | 12.92 |
| ws-tls | 213 / 231 | 38.09 | 13.41 | 31.97 / 32.47% | 13.14 |
| xhttp-h2-tls | 205 / 228 | 34.91 | 16.79 | 29.64 / 29.93% | 13.74 |
| raw | 208 / 215 | 34.95 | 105.64 | 10.35 / 11.07% | 12.47 |
| ws | 214 / 222 | 38.13 | 15.11 | 18.36 / 18.76% | 13.14 |
| xhttp | 214 / 223 | 34.95 | 105.45 | 16.92 / 17.60% | 13.05 |
| vision-metrics-off | 210 / 222 | 34.94 | 19.45 | 21.00 / 21.60% | 12.77 |

After a deliberate HEV stop, generation 3 replaced generation 2 and
became ready in 3.520 s. The first new body byte followed at 3.541 s.
Both transfers verified 50 MiB. The Vision round-robin test separately
verified 50 MiB each from node A and node B. The pinned-Core verifier
rejected wrong destinations, ports and certificate pins. The iPhone
rejected a launch without explicit selection of the owned profile.

The separate direct Wi-Fi control returned `localNetworkDenied`.
The on-device peer isolates the provider from LAN and remote-server
variability. The earlier interrupted LAN transfer is still unexplained.
The temporary profile was disabled and the signed ordinary Example
139 was restored. The test left no running tunnel or listener.
[Per-phase receipts and intervals](evidence/iphone-147-2026-12-05.json)

### Capture the lead-up to a late Go CPU spike

A scratch [Go flight recorder](https://go.dev/blog/flight-recorder) on
Apple Silicon retained three complete GC mark phases leading up to a
trigger. Go 1.27.3 decoded the private 9,922-byte trace offline. A
synthetic 6 MiB allocation fixture verified the same SHA-256 with
recording enabled and disabled. Four tests covered one-shot operation,
private output, refusing to overwrite an existing trace, and rejecting
a truncated trace at the hard file-size limit.

On a native Apple Silicon host, an instrumented standalone Xray 26.11.9
then carried VLESS REALITY/Vision traffic through a controlled TLS origin.
Within each budget the binary and configuration were identical on all three
legs. Every 60-second leg verified 314,572,800 bytes over 960 connections at
41.94 Mbit/s. Five-second payload windows remained positive throughout.

| Go budget | CPU off / on / off, % of one core | GC cycles off / on / off | Extra traffic-window RSS growth | History before trigger | Mark phases retained | Capture + stop |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 192 MiB | 5.88 / 5.73 / 6.02 | 5 / 6 / 5 | +1.37 MiB | 20.92 s | 2 | 1.97 ms |
| 96 MiB | 91.23 / 89.63 / 90.59 | 1,861 / 1,869 / 1,826 | +1.49 MiB | 20.85 s | 644 | 7.39 ms |

RSS growth in this comparison starts at the beginning of each leg's traffic,
after arming the recorder. The absolute high-water marks already differed
between processes before load. The reusable `macos-vision-flight-cost`
Actions job also samples process RSS before arming and compares the growth
against both controls. It enforces exact delivery, the 1% speed tolerance,
at most 3 extra CPU percentage points, 8 MiB extra RSS growth, and at least
20 seconds of trace history. The recorder is compiled only into the explicit
standalone fixture with the `flutter_vless_fixture_flight` tag. The private
trace is decoded on the same host. The exported receipts contain aggregate
measurements and hashes. Signed providers still require their own sustained
check past the original failure at minute 42.

The [hosted Apple Silicon replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/47395068296)
measured RSS before arming in every leg. The 192 MiB case met all four gates.
At 96 MiB the CPU gate failed. The two off controls differed by 7.38 points,
so this run also shows substantial variability under GC pressure. The
recorder remains restricted to the test process. All six legs delivered
314,572,800 bytes each over 960 connections with 12 positive payload windows.

| Go budget | CPU off / on / off | CPU delta against mean of controls | Extra RSS growth from pre-arm | Pre-trigger history / complete marks | Speed range |
| --- | ---: | ---: | ---: | ---: | ---: |
| 192 MiB | 7.19 / 7.98 / 7.17% | +0.80 pp | +1.11 MiB | 20.99 s / 2 | 41.85–41.89 Mbit/s |
| 96 MiB | 106.83 / 106.92 / 99.45% | +3.78 pp | +1.51 MiB | 20.62 s / 360 | 41.85–41.87 Mbit/s |

### Signed macOS runner coverage

The [historical signed preflight](https://github.com/XIIIFOX/flutter_vless/actions/runs/47101186653)
stopped at missing provisioning credentials on Intel. The arm64 leg was
cancelled. The workflow currently ends at signature verification, before
starting the provider. A hosted real-VPN run requires a valid development
profile and a logged-in user session with VPN permission. GitHub documents a
stable Intel runner UDID and a changing arm64 identity, so signing and
execution must share the same VM for the arm64 test.
[Apple provider deployment](https://developer.apple.com/documentation/technotes/tn3134-network-extension-provider-deployment)
and [GitHub runner signing](https://docs.github.com/en/actions/reference/runners/github-hosted-runners#limitations-for-arm64-macos-runners)
describe those constraints.

On December 5 the local Example, XrayTunnel and VlessControls development
profiles each excluded the hosted Intel runner. None of the four installed
Mac profiles permitted that runner. The repository and the dedicated Actions
environment had no team signing credentials configured. Local signing of
build 150 covers the development Mac.

Once provisioned, the first smoke should verify the saved test manager and
the identity of the actual provider process from the signed bundle. The
Example applies full-tunnel routing. Use an owned remote peer and a separately
addressed test origin, verify runner control-plane reachability during the
smoke, and stop the Example on a bounded deadline. For acceptance, keep the
same signed provider on a 45-minute owned 41.94 Mbit/s workload. Require exact
application payload and continuous progress, alongside its CPU, RSS, HEV
counters and the instrumented SDK's Go runtime metrics.

## Matched macOS Intel packet bridge

One Intel runner ran the old bridge, the single-copy receive candidate, and
the old bridge again with identical HEV and Xray binaries, 1,460-byte MSS and
4,000-byte MTU. CPU subtracts the source and sink thread counters from the
fixture process. Each main window and each restart delivered all expected
bytes.

| Bridge | Sustained interval | Throughput | Estimated tunnel CPU | Last load window | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reference before | 120 s | 41.93 Mbit/s | 64.87% | 63.87% | 25.57 MiB |
| Single-copy receive | 600 s | 41.94 Mbit/s | 61.33% | 62.75% | 25.80 MiB |
| Reference after | 120 s | 41.92 Mbit/s | 51.10% | 48.28% | 25.16 MiB |

The 600-second leg delivered 3,145,728,000 exact bytes and its restart
delivered another 52,428,800 exact bytes. The first restart packet appeared
after one millisecond in the fixture. The candidate peaked at 70.92% on a
ten-second window. Reference measurements vary by 13.77 percentage points,
so this run shows preserved throughput and leaves the CPU benefit and the
under-50% target unproven. The installed Network Extension requires a
separate check.

A separate one-minute Intel pair with the published HEV and the earlier
bridge reference `a17f989d` measured 48.83% versus 45.26% median estimated
tunnel CPU at 41.93 and 41.89 Mbit/s. Each leg delivered 314,572,800 exact
bytes. In that run the separate legacy fixture omitted the MSS, averaged
6,575 downlink packets/s instead of about 3,600, and used 103.33% estimated
tunnel CPU while achieving 28.02 Mbit/s before restart hit its wall-time limit.
The legacy and matched cases differ in packet workload. The one-minute
result is a separate checkpoint from the longer matched comparison.

The follow-up stack run again verified 314,572,800 bytes per leg at
41.92 and 41.91 Mbit/s, around 3,600 downlink packets/s for both over the
complete window. The weighted estimated tunnel CPU was 65.65% and 58.55%.
Candidate whole-process system CPU averaged 61.61%, including some fixture
work. The equivalent estimate after subtracting all fixture CPU gives a
38.28 percentage-point lower bound for tunnel system CPU. The snapshots
contain HEV vector reads/writes, datagram send/receive, and readiness
callbacks. The frequent sleeping `kevent` and pthread frames are thread
states. During each unprofiled load only four Go GC traces were observed.

A same-binary A/B/A experiment then changed only the advertised TCP MSS.
It held the Intel runner, bridge, 4,000-byte MTU, HEV, Xray, offered rate and
ACK cadence constant. Every leg transferred 314,572,800 exact bytes and
verified another 52,428,800 after restart. Each interval lasted one minute.

| Leg | Advertised MSS | Downlink packets/s | Verified Mbit/s | Estimated tunnel mean / peak CPU | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Control before | 1,460 bytes | 3,599 | 41.91 | 67.55% / 69.17% | 25.09 MiB |
| Larger segments | 3,960 bytes | 1,367 | 41.92 | 26.70% / 29.22% | 25.02 MiB |
| Control after | 1,460 bytes | 3,600 | 41.92 | 69.41% / 79.89% | 25.47 MiB |

This isolates the effect of segment size and the resulting packet rate at
the same throughput. The tunnel used about 188–195 ms of CPU per 1,000
downlink packets. The under-50% result applies to the larger-segment case.
The 1,460-byte packet-path target and the signed Network Extension remain
open qualification checks.

The saved live Apple Silicon build 131 counters used a 4,000-byte tunnel
MTU. In 22 equal-connection windows near the fixture rate (38–45 Mbit/s),
the inbound byte-to-packet ratio was 2,569 bytes overall and every
window's average exceeded 1,500 bytes. This ratio combines tunnel traffic
and does not report TCP MSS. A new Intel sweep included MSS 2560 between the
1460 and 3960 fixtures, keeping the offered rate and MTU fixed.

| Leg | Advertised MSS | Downlink packets/s | Verified Mbit/s | Mean / 10 s peak CPU | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Control before | 1,460 bytes | 3,596 | 41.88 | 69.33% / 94.45% | 25.07 MiB |
| Medium segments | 2,560 bytes | 2,083 | 41.93 | 38.55% / 45.69% | 25.14 MiB |
| Large segments | 3,960 bytes | 1,366 | 41.92 | 29.98% / 32.49% | 25.19 MiB |
| Control after | 1,460 bytes | 3,599 | 41.91 | 63.10% / 66.17% | 25.23 MiB |

Every leg verified 314,572,800 bytes over one minute and 52,428,800 after
restart. The medium-segment run stayed below 50% in all six load windows.
The host's datagram calibration median varied between 256 and 339 µs.
Both small-segment controls exceeded 63% despite their position in the
sequence. This result identifies packet rate as an important CPU factor in
the fixture. A signed Intel VPN run is still needed for a real deployment.

An opt-in hardened HEV build transfers complete packets through two bounded
queues in the provider process. An owned socketpair carries a readiness
token for each nonempty queue. A concurrent FIFO test checks 100,000 frames,
backpressure, split reads and restart clearing. The native fixtures also
verified exact 8 MiB uploads and downloads, IPv6 TCP, IPv4/IPv6 UDP up to MTU
4000 and FakeDNS using the queue build.

In the local Apple Silicon minute test, the candidate delivered all
314,572,800 bytes at 41.95 Mbit/s. The downlink sent 12,521 readiness tokens for
220,738 packets, and the uplink sent 157,563 tokens for 220,738 packets.
Candidate CPU was 11.22%. The two socket controls measured 20.46% and 7.24%,
so these local runs did not establish a CPU improvement. The Intel workflow
compares both modes in the same binary at MSS 1460 and MTU 4000, with the
candidate running 20 minutes between two socket controls.

A short Apple Silicon loopback tested `writev` on the uplink using the same
packet rate and four 20-second alternating reference/candidate legs. The
candidate's estimated CPU range overlapped the control, and the first pair
was unchanged at 19.78%. The experimental uplink stays outside the branch.

### Intel 20-minute packet queue comparison

The same native Intel executable ran twice with the socket bridge and once
with the shared queues, at the same MSS 1460, MTU 4000, Xray policy and
offered load. Each 10-second load window made progress. There were zero
unverified bytes, and each case verified another 52,428,800 bytes after
stop, idle and restart.

| Connection | Load time | Exact bytes | Mbit/s | Mean / 10 s peak CPU | Early / late CPU | RSS first / peak | First packet initial / restart |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Socket control before | 2 min | 629,145,600 | 41.91 | 71.46% / 75.63% | 70.57% / 71.94% | 24.25 / 25.21 MiB | 3 / 6 ms |
| Shared queues | 20 min | 6,291,456,000 | 41.94 | 54.84% / 83.91% | 62.42% / 47.39% | 24.83 / 26.74 MiB | 2 / 1 ms |
| Socket control after | 2 min | 629,145,600 | 41.94 | 49.89% / 82.13% | 52.19% / 48.29% | 24.47 / 25.39 MiB | 1 / 1 ms |

Tunnel CPU excludes the client and origin fixture threads. The workflow
failed its sustained under-50% gate. The candidate mean lies inside the
spread of the controls. The median time for the same socket calibration
fell from 363 to 216 µs between the controls, so this run does not establish
how much CPU the queues save. The candidate remains opt-in.

The earlier fixed-MSS stack capture put 371 socket reference samples and
346 single-copy candidate samples inside nonblocking `kevent`, with 94
and 225 blocking samples respectively. The call sites were identified
from the Intel binary's return addresses. Stack samples include waits.
The opt-in diagnostic separates empty nonblocking calls, ready events and
sampled thread CPU. It leaves the polling policy unchanged. The local
Apple Silicon checks passed IPv4 bulk integrity, IPv6 TCP and UDP with the
same binary both with and without profiling.

A separate fixed-MSS local profile verified 314,572,800 bytes at
41.95 Mbit/s and another 52,428,800 after restart. With the shared queues,
204,251 of 245,582 nonblocking polls returned no events. The profiler timed
every 64th call per poll class, collecting 3,837 nonblocking and 2,664
blocking timing samples in the first connection. These counts establish
how often the polls occur. The sampled CPU includes measurement overhead
and does not establish how much a change to the polling policy can save.

On Intel, four 60-second legs at the same MSS and MTU each verified
314,572,800 bytes and another 52,428,800 after restart. Kqueue profiles
separate timed worker CPU from elapsed wait time.

| Bridge and profiler | Exact Mbit/s | Mean tunnel CPU | Mean HEV CPU | Peak RSS | Nonblocking polls / empty |
| --- | ---: | ---: | ---: | ---: | ---: |
| Socket without profiling | 41.93 | 59.06% | 26.50% | 24.96 MiB | — |
| Queues without profiling | 41.22 | 56.08% | 24.94% | 25.98 MiB | — |
| Queues with profiling | 41.89 | 47.13% | 21.16% | 25.65 MiB | 300,145 / 195,473 |
| Socket with profiling | 41.92 | 53.60% | 24.29% | 24.91 MiB | 321,768 / 180,967 |

Applying the sampled mean CPU per empty call to the measured empty call
count gives about 12.1 percentage points of one core for each bridge.
This estimate can include timing overhead and represents the cost of all
observed empty calls. Actual savings depend on how many calls a candidate
can skip and on its own overhead. The fixed socket calibration varied
from 207 to 308 µs, so short-leg CPU differences are not evidence of
improvement from profiling or the queue path.

The candidate can skip one next runnable zero-time poll within 50 µs of
observing an empty result. It consumes that opportunity even if the
deadline elapsed, resets it before idle waits and still checks timers on
the skipped turn. The time bound controls eligibility to skip. It does
not bound the wait for the next task to yield. The experiment is off by
default and built only in the special HEV diagnostics archive.

On Apple Silicon, the candidate passed exact IPv4 upload/download, IPv6
TCP/UDP and clean shutdown. The fixed-MSS replay delivered 314,572,800
exact bytes in the 60-second load and 52,428,800 exact bytes after stop,
idle and restart. It skipped 16,909 polls while first connected and
5,181 after restart. The restart initialized a fresh set of counters and
both phases observed zero reactor errors.

On Intel, the separate one-minute traffic check with instrumentation counted
117,154 skipped polls during the first connection and 20,534 after restart.
IPv4/IPv6 packet integrity and the idle/restart checks passed. The same
binary then ran without clock profiling for the CPU comparison. All
three legs used the shared queues, MSS 1460, MTU 4000, and fixed offered load.

| Connection | Load time | Exact bytes | Mbit/s | Mean / 10 s peak CPU | Early / late CPU | RSS first / peak | First packet initial / restart |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Skip disabled, first control | 2 min | 629,145,600 | 41.92 | 59.52% / 64.78% | 59.85% / 61.27% | 24.98 / 25.95 MiB | 1 / 1 ms |
| Skip enabled | 20 min | 6,291,456,000 | 41.94 | 55.01% / 76.52% | 59.79% / 44.52% | 25.67 / 27.16 MiB | 1 / 11 ms |
| Skip disabled, last control | 2 min | 629,145,600 | 41.91 | 44.71% / 48.05% | 44.83% / 44.40% | 25.43 / 26.32 MiB | 12 / 0 ms |

Each steady window made progress and each leg verified another 52,428,800
bytes after stop, idle and restart. The workflow passed the byte and rate
checks and failed its sustained CPU target. The early candidate and first
control means were nearly identical, as were the late candidate and last
control means. The candidate's final socket calibration was 204 µs,
close to 207 µs in the last control and below the first control's 281 µs.
This comparison does not establish a sustained CPU saving. The experiment
remains off by default.

### Dispatch notifications for the Intel egress queue

The opt-in egress path forwards the same queued frames and signals a
`DispatchSourceUserDataAdd` on the existing serial bridge queue. It keeps
the ingress socket readiness path. When an egress handler reaches its
256-frame budget it schedules another drain turn. The stop/restart test
verifies that the bridge clears stale data and can deliver a new burst.

On Apple Silicon, both modes of one executable verified 314,572,800 bytes
at 41.95 Mbit/s for 60 seconds and 52,428,800 more after restart. The
socket mode recorded 12,000 egress notifications, 12,000 token reads and
11,864 handler calls under load. The Dispatch mode recorded 13,042 egress
notifications, zero token reads and 13,020 handler calls. The small
counts test forced two additional drain turns after a single signal.
TCP in both directions, IPv6 TCP/UDP and maximum-MTU IPv4/IPv6 UDP and
FakeDNS passed. The local run validates delivery and notification counts.

The first Intel A/B/A verified all steady and restart bytes. The socket,
Dispatch and socket legs used 62.76%, 64.34% and 64.22% mean steady CPU.
Dispatch handled 107,254 events with zero token reads during steady load.
The socket controls read 108,539 and 109,583 tokens. The final control
restart delivered its 52,428,800 bytes at 37.42 Mbit/s and missed the
existing restart rate gate. The host datagram calibration varied from
about 242 to 277 µs across the three legs. That first run stopped before
the sustained comparison.

The fresh Intel run passed the startup, bridge, TCP and UDP integrity
checks in both notification modes. Each socket control ran two minutes.
The Dispatch case ran 20 minutes at the same MSS 1460, MTU 4000, Xray
configuration and offered rate.

| Connection | Load time | Exact bytes | Mbit/s | Mean / 10 s peak CPU | Early / late CPU | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Socket before | 2 min | 629,145,600 | 41.92 | 64.63% / 73.02% | 62.63% / 65.97% | 26.12 MiB |
| Dispatch | 20 min | 6,291,456,000 | 41.94 | 65.13% / 80.59% | 68.10% / 64.86% | 26.79 MiB |
| Socket after | 2 min | 629,145,600 | 41.92 | 68.39% / 76.29% | 67.84% / 67.92% | 26.18 MiB |

All six short and sustained legs verified another 52,428,800 bytes after
restart. Dispatch handled 2,142,214 events for 4,321,921 downlink packets
with zero egress token reads in the long leg. The two-minute controls
read 207,294 and 225,478 tokens. Dispatch averaged 68.98% CPU in the
short comparison versus 67.97% and 68.00% in the controls. Both
comparisons met the rate gate. CPU remained within the spread of the
long controls, and the 50% sustained target did not pass. The Dispatch
mode remains opt-in.

### Intel 20-minute TCP ACK cadence comparison

The [native Intel Actions job](https://github.com/XIIIFOX/flutter_vless/actions/runs/47383710950)
used one HEV + embedded Xray binary, MSS 1460, MTU 4000 and a fixed
5 MiB/s offered rate. Both starts in each leg confirmed GOGC 10 and a
30 MiB Go memory limit. The only configured difference was the
synthetic receiver's ACK cadence. CPU subtracts the source and sink
fixture threads from the total process CPU.

| Synthetic ACK cadence | Load | Verified Mbit/s / bytes | ACKs/s | Downlink packets/s | Tunnel CPU mean / last minute / 10 s peak | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Every segment, before | 120 s | 41.818 / 629,145,600 | 3,590 | 3,590 | 71.59% / 71.31% / 76.26% | 25.30 MiB |
| Every second segment | 1,200 s | 41.941 / 6,291,456,000 | 1,812 | 3,602 | 39.36% / 44.96% / 56.13% | 26.09 MiB |
| Every segment, after | 120 s | 41.892 / 629,145,600 | 3,597 | 3,597 | 81.63% / 79.69% / 88.92% | 25.80 MiB |

The middle leg cut uplink packets by about 49.5% and changed downlink
packet rate by less than 0.33%. The sustained and late CPU gates passed.
One of 120 ten-second windows reached 56.13%, and CPU averaged 51.82%
during the ten-second restart. The largest steady interval between
verified 64 KiB checkpoints was 0.551 seconds. After a 15-second stopped
idle, each restart verified all 52,428,800 expected bytes. The middle
leg's restart delivered 41.652 Mbit/s. Packet handoff, IPv4, IPv6 and
FakeDNS checks also passed.

Across equal payload windows covering roughly seconds 20–100, CPU was
72.11%, 41.86%, and 80.77%. Median fixed datagram calibration for the
same windows was 434, 413 and 298 microseconds. The two controls differ
by about ten CPU percentage points, and the lighter ACK leg stayed
well below both. The result isolates a packet-processing cost in the
fixture. A real signed provider needs its own measurements of the ACK
ratio, Network Extension callback batches, transport and CPU. The
test changed neither the release client nor system TCP settings.

### HEV SOCKS read attempts after TCP ACKs

A scratch ARM64 HEV profile counted requests from lwIP ACK callbacks
and grouped each SOCKS `readv` by whether that session had received one
or more ACK callbacks since its last splice turn. All three 60-second
legs used the same binary and Go policy, 1,460-byte MSS and 4,000-byte MTU.
Each verified 314,572,800 bytes at 41.95 Mbit/s and another 52,428,800
bytes after restart.

| Synthetic ACK cadence | lwIP ACK wake requests | All SOCKS read attempts | Reads returning EAGAIN after an ACK | HEV CPU | Tunnel CPU |
| --- | ---: | ---: | ---: | ---: | ---: |
| Every segment, before | 220,791 | 217,610 | 195,551 | 8.09% | 19.81% |
| Every second segment | 115,184 | 119,833 | 98,167 | 5.21% | 13.01% |
| Every segment, after | 220,794 | 216,449 | 194,493 | 7.89% | 19.55% |

Post-ACK splice turns delivered under 0.1% of the payload while
accounting for most would-block reads. These counts distinguish an
lwIP wake request from a task actually rescheduled. Ring-space recovery
and draining unacknowledged bytes after half-close still need ACK-driven
wakes. The fixture varies the synthetic receiver only.

With the same ACK on every segment, a separate local candidate skipped
215,610 of 220,797 ACK wakes and kept the wakes needed for a full ring
or final drain. All three 60-second legs delivered 314,572,800 bytes at
41.95 Mbit/s, idled for 15 seconds after stopping, and delivered another
52,428,800 exact bytes after HEV restarted.

| Wake behavior | SOCKS reads returning EAGAIN | Tunnel CPU | HEV CPU | Process instructions per MiB | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Unchanged before | 192,663 | 18.66% | 7.52% | 106.27 million | 38.16 MiB |
| Skip unnecessary ACK wakes | 4,809 | 15.98% | 5.64% | 100.09 million | 38.34 MiB |
| Unchanged after | 161,311 | 13.20% | 5.16% | 104.74 million | 38.48 MiB |

The candidate's CPU falls inside the control range. Process instructions
per verified MiB fell 5.1% against the average of the controls. Both
starts in a dedicated lifecycle check resumed the same stream after a
250 ms origin pause, verified 52,428,800 bytes, and completed both TCP
half-closes after a withheld final ACK. The candidate kept the wake
that released the final eight bytes of the ring. The change remains a
local experiment. With an explicit one-second timeout, all three scratch
variants (pinned, lean and a guard that retains wakes for finite timeouts)
accepted 17 advancing ACKs over 2.61–2.62 seconds with no SOCKS progress,
then delivered the exact 24,576-byte prelude and 1,879-byte tail and closed
both halves. Without ACKs all three timed out in about 1.00 second. The
production configuration uses a finite 300-second timeout. Preserving all
finite-timeout wakes cannot save CPU in that configuration. The observed
behavior leaves full-ring socket readiness and reopening a zero window as
distinct unverified cases.

### Intel delivery of the same TCP ACK frames

The [grouped delivery run](https://github.com/XIIIFOX/flutter_vless/actions/runs/47393203112)
delivered one ACK per data segment in every leg. It kept MSS at 1,460 bytes
and the tunnel MTU at 4,000. Only the test flow's delivery to the Swift
bridge changed. Each 60-second run received the exact 314,572,800 bytes,
followed by another 52,428,800 after restarting. Both original IP families
and both FakeDNS UDP checks also passed.

| Test input to bridge | Goodput, Mbit/s | ACK/s | Calls carrying ACKs | CPU mean / ten-second peak | Peak RSS | Longest verified payload gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Individual frames, first control | 41.91 | 3,599 | 216,085 | 72.22% / 77.93% | 25.54 MiB | 0.156 s |
| Up to four frames per call | 41.90 | 3,603 | 55,975 | 31.95% / 38.62% | 25.73 MiB | 1.361 s |
| Individual frames, repeat | 41.74 | 3,584 | 216,085 | 67.45% / 69.85% | 25.00 MiB | 0.146 s |

Grouping cut call volume by 74% while actual packet rates stayed within
0.52% of the controls. Restart CPU was 70.07%, 23.07% and 67.14%,
respectively. The candidate's nominal 250 µs hold reached 154 ms before
submission and 291 ms including the delivery call. Unchanged byte integrity
and mean throughput coexist with a substantially longer progress gap. The
1.361-second gap occurred in the first measurement window, which includes
startup. The 154 and 291 ms ACK delivery maxima occurred in the second
window. The counters do not identify a common cause for those maxima. The
result identifies callback frequency as a major CPU cost on this fixture.
It does not establish a safe delay for packets in the installed extension. Including all threads, process CPU averaged 101.27%, 45.41% and
95.68% in A/B/A order. HEV alone averaged 32.04%, 13.91% and 30.79%.
The synthetic input uses a condition variable to wait for each callback;
this cost differs from the operating system's delivery path.
The production packet path receives the array passed to each
NetworkExtension completion. Apple documents one completion per read
request and leaves the array size unspecified.
[NEPacketTunnelFlow readPackets](https://developer.apple.com/documentation/networkextension/nepackettunnelflow/readpackets%28completionhandler%3A%29)

### Intel native TCP through a dedicated utun

The first ordinary Darwin TCP receiver verified 39 blocks of 65,536 bytes
through an owned host route, the production Swift bridge, HEV and embedded
Xray. The next block failed the original combined read and equality guard.
The runner completed its route restoration guard before returning that error.
The failure preceded the first five-second checkpoint and reconnection.
This run produced no valid sustained CPU, RSS or packet-loss measurement.
[Original native TCP smoke](https://github.com/XIIIFOX/flutter_vless/actions/runs/47397814925)

A second native TCP run verified both transfers. It restored the default
and test routes, and both HEV workers reported the requested clean exit.

| Native TCP phase | Verified bytes | Delivered Mbit/s | Whole process / excluding sender and receiver CPU | Sampled peak RSS | Longest 64 KiB progress gap |
| --- | ---: | ---: | ---: | ---: | ---: |
| First connection, 30.005 s | 157,286,400 | 41.936 | 20.41% / 16.89% | 25.70 MiB | 108 ms |
| Reconnect, 5.074 s | 26,214,400 | 41.330 | 21.19% / 17.69% | 26.02 MiB | 108 ms |

The reconnect missed the 41.52 Mbit/s lower limit. Its CPU and RSS come
from the complete five-second transfer window before shutdown. The kernel
reported 3,960-byte client MSS and zero client TX retransmissions in both
connections. One unrelated downlink frame per phase was filtered. No write
retry occurred. The earlier smoke did not record its first failure in
enough detail to assign it to that filter. This is a local Darwin TCP path
on the Intel runner with a controlled Xray destination. It omits the
signed Network Extension and a remote encrypted peer.
[Native TCP repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/47401110737)

A further short run timed connection setup and the bulk transfer separately.
The first 150 MiB averaged 41.916 Mbit/s and used 21.59% whole-process CPU
(17.88% after subtracting the client and origin). Reconnect again verified
25 MiB. Its 5.05667 s transfer delivered 41.473 Mbit/s and missed the
lower bound of 41.524. The first complete 64 KiB block arrived 114.48 ms
after phase start. The next 399 blocks averaged 41.948 Mbit/s. Both TCP
sockets reported zero TX retransmissions and zero out-of-order RX bytes.
The initial transfer, reconnect, worker stop and route restoration each
have independent receipts.
[Native TCP with separate setup timing](https://github.com/XIIIFOX/flutter_vless/actions/runs/47403481470)

### Sustained Darwin TCP on both Mac architectures

Each long session verified 14,155,776,000 bytes and EOF over 45 minutes.
Each reconnect verified another 52,428,800 bytes. The client socket
reported zero TX retransmissions and zero out-of-order RX bytes.
The residual column subtracts the measured sender and receiver CPU
from the whole process. The Swift adapter, HEV and Xray remain in that
estimate. Peaks represent individual five-second windows. These
hosted runs use Freedom to a loopback destination and distinct VMs.

| Runner, Go budget | Rate, Mbit/s | Whole CPU mean / peak | Residual CPU mean / peak | HEV mean CPU | Peak RSS | Maximum 64 KiB gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Intel, 30 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/47405395675) | 41.94 | 24.26 / 76.10% | 19.90 / 50.79% | 5.72% | 28.14 MiB | 1,360 ms |
| [Intel, 192 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/47511709031) | 41.942 | 21.92 / 66.97% | 17.83 / 50.47% | 5.14% | 30.00 MiB | 204 ms |
| [Apple Silicon, 192 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/47511709074) | 41.943 | 10.87 / 14.29% | 8.84 / 11.92% | 2.14% | 38.19 MiB | 520 ms |

Both desktop runs passed the sub-second progress requirement and the
IPv4, IPv6 and FakeDNS UDP checks. The earlier 30 MiB run missed the
progress requirement once and lacked timestamps to locate the pause.
Final-minute residual CPU averaged 15.51% on Intel and 8.92% on Apple
Silicon. Go reported 78 and 71 collections respectively, with less than
one second of GC CPU in each run. The live heap stayed below 2.5 MiB.
Different runners and low GC activity limit attribution of the change
in CPU to the Go budget.

On Intel, one of 540 windows reached 50% residual CPU. The median was
15.86% and the 95th percentile was 27.39%. Whole-process CPU reached
50% in five windows, all before minute 14. Each delivered 25 MiB.
System CPU accounted for 75–79% of whole-process CPU in these windows.
The ACK and data packet rates stayed near their session medians. Go
reported only 7.4–19.6 ms of GC CPU in the surrounding one-minute
intervals. The measurements narrow the cause to investigate to system
work and scheduling. Attributing that time requires CPU stack samples.
[Connection timings, minute samples and progress gaps](evidence/macos-native-tcp-2026-12-05.json)

### Encrypted VLESS on the hosted Darwin packet path

An owned REALITY/Vision peer authenticates two separate transfers through
Darwin TCP, a dedicated utun, the Swift bridge, HEV and embedded Xray.
The application sends a nonce and verifies each 64 KiB block and EOF.
The normal profile verifies 150 MiB and 25 MiB in 30- and five-second
transfers. The pressure profile loads 770,000 synthetic domain entries and
verifies 13,500 MiB and 50 MiB in 45-minute and ten-second transfers.
The bulk rate excludes initialization. The first-block timer includes
loading the routing configuration. The remote side runs on loopback,
the inner payload is plaintext and the hosted fixture uses its own
packet adapter in place of an installed Network Extension.

#### First replay with deferred memory refresh

Both machines completed every byte in the
[first Vision replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/47515186068).
They verified both peer sessions and restored their routes. The bound
client reported zero retransmissions and zero out-of-order bytes.

| Mac, profile, connection | First verified block, ms | Mbit/s | Whole CPU mean | Residual CPU mean / P95 / peak | RSS peak / end, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Intel, normal, first | 68 | 41.955 | 31.91% | 26.18 / 30.44 / 30.44% | 24.75 / 24.75 |
| Intel, normal, repeat | 128 | 41.857 | 35.02% | 28.63 / 28.63 / 28.63% | 25.01 / 25.01 |
| Intel, pressure, first | 11077 | 41.942 | 21.64% | 17.83 / 24.34 / 84.85% | 514.55 / 514.55 |
| Intel, pressure, repeat | 4769 | 41.244 | 26.52% | 22.00 / 22.65 / 22.65% | 572.47 / 572.47 |
| Apple Silicon, normal, first | 28 | 41.924 | 8.89% | 7.25 / 7.92 / 7.92% | 36.59 / 36.59 |
| Apple Silicon, normal, repeat | 16 | 42.007 | 8.75% | 7.29 / 7.29 / 7.29% | 37.33 / 37.33 |
| Apple Silicon, pressure, first | 4776 | 41.942 | 11.87% | 8.90 / 10.52 / 56.45% | 553.95 / 411.34 |
| Apple Silicon, pressure, repeat | 4060 | 41.751 | 13.70% | 10.61 / 11.28 / 11.28% | 624.30 / 624.30 |

Apple Silicon passed. Intel missed the one-second progress check once
at 1.009 s. The origin produced that block 998.7 ms behind schedule.
First receive followed generation by 2.61 ms. Its pressure reconnect
missed the 1% rate tolerance, with 40.72 Mbit/s in the second five
seconds. Both machines peaked in the first five seconds after Core
startup. In this fixture the first memory adjustment waited two seconds.
The production provider refreshes immediately after successful startup.

#### Immediate refresh after loading the routing configuration

The [production-timing replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/47521374232)
calls the memory policy immediately after Xray starts, then every two
seconds. Both machines used the rebuilt SDK, patched HEV and MTU 4000.
Both received all 14,155,776,000 pressure bytes and the complete
52,428,800-byte reconnect. The bulk CPU windows start after the nonce
and exclude parsing the configuration. Residual CPU subtracts source
and receiver thread time from process CPU.

| Mac, profile, connection | First verified block, ms | Mbit/s | Whole CPU mean | Residual CPU mean / P95 / peak | RSS peak / end, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon, normal, first | 20 | 41.797 | 6.37% | 5.21 / 6.48 / 6.48% | 36.75 / 36.75 |
| Apple Silicon, normal, repeat | 117 | 41.961 | 6.49% | 5.25 / 5.25 / 5.25% | 37.17 / 37.17 |
| Apple Silicon, pressure, first | 6207 | 41.943 | 14.61% | 11.16 / 14.58 / 17.97% | 559.89 / 354.88 |
| Apple Silicon, pressure, repeat | 2589 | 41.970 | 11.40% | 9.12 / 13.63 / 13.63% | 612.73 / 612.73 |
| Intel, normal, first | 120 | 41.957 | 19.36% | 16.12 / 18.27 / 18.27% | 24.65 / 24.65 |
| Intel, normal, repeat | 113 | 41.667 | 20.57% | 17.05 / 17.05 / 17.05% | 25.05 / 25.05 |
| Intel, pressure, first | 6707 | 41.943 | 21.14% | 17.40 / 21.58 / 33.47% | 483.19 / 483.19 |
| Intel, pressure, repeat | 8051 | 41.390 | 27.40% | 18.86 / 23.05 / 23.05% | 604.62 / 604.62 |

Loading the large configuration at 192 MiB took 6.04 s on Apple Silicon
and 6.68 s on Intel. Go counted 73 and 80 collections before the first
refresh, which raised the limit to 320 MiB on each host. It settled at
288 MiB. The first transfer then needed 22 collections on each machine.
Whole-process five-second peaks during pressure fell to 22.09% and
46.45% respectively. No transfer window exceeded 50%. The two replays
ran on different virtual machines, so the timing comparison alone
cannot explain the entire difference.

Apple Silicon passed. The Intel job failed two checks. At 37 min 10 s
the receiver went 1.075 s between verified blocks. The origin was
107.65 ms late. A further 915.31 ms elapsed between the successful
send and the first read seen by the client. That interval includes
peer, tunnel, kernel and scheduling time. The ten-second reconnect
also fell 1.32% short of the target rate. There were no observed
client retransmits, out-of-order bytes or bridge backpressure waits.
Each transfer reached EOF and the owned routes were restored.

#### Intel gap diagnosis

The [instrumented Intel repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/47526665701)
timestamped successful writes to Darwin's utun separately from the
client's reads and comparisons. All four streams matched byte for byte
and both reconnect speeds passed. The pressure job failed continuity.

| Mac, profile, connection | First verified block, ms | Mbit/s | Whole CPU mean | Residual CPU mean / P95 / peak | RSS peak / end, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Intel, normal, first | 121 | 41.861 | 18.63% | 15.51 / 16.12 / 16.12% | 24.79 / 24.79 |
| Intel, normal, repeat | 25 | 41.939 | 28.17% | 23.47 / 23.47 / 23.47% | 25.12 / 25.12 |
| Intel, pressure, first | 8044 | 41.943 | 21.43% | 17.59 / 23.74 / 54.66% | 506.10 / 506.10 |
| Intel, pressure, repeat | 15743 | 41.794 | 18.96% | 15.73 / 16.16 / 16.16% | 587.38 / 587.38 |

At 422.41 s, block 33,444 showed a 4.177 s interval between successful
comparisons. The client had already received the entire block 4.122 s
before completing its comparison. A nonblocking utun write on another
thread took 4.133 s to return over the same interval, with zero retries.
The surrounding 25 MiB windows took 8.205 s and 1.786 s respectively.
Residual CPU briefly reached 54.66% during catch-up at 117.41 Mbit/s.
These timestamps point to an interruption of multiple threads. They
do not isolate its cause or show the earlier failure to resume reads.

An [independent repetition](https://github.com/XIIIFOX/flutter_vless/actions/runs/47532012514)
had one pressure gap of 2.389 s at elapsed second 80. The origin
generated this block 2.322 s late, accounting for 97.2% of the gap.
The last read finished about 60 ms after generation. The two
surrounding utun writes took under 0.121 ms each. This time the
delay started before the origin supplied the bytes. The continuity
check stayed red. All transfers matched and both rates after restart
met their target. Residual CPU peaked at 35.04% during pressure.

| Mac, profile, connection | First verified block, ms | Mbit/s | Whole CPU mean | Residual CPU mean / P95 / peak | RSS peak / end, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Intel, normal, first | 101 | 41.846 | 30.00% | 24.39 / 29.52 / 29.52% | 24.81 / 24.81 |
| Intel, normal, repeat | 153 | 41.771 | 28.11% | 23.34 / 23.34 / 23.34% | 25.24 / 25.24 |
| Intel, pressure, first | 8990 | 41.941 | 22.58% | 18.60 / 24.16 / 35.04% | 510.48 / 510.48 |
| Intel, pressure, repeat | 6211 | 41.958 | 26.08% | 21.46 / 21.84 / 21.84% | 576.04 / 576.04 |

#### Libraries downloaded by Example

Both hosted architectures passed with the [published libraries](https://github.com/XIIIFOX/flutter_vless/actions/runs/47523078448).
This test uses Xray 26.11.9-r1, Tun2SocksKit 5.15.0 and MTU 1500.
The macOS wrapper takes the compatibility path for these libraries.
They expose neither the adaptive Go policy nor its runtime counters.
Each normal transfer verified 3,145,728,000 bytes in ten minutes.
Each pressure transfer verified 471,859,200 bytes in 90 seconds.
All four reconnects verified another 52,428,800 bytes each.

| Mac, profile, connection | First verified block, ms | Mbit/s | Whole CPU mean | Residual CPU mean / P95 / peak | RSS peak / end, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon, normal, first | 69 | 41.941 | 21.64% | 17.00 / 24.57 / 25.76% | 37.47 / 34.58 |
| Apple Silicon, normal, repeat | 169 | 41.905 | 28.46% | 25.23 / 26.70 / 26.70% | 37.05 / 37.05 |
| Apple Silicon, pressure, first | 3419 | 41.927 | 27.39% | 24.15 / 28.46 / 28.46% | 750.61 / 750.61 |
| Apple Silicon, pressure, repeat | 2411 | 41.958 | 20.65% | 18.29 / 21.00 / 21.00% | 786.22 / 786.22 |
| Intel, normal, first | 17 | 41.943 | 36.68% | 31.82 / 33.55 / 37.38% | 26.82 / 26.82 |
| Intel, normal, repeat | 114 | 41.793 | 35.81% | 31.45 / 31.63 / 31.63% | 27.04 / 27.04 |
| Intel, pressure, first | 12198 | 41.926 | 36.27% | 31.76 / 32.79 / 32.79% | 710.54 / 710.54 |
| Intel, pressure, repeat | 2645 | 41.630 | 40.38% | 35.54 / 35.88 / 35.88% | 746.41 / 746.41 |

Residual CPU subtracts the in-process source and receiver thread CPU.
The estimate includes the utun adapter, Swift bridge, HEV and Xray.
All residual windows stayed below 50%. The Intel process including
both test threads peaked at 54.32% in one 5.06 s window from second
545. Its longest gap between verified blocks was 314 ms. The largest
gap on Apple Silicon was 410 ms. Each client reported zero retransmits
and out-of-order bytes. Both architectures restored the test route.
The large synthetic configuration drove up RSS, especially after
reconnect. The available counters cannot assign that growth to a
specific Go component.

#### One hour with ordinary libraries

The [one-hour replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/47526057270)
verified 18,874,368,000 bytes and EOF on each Mac at 41.942 Mbit/s.
The 90-second pressure trials and all reconnects also verified every
byte. Apple Silicon passed. Intel failed the CPU, progress and
ten-second reconnect rate checks. The first Intel hour had one
1.089 s gap and 313 of 720 residual CPU windows above 50%.

| Mac, profile, connection | First verified block, ms | Mbit/s | Whole CPU mean | Residual CPU mean / P95 / peak | RSS peak / end, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Intel, normal, first | 102 | 41.942 | 69.15% | 60.11 / 118.47 / 172.23% | 29.55 / 29.54 |
| Intel, normal, repeat | 221 | 40.108 | 142.43% | 113.58 / 116.04 / 116.04% | 29.77 / 29.77 |
| Intel, pressure, first | 26868 | 41.535 | 133.12% | 113.24 / 143.55 / 143.55% | 680.64 / 680.61 |
| Intel, pressure, repeat | 11188 | 41.713 | 124.41% | 107.78 / 112.57 / 112.57% | 856.55 / 856.55 |
| Apple Silicon, normal, first | 73 | 41.942 | 25.15% | 19.57 / 25.22 / 28.78% | 38.61 / 38.61 |
| Apple Silicon, normal, repeat | 230 | 41.762 | 26.08% | 22.57 / 25.47 / 25.47% | 40.91 / 40.91 |
| Apple Silicon, pressure, first | 7065 | 41.900 | 24.07% | 20.67 / 26.96 / 26.96% | 724.80 / 724.78 |
| Apple Silicon, pressure, repeat | 3871 | 41.655 | 24.13% | 20.79 / 21.02 / 21.02% | 780.62 / 780.62 |

Intel CPU rose sharply from minute 49. Each row below uses elapsed
time and packet-counter differences over the stated interval. System
and user account for the whole process. HEV is part of residual CPU.

| Minutes | Source CPU | Receiver CPU | HEV CPU | Residual CPU | System / user CPU | Down / up packets per second | End RSS, MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0–42 | 1.41% | 5.20% | 14.13% | 49.12% | 43.60 / 12.13% | 3,604 / 1,845 | 28.4 |
| 42–48 | 1.55% | 5.65% | 15.21% | 53.24% | 47.17 / 13.27% | 3,604 / 1,845 | 28.8 |
| 48–60 | 5.53% | 12.96% | 27.23% | 102.00% | 96.59 / 23.90% | 3,601 / 1,843 | 29.5 |

The 172.23% residual peak covers 25 MiB in 2.899 s at 72.33 Mbit/s.
The last full minute averaged 118.80%. Costs rose in the independent
source and receiver threads as well as HEV. The packet rate and
resident memory changed little. Pressure after reconnect reached
856.55 MiB RSS with 770,000 domains. Go metrics are unavailable in
this build, so the data cannot attribute the late rise to GC.

#### Independent measurement of Intel runner performance

The [second Intel hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/47532475994)
passed with the same public libraries. It verified 18,874,368,000
bytes and EOF during the long trial, 471,859,200 bytes in the large
domain profile and 52,428,800 bytes per reconnect. The largest
normal-profile gap was 513 ms. Client retransmits and out-of-order
bytes were zero. The CPU checks apply to residual means for the full
first transfer and its final minute. Peaks can exceed 50%.

| Mac, profile, connection | First verified block, ms | Mbit/s | Whole CPU mean | Residual CPU mean / P95 / peak | RSS peak / end, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Intel, normal, first | 140 | 41.943 | 52.62% | 46.45 / 53.84 / 82.63% | 29.57 / 29.57 |
| Intel, normal, repeat | 97 | 41.895 | 53.36% | 46.92 / 47.96 / 47.96% | 29.73 / 29.73 |
| Intel, pressure, first | 7266 | 41.941 | 54.94% | 48.41 / 57.76 / 57.76% | 723.66 / 723.66 |
| Intel, pressure, repeat | 4658 | 41.854 | 56.19% | 49.51 / 50.83 / 50.83% | 759.14 / 759.14 |

Successive 15-minute residual CPU means were 46.60, 46.18, 45.51
and 47.52%. The final minute averaged 48.79%. In 102 of 720 windows
totalling 509.51 s the mean exceeded 50%. The largest peak came
at about 33 min 25 s.

An independent process sent and checked 4,096 private Unix datagrams
and hashed 8 MiB every 30 seconds. Its reference work never entered
the VPN. Early and late median thread CPU was 17.14 and 18.03 ms
for datagrams and 22.42 and 20.51 ms for hashing. The large late
increase on the first machine did not recur. The first machine had
no independent reference, so its cause remains open.

The [rebuilt Intel hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/47532815649)
passed with MTU 4000 and the desktop SDK. The normal profile verified
18,874,368,000 bytes and EOF. The reconnect verified 52,428,800 bytes.
The longest gaps were 841 ms and 145 ms. The client counted zero
retransmits and out-of-order bytes. The separate IPv4, IPv6, FakeDNS
UDP and read-handoff checks passed.

| Mac, profile, connection | First verified block, ms | Mbit/s | Whole CPU mean | Residual CPU mean / P95 / peak | RSS peak / end, MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Intel, normal, first | 28 | 41.943 | 25.81% | 21.32 / 25.20 / 38.99% | 29.87 / 29.87 |
| Intel, normal, repeat | 193 | 41.884 | 25.78% | 21.53 / 21.64 / 21.64% | 30.31 / 30.31 |

All 720 residual CPU windows stayed below 50%. The whole process,
including the sender and receiver, exceeded 50% once and peaked
at 51.53%. Residual CPU in minutes 42, 43, 44, 49 and 60 was 21.40%,
21.62%, 21.05%, 21.44% and 21.82%. The 192 MiB budget held throughout.
Go reported 84 collections and 0.407 s of estimated GC CPU over the
hour. Downlink and ACK rates were 1,367 and 731 packets/s, compared
with about 3,604 and 1,846 using the public libraries.

The measured mean fell 54% between the two passing Intel jobs.
Different hosts and libraries contributed to the comparison. Early
and late median thread CPU on the rebuilt host was 14.71 and 13.67 ms
for the datagram reference and 19.16 and 17.72 ms for hashing. The
independent host work was cheaper there. The same-host segment-size
experiment above separately identifies the effect of packet rate.
[Mac measurements, calibration and failed checks](evidence/macos-native-tcp-2026-12-05.json)

### Concurrent HEV traffic statistics

The macOS provider reads traffic totals from a thread outside HEV. In the
pinned HEV sources, the worker updated and reset four ordinary C counters.
An arm64 ThreadSanitizer test using the original counter operations
reproduced a concurrent read/write race. The candidate uses relaxed loads
and stores for each counter, with one writer on HEV's task scheduler.
Individual counters can be read across threads. The values in a four-field
sample can still come from slightly different instants.

The test passed with the candidate. It checked independent TX and RX
packet and byte totals, optional output pointers, and reset after stop.
Both x86_64 and arm64 object files retained the C entry point and used
no locked read-modify-write instruction in the update path. These checks
establish race-free telemetry for the rebuilt candidate archive. The
older signed macOS 137 still has the earlier HEV archive. The race has
not been linked to the observed 430.59% CPU peak or the stopped transfer.

### Local TCP versus Unix socket cost

A two-process Apple Silicon test bracketed two Unix-socket legs with
TCP loopback controls. It kept the payload, write cadence and socket
buffer sizes fixed. All eight legs passed byte and sequence verification
and exchanged EOF after half-close. Actual rates were 41.95–41.98 Mbit/s.

| Write size and duration | Verified bytes per leg | TCP total CPU ms/MiB | Unix total CPU ms/MiB | Conservative CPU savings |
| --- | ---: | ---: | ---: | ---: |
| 16 KiB, 18 s | 94,371,840 | 3.52–3.64 | 2.76–2.79 | 0.36 percentage points |
| 64 KiB, 15 s | 78,643,200 | 1.65–2.02 | 1.50–1.59 | 0.03 percentage points |

Receiver p99 relative to scheduled arrival was 0.471 ms with TCP and
0.440–0.443 ms with Unix at 16 KiB. At 64 KiB it was 1.200–1.221 ms and
1.138–1.142 ms. The entire TCP connection in this isolated ARM64 test
used under 2% of one core. This provides a small cost bound for the
modeled connection and leaves the Intel full tunnel unmeasured.
No HEV or Xray transport changes were applied from this experiment.

## Apple Silicon 45-minute Vision pressure replay

On the ARM runner, the diagnostic client at 192 MiB and GOGC 100 completed
43,200 REALITY Vision connections with TLS inside the tunnel. It delivered
14,155,776,000 exact bytes at 41.94 Mbit/s, with positive delivery in all 540
five-second windows. Whole Xray CPU averaged 6.79% of one core and peaked at
13.96% for a five-second window. There were 191 GC events. The median live
Go heap after collection was 133 MiB. Peak RSS was 324.58 MiB and late RSS
settled near 194 MiB.

| Minute | Mean CPU | RSS at minute end |
| --- | ---: | ---: |
| 1 | 4.96% | 324.00 MiB |
| 15 | 6.24% | 193.59 MiB |
| 30 | 5.89% | 193.88 MiB |
| 42 | 7.82% | 194.03 MiB |
| 45 | 7.37% | 194.05 MiB |

The fixture intentionally kept 480,000 synthetic routing entries reachable.
It ran the Xray client outside Network Extension. The next comparison point
for the signed provider is the original live spike on build 131 around minute 42.

### Vision Go memory budget sweep on Apple Silicon

The same client and peer binaries ran five 40-second trials on one
runner with GOGC 100. Every trial verified 209,715,200 bytes across all
640 connections and eight load windows at 41.79–41.87 Mbit/s. The raw
peer access counts matched all receipts.

| Go budget | CPU mean / five-second peak | GC events | Median live heap | RSS peak / end |
| --- | ---: | ---: | ---: | ---: |
| 192 MiB, first control | 6.34% / 8.93% | 5 | 133 MiB | 312.44 / 312.44 MiB |
| 160 MiB | 9.37% / 11.44% | 29 | 132 MiB | 311.55 / 230.95 MiB |
| 176 MiB | 6.77% / 9.06% | 5 | 133 MiB | 310.91 / 301.69 MiB |
| 144 MiB | 97.62% / 108.15% | 666 | 132 MiB | 312.02 / 171.98 MiB |
| 192 MiB, final control | 6.61% / 11.40% | 4 | 133 MiB | 315.47 / 315.47 MiB |

With the same 132–133 MiB reachable heap, the collection rate and CPU
rose sharply at 144 MiB. The 160 MiB short run used modestly more CPU
than either 192 MiB control and ended with lower RSS. The original
45-minute 192 MiB run had already settled near 194 MiB. A separate
sustained replay measures the RSS of the 160 MiB candidate.

### Vision at 160 MiB for 45 minutes on Apple Silicon

The 160 and 192 MiB runs used bit-identical Xray client and server
executables on the same macOS build. Both verified 14,155,776,000
bytes at 41.94 Mbit/s across 43,200 connections and 540 five-second load
windows. The median live heap during collection was 132–133 MiB.

| Go budget | CPU mean / five-second peak | Minute 42 CPU | GC events | RSS peak / final |
| --- | ---: | ---: | ---: | ---: |
| 192 MiB | 6.79% / 13.96% | 7.82% | 191 | 324.58 / 194.05 MiB |
| 160 MiB | 11.62% / 15.72% | 11.19% | 2,261 | 315.25 / 158.08 MiB |

The 160 MiB budget reached about 36 MiB lower final RSS with 4.82
percentage points more mean CPU and 11.84 times as many collections.
The Vision runs used the same synthetic load and separate hosted runners.
The 192 MiB policy remains the candidate for the signed provider check.

### WebSocket, XHTTP and round-robin at 192 MiB on Apple Silicon

The same cursor client used the 192 MiB budget for each 45-minute
workload. Each leg verified 14,155,776,000 bytes at 41.94 Mbit/s over
43,200 connections, with progress in all 540 five-second windows.

| Transport / routing | CPU mean by 15-minute window | Overall mean / peak CPU | RSS peak / final | Median live heap | GC events |
| --- | ---: | ---: | ---: | ---: | ---: |
| WebSocket/TLS | 8.46% / 9.57% / 10.60% | 9.54% / 16.01% | 318.19 / 183.03 MiB | 132 MiB | 309 |
| XHTTP H2/TLS | 6.20% / 6.60% / 6.42% | 6.41% / 14.07% | 318.53 / 185.70 MiB | 136 MiB | 143 |
| WebSocket/TLS round-robin | 9.11% / 10.42% / 10.05% | 9.86% / 14.88% | 304.05 / 191.11 MiB | 132 MiB | 308 |

Both round-robin peers independently logged 21,600 sessions and verified
7,077,888,000 bytes. At minute 42 the mean CPU was 12.74% for WebSocket,
6.14% for XHTTP and 10.28% for round-robin, with continuous delivery.
WebSocket's last 15-minute mean increased by 2.13 percentage points
from the first. Its 15-minute endpoint RSS held near 183 MiB.
These trials ran Xray outside Network Extension.

### Desktop SDK response to a growing live heap

An ordinary macOS build previously used the mobile 30 MiB limit and GOGC 10
in both the app and the provider. Example 131 used an explicit 96 MiB
desktop policy. Testing a larger routing table exposed the same failure
mode at a fixed 192 MiB. A 209 MiB live heap forced repeated collection
even though every download still completed.

The [desktop policy](../../third_party/xray-mobile/desktop_vpn_memory.go)
starts at 192 MiB and GOGC 100. It counts the last marked live heap and
runtime overhead. It leaves 25% headroom, rounds up in 32 MiB steps and
caps the Go soft limit at 384 MiB. The existing watchdog and proxy polling
refresh it. Each 30 seconds of lower demand permits a 32 MiB decrease.
Free pages and unmarked allocations cannot trigger increases. There is
no additional polling timer or forced collection. RSS includes runtime
and native allocations outside the Go heap and can exceed the soft limit.
Very large live heaps can still exhaust the available headroom.

The app and provider both call the optional desktop policy through the
normal SwiftPM and CocoaPods paths. The pinned public 26.11.9-r1 SDK has
neither desktop entry point. Its weak fallbacks retain Go's process defaults,
which can use more memory. The adaptive policy requires a rebuilt SDK.
The iOS budget remains 30 MiB. The explicit `--baseline-96` SDK build
recreates the policy used for earlier Intel comparisons.

The same embedded SDK and identical Vision configuration ran three times
on Apple Silicon with 770,000 synthetic routing entries. Each 30-second
trial delivered exactly 157,286,400 bytes over 480 TLS connections.

| SDK policy | Rate | Mean process CPU | GC events during traffic | Peak sampled RSS |
| --- | ---: | ---: | ---: | ---: |
| 192 MiB fixed, before | 41.929 Mbit/s | 111.30% | 837 | 547.05 MiB |
| Adaptive, up to 352 MiB | 41.934 Mbit/s | 5.43% | 1 | 538.75 MiB |
| 192 MiB fixed, after | 41.929 Mbit/s | 111.56% | 831 | 547.39 MiB |

With 480,000 entries and 150 seconds of traffic, the adaptive budget rose
to 224 MiB and returned to 192 MiB at 44.15 s. CPU averaged 5.43%.
The source, receiver and traffic generator run in separate processes.
This comparison measures the embedded Xray client. A separate check
is needed for the signed provider and packet path under real video traffic.

An additional arm64 replay loaded the CocoaPods framework directly from the
signed Release 150 bundle, with the same weak compatibility definitions as
the provider. The framework's strong desktop entry points took effect.
The 770,000-entry Vision profile verified 838,860,800 bytes at 41.942 Mbit/s
over 160 seconds. Process CPU averaged 5.61%, peaked at 7.60% and averaged
5.53% in the last minute. RSS rose from 538.69 to 543.27 MiB. The soft
limit started at 192 MiB, rose to 352 MiB after 2.01 seconds and fell to
320 and 288 MiB after 54.15 and 84.26 seconds respectively. Eight GC
cycles ran during traffic. The measurement includes framework code in the
fixture process.

#### Reproduction across macOS transports

The [hosted SDK comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/47512835146)
repeated each short test with 770,000 routing entries in three processes.
The table shows fixed 192 MiB, adaptive, then fixed 192 MiB again. Each
reported trial verified 104,857,600 bytes from 320 connections. Each
measured rate was within 1% of 41.943 Mbit/s. RSS includes the synthetic
routing table and allocations from configuration loading.

| Architecture, profile | CPU mean % fixed / adaptive / fixed | GC events fixed / adaptive / fixed | Peak RSS MiB fixed / adaptive / fixed |
| --- | ---: | ---: | ---: |
| Intel, Vision | 174.89 / 14.01 / 164.79 | 153 / 0 / 150 | 498 / 535 / 520 |
| Intel, WebSocket TLS | 163.10 / 14.46 / 169.65 | 130 / 2 / 134 | 492 / 523 / 485 |
| Intel, XHTTP H2 TLS | 143.45 / 14.85 / 136.32 | 111 / 1 / 97 | 529 / 522 / 498 |
| Apple Silicon, Vision | 128.88 / 5.33 / 140.44 | 262 / 0 / 274 | 534 / 533 / 537 |
| Apple Silicon, WebSocket TLS | 102.44 / 8.95 / 95.17 | 165 / 1 / 153 | 544 / 538 / 542 |
| Apple Silicon, XHTTP H2 TLS | 82.65 / 4.82 / 78.82 | 148 / 0 / 141 | 553 / 510 / 533 |
| Apple Silicon, two-node round robin | 99.90 / 8.64 / 93.68 | 169 / 1 / 161 | 519 / 570 / 499 |

Apple Silicon also passed the 45-minute Vision replay. All 540 intervals
carried verified data and all 43,200 downloads reached their endpoint.
The exact total was 14,155,776,000 bytes at 41.941 Mbit/s. CPU averaged
7.93% and peaked at 18.83%. Minute 42 averaged 6.63% and the final minute
averaged 7.57%. RSS peaked at 536.94 MiB and ended at 465.20 MiB. There
were 145 GC events during traffic. The limit settled at 288 MiB.

The Intel leg stopped after XHTTP. Its final fixed control measured
97 collections, three below the minimum required for a pressure control.
On a [second VM](https://github.com/XIIIFOX/flutter_vless/actions/runs/47514721978)
none of the five embedded clients signalled readiness within the startup
check. The observer then gained separate exit, elapsed time, GC, CPU
and RSS receipts at startup. A failed check now preserves the other
profiles and leaves the overall job failed.

The [Intel repeat with startup receipts](https://github.com/XIIIFOX/flutter_vless/actions/runs/47516492896)
finished all 13 trials. The cold starts took 5.68–8.54 s with 99–117
collections each. The fixed-before WebSocket trial missed the speed target
at 40.775 Mbit/s. That failure kept the overall job red. All other short
trials met the configured speed check. Each short trial verified all
104,857,600 bytes. Every adaptive trial met the CPU and rate gates.

| Intel profile | CPU mean % fixed / adaptive / fixed | GC events fixed / adaptive / fixed | Mbit/s fixed / adaptive / fixed | Peak RSS MiB fixed / adaptive / fixed |
| --- | ---: | ---: | ---: | ---: |
| Vision | 165.40 / 7.56 / 155.05 | 297 / 1 / 275 | 41.805 / 41.698 / 41.942 | 504 / 503 / 491 |
| WebSocket TLS | 128.57 / 7.40 / 134.38 | 216 / 2 / 220 | 40.775 / 41.649 / 41.643 | 533 / 498 / 510 |
| XHTTP H2 TLS | 114.43 / 6.20 / 120.30 | 185 / 1 / 173 | 41.788 / 41.943 / 41.666 | 470 / 535 / 520 |
| Two-node round robin | 152.16 / 10.70 / 143.01 | 201 / 2 / 215 | 41.741 / 41.746 / 41.844 | 497 / 557 / 522 |

The Intel adaptive Vision client verified 14,155,776,000 bytes in 45 minutes
at 41.941 Mbit/s, with positive traffic in all 540 windows. CPU averaged
8.31% and peaked at 36.82%. Minute 42 averaged 7.66% and the final minute
averaged 7.80%. RSS started at 494.18 MiB and peaked at 499.40 MiB at the
end. The adaptive budget settled at 288 MiB and the process recorded
140 collections during traffic.
[SDK evidence](evidence/macos-adaptive-gc-2026-12-05.json)

#### Memory pressure after connection

The same embedded macOS client ran with a fixed 192 MiB Go limit, the
adaptive policy and the fixed limit again. Each 170-second trial verified
891,289,600 bytes through 2,720 separate Vision TLS connections. Every
five-second window had positive traffic. With 480,000 routing entries
already loaded, the fixture retained another 96 MiB of pointer-bearing
objects in steps beginning at 60 s. It released those objects at 124 s.
All six trials passed the transfer and pressure checks.

| Client and policy | Mbit/s | CPU mean / 5 s peak | CPU with all objects held | Collections while held | Median footprint while held (MiB) | Peak sampled RSS (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon, fixed before | 41.930 | 32.48 / 107.55% | 104.42% | 341 | 292.91 | 347.34 |
| Apple Silicon, adaptive | 41.911 | 6.48 / 13.03% | 4.86% | 1 | 321.21 | 327.17 |
| Apple Silicon, fixed after | 41.907 | 35.72 / 117.35% | 101.33% | 344 | 299.55 | 356.64 |
| Intel, fixed before | 41.928 | 57.29 / 182.76% | 156.26% | 238 | 248.00 | 343.34 |
| Intel, adaptive | 41.918 | 14.90 / 44.47% | 13.24% | 1 | 277.83 | 364.57 |
| Intel, fixed after | 41.943 | 48.01 / 180.04% | 166.14% | 226 | 248.59 | 346.87 |

The first budget increase followed the first allocation by 2.10 s on
Apple Silicon and 4.19 s on Intel. In the fixed controls, sustained
collection began 16.58–16.85 s after the first allocation. Adaptive
limits reached 320 MiB and fell to 288 MiB before the short trials ended.
The adaptive client used 28–30 MiB more charged memory than the first
fixed control while holding all objects. Darwin footprint and resident
memory count pages differently. These objects reproduce pressure on Go
with a known lifetime. The original video session has no heap snapshot
identifying the retained objects.

To reproduce, use [the standalone driver](../../tool/test_macos_desktop_retention.sh)
with `build`, an Apple producer checkout at `a56429a7` and a new work
directory. Run `short` or `long` with that directory and the pinned
Xray peer executable. The long case adds pressure from minute 41, releases
it at minute 46 and observes the remaining 14 minutes. The SDK client,
peer and verifier run separately over loopback. The measured CPU covers
the client process. HEV and the system Network Extension are outside
this test.
The first standalone hour reached certificate expiration near the end
and lacks a final verified transfer receipt. With a fresh three-hour
test certificate, the Apple Silicon client completed 57,600 HTTPS
connections, 18,874,368,000 verified bytes and 720 positive windows
at 41.943 Mbit/s. CPU averaged 5.01%, peaked at 6.61% and averaged
4.95% in the final minute. During full retention CPU averaged 5.02%
with 11 collections. The limit returned from 320 to 192 MiB in
140.49 s after release. Charged footprint was 228.66 MiB before the
ramp, 352.28 MiB at peak and 230.17 MiB at the end. RSS peaked and
ended at 375.61 MiB.
[Hosted controls](https://github.com/XIIIFOX/flutter_vless/actions/runs/47521881048) ·
[Results and policy transitions](evidence/macos-adaptive-gc-2026-12-05.json)

## Native Windows configuration matrix

All 16 legs on Windows x64 transferred 75 MiB and completed 240 connections
per leg at 41.9408–41.9428 Mbit/s. The round-robin profile verified 120
connections through each peer. The controlled heap remained around 131–133
MiB. At a forced 96 MiB budget, Xray averaged 164–202% of one core with 352–432
collections per 15-second leg. At 192 MiB, the cursor candidate used 7.50–9.06%
CPU with two or three collections and peak RSS of 203.4–204.4 MiB. The
96 MiB reference peak RSS was roughly 165–186 MiB. The stock and cursor
binaries at the same budget had mixed CPU differences. These are explicit
fixture budgets. The regular Windows VPN launches its own Xray process
without the macOS provider's memory setter.

## Explicit proxy, routing, and balancer results

Each desktop runner completed all four 60-second proxy loads using the
checksum-pinned Xray 26.11.9 CLI. The same run exercised typed DNS, Freedom
and GeoDAT routes, the protocol matrix, and macOS endpoint discovery.

| Platform | Strategy | Mbit/s | Mean / peak CPU | Peak memory | First exact response |
| --- | --- | ---: | ---: | ---: | ---: |
| macOS ARM | random | 17.21 | 1.14% / 1.50% | 33.08 MiB | 58 ms |
| macOS ARM | roundRobin | 17.11 | 1.00% / 1.03% | 31.73 MiB | 94 ms |
| macOS ARM | leastPing | 16.99 | 1.28% / 1.61% | 45.53 MiB | 110 ms |
| macOS ARM | leastLoad | 17.13 | 0.96% / 1.16% | 32.53 MiB | 64 ms |
| Windows x64 | random | 17.45 | 0.80% / 1.66% | 25.81 MiB | 544 ms |
| Windows x64 | roundRobin | 17.52 | 1.06% / 2.27% | 26.05 MiB | 510 ms |
| Windows x64 | leastPing | 17.47 | 1.65% / 2.50% | 43.75 MiB | 510 ms |
| Windows x64 | leastLoad | 17.59 | 1.12% / 1.48% | 26.34 MiB | 509 ms |

The leastPing peer loss and return were visible after 384 and 510 ms on macOS,
and after 627 and 502 ms on Windows. The corresponding leastLoad checks took
1,019 and 9,933 ms on macOS, and 1,006 and 10,596 ms on Windows. CPU is for the
Xray process. Memory is RSS on macOS and working set on Windows.

The current-source Windows Wintun check also passed direct, group and uncached
A/AAAA routing, primary-peer loss, and four native balancer diagnostics tests.
Protected transfer recovered in 2.891 seconds. The portable and regular proxy
paths each passed 21 checks. Release Example passed its integration and widget
checks and built under MSVC. A separate opt-in Wintun fixture checks exact
payload through owned Vision, WebSocket and XHTTP peers independently.

| Windows Wintun transport | 180-second exact payload | Mbit/s | Worker CPU mean / five-second peak | Peak combined RSS |
| --- | ---: | ---: | ---: | ---: |
| REALITY Vision | 943,718,400 bytes | 41.94 | 10.23% / 14.69% | 87.49 MiB |
| WebSocket/TLS | 943,718,400 bytes | 41.94 | 18.48% / 23.12% | 87.96 MiB |
| XHTTP H2/TLS | 943,718,400 bytes | 41.94 | 18.20% / 22.81% | 98.20 MiB |

All 36 five-second windows in each profile delivered exactly 25 MiB. The
three profiles retained their worker identities, and cleanup verified zero
WFP filters, owned workers and capture routes.

### Windows ten-minute Wintun transport matrix

The longer repeat used a byte-identical Xray binary. Every profile
verified 3,145,728,000 bytes at 41.94 Mbit/s. Each of the 120 five-second
windows per profile delivered exactly 25 MiB. No worker identity changed,
and cleanup again verified that no owned workers, capture routes or WFP
filters remained.

| Transport | Mean CPU, first / last 3 min | Mean / five-second peak CPU | Peak / final RSS | VPN start / stop |
| --- | ---: | ---: | ---: | ---: |
| REALITY Vision | 18.10% / 17.71% | 17.83% / 35.62% | 90.59 / 65.84 MiB | 1,884 / 244 ms |
| WebSocket/TLS | 15.07% / 14.77% | 14.90% / 27.19% | 86.84 / 57.94 MiB | 2,662 / 440 ms |
| XHTTP H2/TLS | 18.46% / 18.42% | 18.41% / 36.68% | 97.99 / 77.65 MiB | 1,696 / 558 ms |

CPU and RSS cover the Xray and tun2socks workers. Vision and XHTTP each had
one five-second window above 30% CPU, and both windows delivered their full
payload. Vision CPU was already higher at the beginning of the ten-minute
repeat and declined slightly by its end.

### Windows 45-minute Wintun transport matrix

The same Xray executable verified 14,155,776,000 bytes for each transport
at 41.94 Mbit/s. All 540 five-second load windows per transport delivered
exactly 25 MiB. No worker replacement, readiness failure, transfer error
or owned route/WFP leak occurred.

| Transport | Mean CPU by 15-minute window | Overall mean / peak CPU | Peak / final RSS | VPN start / stop |
| --- | ---: | ---: | ---: | ---: |
| REALITY Vision | 17.94% / 18.13% / 17.92% | 18.00% / 32.50% | 90.55 / 66.29 MiB | 1,785 / 827 ms |
| WebSocket/TLS | 11.72% / 12.03% / 11.51% | 11.75% / 16.56% | 85.38 / 63.38 MiB | 1,323 / 528 ms |
| XHTTP H2/TLS | 16.10% / 16.25% / 16.46% | 16.27% / 32.19% | 95.68 / 76.02 MiB | 2,029 / 620 ms |

CPU and RSS cover the Xray and tun2socks workers. At minute 42 the
five-second samples used 21.19%, 9.69% and 12.81% respectively and all
three delivered their complete payload. The earlier isolated 21-minute
timeout did not recur in any of these transport runs.

## Windows Wintun worker recovery

The live Windows fixture delivered 314,572,800 exact bytes in each of three
60-second load phases. Between phases it deliberately suspended one owned
worker. The same manager PID retained WFP protection throughout both recoveries.
Each recovery replaced both worker PIDs and delivered a new exact 1 MiB response.

| Phase | Throughput, Mbit/s | Xray mean / peak CPU | Tun2socks mean / peak CPU | Combined peak RSS |
| --- | ---: | ---: | ---: | ---: |
| First connection | 41.93 | 1.87% / 4.69% | 8.85% / 10.94% | 83.33 MiB |
| Connected after a tun2socks stall | 41.94 | 1.48% / 2.50% | 8.15% / 10.62% | 83.86 MiB |
| Connected after an Xray stall | 41.94 | 1.93% / 5.94% | 8.46% / 10.94% | 84.68 MiB |
| Final 15-second load | 41.94 | 2.29% | 7.19% | 76.98 MiB |

After suspending tun2socks, the first test transfer failed after 516 ms, the
status reported unavailable after 2.328 seconds, and a new exact transfer
arrived after 5.359 seconds. The corresponding Xray durations were 515 ms,
5.922 seconds and 7.984 seconds. The intentional stalls interrupted their test
flows. Scheduled load phases completed in full. CPU samples cover the two
persistent workers. The check verified cleanup of owned workers and WFP filters.

## Long Windows Wintun observation

During the first 15 minutes at 41.94 Mbit/s, the published-runtime profile
verified 4,718,592,000 bytes. Xray used 2.66% mean CPU and reached 30.18 MiB
RSS. Tun2socks used 13.64% mean CPU and reached 56.35 MiB RSS. The candidate
progressed to 6,768,558,080 exact bytes before one HTTP body stalled with a
five-second read timeout, around 21 minutes 31 seconds into loading. The
request had already received valid headers and the origin token. The last
resource samples retained both worker PIDs, and the runtime continuously
reported Running through the observed segment. This run ended before the
planned worker-suspension cases. The scope of the stall remains open.

The next 45-minute run passed at 41.94 Mbit/s with 14,155,776,000 verified
bytes, no incomplete transfers and stable identities for all three owned
processes. It used the correlated client and origin receipt harness. The
earlier body timeout did not recur. Cleanup removed the test workers and WFP
filters.

| Sustained window | Exact bytes | Xray + tun2socks mean / peak CPU | Combined peak RSS |
| --- | ---: | ---: | ---: |
| 0–15 min | 4,718,592,000 | 16.06% / 21.25% | 87.79 MiB |
| 15–30 min | 4,718,592,000 | 16.10% / 21.25% | 64.46 MiB |
| 30–45 min | 4,718,592,000 | 15.88% / 21.56% | 66.77 MiB |

At the last load sample both workers occupied 62.49 MiB combined. Xray peaked
at 5.94% CPU and 30.24 MiB. Tun2socks peaked at 18.44% CPU and 58.13 MiB. CPU
peaks use five-second windows and omit the temporary statistics query CLI.

## Cross-platform conclusions

The macOS zero-inbound incident and the late CPU spike were separate
observations. The pending read on the old bridge blocked new inbound
activity after HEV replacement. During the 430.6% CPU spike the same
provider continued moving bytes, and the sampled CPU stacks pointed to
Go collection. The controlled heap pressure fixture can also trigger
heavy collection on Windows when it explicitly sets a tight Go budget.
Windows and iOS use different native paths, and Android's reproduced
stalls involved worker recovery and socket-protection scheduling.
Keep CPU, generation and progress checks together on every platform.

A byte-counter cross-check on signed macOS 131 placed the CPU peak
between two 4 GiB crossings on the same interface. The sum of both
directions crossed 4 GiB 142 seconds before the peak at 45.10% CPU.
Inbound alone crossed it 204 seconds after the peak at 34.58% CPU.
At the 430.59% maximum the counters were 3,360,089,507 bytes inbound
and 2,066,561,019 outbound. The observed macOS spike and the Android
Vision spike therefore both occurred away from a 4 GiB rollover in
the measured traffic counters.

### First connection, repeat connection and active load

Times are measured from the event named in each cell. The macOS Intel
first-packet timer comes from HEV's test flow, the Windows readiness timer
comes from the native VPN manager, and the Android service timer starts
after the tap. They answer different latency questions. CPU uses one
logical core. iPhone memory is physical footprint. Other memory values
are resident set size. The startup CPU windows were measured only on iPhone.
The long tests and connection tests below can come from different builds.

| Platform | First connection | Repeat connection or worker recovery | Sustained load |
| --- | --- | --- | --- |
| macOS Intel, HEV + embedded Xray fixture | 2 ms to first packet with ACK every two segments | 3 ms to first packet on restart. Next 10 s at 41.65 Mbit/s, estimated CPU 51.82%, peak RSS 26.46 MiB | 20 min at 41.94 Mbit/s. Estimated CPU 39.36% mean / 56.13% peak, RSS 26.09 MiB peak |
| macOS Intel, Darwin TCP over hosted utun, Freedom | Connect 53.22 ms, first verified 64 KiB block 160.00 ms | Connect 47.68 ms, first verified block 153.91 ms. 50 MiB at 41.91 Mbit/s. Residual CPU 15.81%, peak RSS 30.33 MiB | 45 min at 41.94 Mbit/s. Residual CPU 17.83% mean / 50.47% peak, RSS 30.00 MiB peak |
| macOS Apple Silicon, Darwin TCP over hosted utun, Freedom | Connect 51.39 ms, first verified block 56.11 ms | Connect 29.54 ms, first verified block 126.78 ms. 50 MiB at 41.79 Mbit/s. Residual CPU 9.06%, peak RSS 40.08 MiB | 45 min at 41.94 Mbit/s. Residual CPU 8.84% mean / 11.92% peak, RSS 38.19 MiB peak |
| macOS Apple Silicon, signed Example 131 | Tap and ready timestamps unavailable | Requested HEV replacement within one provider. Worker exit to replacement thread 20.49 ms. Inbound bytes increased by the next five-second observation | Video, 1,190 s of qualified windows. Inbound mean 10.80 Mbit/s, CPU 11.13% mean / 44.57% peak, RSS 108.77 MiB peak. The separate later two-second window reached 430.59% |
| Windows x64, Wintun | 1.159 s to ready, 1.488 s to verified HTTPS | Reverse-route case on same runner, 0.738 s to ready and 0.893 s to HTTPS. Separate induced tun2socks / Xray stalls recovered exact data after 5.359 / 7.984 s | 45 min Vision at 41.94 Mbit/s. CPU 18.00% mean / 32.50% peak, RSS 90.55 MiB peak |
| Android API 35 emulator | ARM64 service start to Connected 1.530 s. Tap to verified 2 MiB 14.207 s, including six attempts | ARM64 service start to Connected 0.923 s, tap to verified 2 MiB 3.077 s. Separate Xray / tun2socks stalls recovered exact data after 38.106 / 38.916 s | x86_64 Vision, 45 min at 41.90 Mbit/s. CPU 15.94% mean / 61.52% peak. Service, Xray and tun2socks RSS peaked at 114.41, 46.13 and 74.00 MiB respectively |
| iPhone 13 Pro Max, signed VLESS/TCP baseline | Connected 0.967 s, first verified byte 0.989 s. Eight-second startup CPU 8.16% mean / 12.22% peak, footprint 15.24 MiB peak | Two reconnects reached Connected at 1.089 / 1.082 s and a verified byte at 1.129 / 1.143 s. CPU 8.67% / 8.79% mean, 13.36% / 13.43% peak. Footprint peaked at 16.06 MiB in both | 210.46 s at 15.11 Mbit/s. Seconds 30–180 averaged 21.36% CPU with a 37.18% peak, footprint 18.00 MiB peak |
| iPhone 13 Pro Max, signed Example 140, dedicated test profile | Connected 315 ms, first response body 356 ms | Recorded separately from the older iPhone baseline | 50 MiB in 14.69 s, 28.56 Mbit/s. Across two provider CPU windows 23.83% mean / 24.36% peak, footprint 13.44 MiB peak |
| iPhone 13 Pro Max, signed Example 147, on-device Vision TLS | Connected 210 ms, first byte 228 ms | Connected 203 ms, first byte 219 ms. Forced HEV replacement restored the first byte after 3.541 s | 45 min at 41.91 Mbit/s. CPU 21.61% mean / 22.46% peak, footprint 14.88 MiB peak |

The signed Apple Silicon observation used real video with variable traffic.
The iPhone baseline predates build 135. The Intel fixture excludes its data
source and receiver threads from estimated tunnel CPU. Further measurements
and per-platform workload definitions appear below.
[Windows connection receipts](https://github.com/XIIIFOX/flutter_vless/actions/runs/46870782049) ·
[Intel connection and restart receipts](https://github.com/XIIIFOX/flutter_vless/actions/runs/47383710950)

### Sustained forwarding checkpoints by platform

CPU is a percentage of one logical core. Peaks use the sampling interval in
the detailed platform report. Each row describes the workload and processes
actually measured. The mobile memory column distinguishes resident memory
from iOS physical footprint.

| Platform and measurement scope | Load | Verified Mbit/s / bytes | CPU mean / peak | Memory peak / late |
| --- | ---: | ---: | ---: | ---: |
| Apple Silicon, standalone Xray Vision with 192 MiB Go budget | 45 min | 41.94 / 14,155,776,000 | 6.79% / 13.96% | 324.58 / 194.05 MiB RSS |
| macOS Intel, HEV + embedded Xray SOCKS fixture with 1,460-byte MSS and Dispatch egress | 20 min | 41.94 / 6,291,456,000 | 65.13% / 80.59% | 26.79 MiB peak RSS |
| macOS Intel, same MSS and TCP ACK every second segment in the receiver fixture | 20 min | 41.94 / 6,291,456,000 | 39.36% / 56.13% | 26.09 MiB peak and final RSS |
| Windows x64, actual Wintun native workers and Vision | 45 min | 41.94 / 14,155,776,000 | 18.00% / 32.50% | 90.55 / 66.29 MiB RSS |
| Android API 35 x86_64, Vision VPN service and native workers with TUN and GC instrumentation | 45 min | 41.90 / 14,155,776,000 | 33.71% / 37.64% | 23.61 MiB late tun2socks RSS |
| Android API 35 x86_64, Vision on simulated cellular, same workers | 45 min | 41.91 / 14,155,776,000 | 13.37% / 15.55% | 25.50 / 25.50 MiB tun2socks RSS |
| iPhone 13 Pro Max, earlier signed Example provider with VLESS/TCP | 210 s | 15.1 / 397,388,260 | 21.36% / 37.18% in sustained phase | 18.00 MiB peak physical footprint |
| iPhone 13 Pro Max, signed Example 147, on-device Vision TLS peer | 45 min | 41.91 / 14,155,776,000 | 21.61% / 22.46% | 14.88 / 14.61 MiB physical footprint |
| Apple Silicon, hosted Darwin Vision, 770,000 domains, rebuilt SDK and HEV | 45 min | 41.94 / 14,155,776,000 | 11.16% / 17.97% residual | 559.89 / 354.88 MiB RSS |
| Intel, same hosted pressure profile, 1.075 s gap | 45 min | 41.94 / 14,155,776,000 | 17.40% / 33.47% residual | 483.19 / 483.19 MiB RSS |
| Apple Silicon, hosted Darwin Vision, published libraries | 60 min | 41.94 / 18,874,368,000 | 19.57% / 28.78% residual | 38.61 / 38.61 MiB RSS |
| Intel, same published libraries, CPU / gap / reconnect rate failed | 60 min | 41.94 / 18,874,368,000 | 60.11% / 172.23% residual | 29.55 / 29.54 MiB RSS |
| Intel, same published libraries with separate host measurement, passed | 60 min | 41.94 / 18,874,368,000 | 46.45% / 82.63% residual | 29.57 / 29.57 MiB RSS |
| Intel, rebuilt libraries, ordinary profile, passed | 60 min | 41.94 / 18,874,368,000 | 21.32% / 38.99% residual | 29.87 / 29.87 MiB RSS |

The Android baseline on a different hosted runner reached 61.52% CPU and
74.00 MiB tun2socks RSS at the same offered rate. Later tests on that
architecture passed without reproducing the late episode. The signed
iPhone completed the sustained transfer with the on-device TLS peer.
The signed macOS provider still needs a provisioned runner for a sustained
test. The hosted packet measurements include a Darwin utun test adapter.

## Runs

The [1.1.8+2 review commit](https://github.com/XIIIFOX/flutter_vless/pull/30)
at `a98d006b` passed [all 11 standard jobs](https://github.com/XIIIFOX/flutter_vless/actions/runs/47522271821).
The [main commit](https://github.com/XIIIFOX/flutter_vless/commit/369900f8f02dfcf28a0e7bec67778673638c6387)
has the identical file tree. Its [push validation](https://github.com/XIIIFOX/flutter_vless/actions/runs/47540040208)
passed all 11 jobs.
The review includes the production fixes and regression tests. The
manual soak drivers, diagnostic overlays and measurement receipts live
on this performance branch. Example resolves platform plugins from the
checkout. Consumers of published packages also need updated platform
packages to receive the Android and macOS wrapper changes.

The [full test-branch validation](https://github.com/XIIIFOX/flutter_vless/actions/runs/47514897103)
passed all 11 scheduled jobs on `d8d2cfbd`. These included Dart and Flutter,
Android native and emulator, Apple host policy and Xcode, Windows plugin,
and Core DNS and acceptance timing on Linux, macOS and Windows. The
subsequent Windows animation checks and the Android scan controls ran
separately. Production application and plugin sources matched this revision
at the time of those checks.

- [Intel packet bridge at fixed MSS](https://github.com/XIIIFOX/flutter_vless/actions/runs/47322200141)
- [Windows 45-minute load and recovery](https://github.com/XIIIFOX/flutter_vless/actions/runs/47319065070)
- [Apple Silicon 45-minute Vision pressure replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/47319456149)
- [Windows native Xray configuration matrix](https://github.com/XIIIFOX/flutter_vless/actions/runs/47319682987)
- [Windows worker-stall regression](https://github.com/XIIIFOX/flutter_vless/actions/runs/47324005299)
- [Windows 45-minute rerun with correlated flow receipts](https://github.com/XIIIFOX/flutter_vless/actions/runs/47324042862)
- [Proxy routes and four balancing strategies on Windows and Apple Silicon](https://github.com/XIIIFOX/flutter_vless/actions/runs/47325535691)
- [Intel one-minute matched runs and the separate legacy MSS case](https://github.com/XIIIFOX/flutter_vless/actions/runs/47326958957)
- [Intel matched-MSS stack capture](https://github.com/XIIIFOX/flutter_vless/actions/runs/47328693853)
- [Intel segment-size control at the same MTU, bridge, and speed](https://github.com/XIIIFOX/flutter_vless/actions/runs/47330555917)
- [Intel fixed-MSS shared packet queue comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/47335316273)
- [Intel fixed-MSS HEV polling measurements](https://github.com/XIIIFOX/flutter_vless/actions/runs/47341591672)
- [Intel 1460, 2560 and 3960 MSS sweep at fixed rate and MTU](https://github.com/XIIIFOX/flutter_vless/actions/runs/47343215068)
- [Intel 20-minute HEV poll suppression comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/47345528296)
- [Intel socket and Dispatch egress initial short comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/47368493335/attempts/1)
- [Intel socket and Dispatch egress sustained comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/47371342633)
- [Intel fixed-MSS TCP ACK cadence and explicit CPU target](https://github.com/XIIIFOX/flutter_vless/actions/runs/47383710950)
- [Apple Silicon 45-minute WebSocket, XHTTP, and round-robin pressure replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/47366615464)
- [Apple Silicon Go memory budget sweep](https://github.com/XIIIFOX/flutter_vless/actions/runs/47368811189)
- [Apple Silicon 45-minute Vision replay at 160 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/47371943492)
- [Windows current-source native typed profile and balancer](https://github.com/XIIIFOX/flutter_vless/actions/runs/47333234264)
- [Windows native Wintun VLESS transport matrix](https://github.com/XIIIFOX/flutter_vless/actions/runs/47334491962)
- [Windows ten-minute Wintun VLESS matrix](https://github.com/XIIIFOX/flutter_vless/actions/runs/47337117923)
- [Android ten-minute VLESS matrix on API 35 x86_64](https://github.com/XIIIFOX/flutter_vless/actions/runs/47337269096)
- [Windows 45-minute Wintun VLESS matrix](https://github.com/XIIIFOX/flutter_vless/actions/runs/47345741523)
- [Android 45-minute VLESS matrix on API 35 x86_64](https://github.com/XIIIFOX/flutter_vless/actions/runs/47346189704)
- [Android 45-minute XHTTP rerun after NDK setup failed](https://github.com/XIIIFOX/flutter_vless/actions/runs/47347377642)
- [Android Vision replay with native tun2socks GC and residency diagnostics](https://github.com/XIIIFOX/flutter_vless/actions/runs/47355937415)
- [Android Vision replay with TUN packet rates and native GC diagnostics](https://github.com/XIIIFOX/flutter_vless/actions/runs/47368489684)
