# iPhone 13 Pro Max, signed Release 165, 20 December 2026

**The hour passed delivery and sustained CPU. The release remains on hold.**
The iOS library now contains the optimization from 161 and keeps the
HEV recovery policy from 162. Mean extension CPU fell from 76.045% to
26.187%, a reduction of 49.86 percentage points or 65.56% relative to
162. The hour on 165 has one unexplained 1.047 s peak. A separate
[eight-flow control](#short-controls-on-165) exceeded the
[CPU acceptance criteria](performance-acceptance.md) repeatedly.

Each complete hour below used a new VPN connection, a signed Release
extension and a local test peer. All three verified **14,745,600 of
14,745,600 UDP packets**, including every payload byte, sequence number
and destination. There were no unsent, lost, duplicated, reordered,
corrupt or misdelivered packets, timeouts or empty 100 ms bins.
The [partial trace on 163](#the-interrupted-163-comparison) is excluded.

## Hourly comparison

CPU is the percentage of one logical CPU used by the VPN extension.
The first p99 and peak columns use roughly one-second intervals. The
five-sample p99 uses disjoint groups, the rolling peak uses all groups.

| Build | Mean CPU % | p99 % | Peak % | Samples ≥50% | Five-sample p99 % | Rolling peak % | Peak footprint MiB | Peak RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 162 | 76.045 | 88.613 | 93.617 | 3,072 / 3,510 | 85.899 | 90.152 | 23.47 | 48.39 |
| 164 | 21.743 | 46.941 | 49.530 | 0 / 3,511 | 46.009 | 46.977 | 18.17 | 45.00 |
| 165 | 26.187 | 46.418 | 51.195 | 1 / 3,517 | 45.484 | 46.371 | 18.28 | 44.48 |

### Delivery

Setup measures the test UDP association. Counts describe verified
datagrams per fixed receiver window. Each run offered the same rate.

| Build | Load s | Mbit/s | Setup ms | Worst send gap ms | Worst receive gap ms | 100 ms count | One-second count |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 162 | 3,600.000621 | 41.943033 | 17.16 | 12.182 | 47.117 | 276–540 | 4,009–4,197 |
| 164 | 3,599.999638 | 41.943044 | 16.04 | 6.886 | 23.549 | 344–476 | 4,080–4,112 |
| 165 | 3,600.000360 | 41.943036 | 5.84 | 13.069 | 46.173 | 212–604 | 4,071–4,126 |

### Coverage and tails

Trace duration sums the selected intervals. Tail samples ended after
second 3,600 and are included only in the last column here.

| Build | Trace s | Sample min / median / max s | Peak duration s | Peak end s | Tail samples | Mean with tail % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 162 | 3,599.658 | 0.983 / 1.024 / 1.080 | 1.028 | 523.877 | 2 | 76.005 |
| 164 | 3,599.495 | 0.993 / 1.022 / 1.073 | 1.001 | 1,720.496 | 2 | 21.740 |
| 165 | 3,599.847 | 0.991 / 1.019 / 1.073 | 1.047 | 3,543.630 | 1 | 26.184 |

### Work per packet

| Build | User % | System % | CPU µs/packet | UNIX calls/s | Context switches/s | Interrupt wakeups/s | Median threads |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 162 | 23.224 | 52.821 | 185.66 | 38,756 | 18,531 | 7,762 | 18 |
| 164 | 8.339 | 13.404 | 53.08 | 18,795 | 7,856 | 3,939 | 15 |
| 165 | 9.839 | 16.349 | 63.93 | 19,315 | 8,301 | 4,250 | 14 |

The table divides the measured provider CPU time by the nominal packet
rate to express the total cost per packet. It includes the provider's
other work. From 162 to 164 UNIX calls fell 51.5%, context switches
57.6% and interrupt wakeups 49.3%. System CPU fell 39.42 percentage
points, accounting for about 73% of the total CPU reduction. The counts
support the decision to reduce crossings between the socket and the
native queue. They cannot isolate the contributions of batching and
the Go scheduler setting.

The [162 thermal record](evidence/ios-162-2026-12-20/receipt.json)
changed from Nominal to Fair at 407.810 s and back at 1,777.809 s.
The 164 record remained Nominal. Restricting both series to the same
two Nominal spans of trace time still gives 80.16% for 162 and 19.10%
for 164. This includes only whole sample intervals within the specified
spans. The tests ran sequentially on one phone. They do not control for
every change in device conditions.

Release 165 stayed Nominal and averaged 27.97% in those same spans.
Across the full hour relative to 162, system CPU fell 69.05%. UNIX
calls fell 50.2%, context switches 55.2% and interrupt wakeups 45.2%.
The 164 and 165 hours use the same forwarding code. Their different
means show why a single short comparison can be misleading.

### Memory

| Build | Footprint | RSS | Private | Shared | Anonymous | Compressed | First / last 60 footprint | First / last 60 RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 162 | 19.95 | 36.70 | 15.16 | 3.12 | 19.55 | 3.69 | 16.85 / 20.16 | 47.02 / 36.25 |
| 164 | 16.00 | 42.22 | 12.88 | 4.17 | 15.61 | 3.00 | 14.30 / 16.24 | 41.27 / 41.78 |
| 165 | 16.13 | 41.12 | 12.05 | 4.19 | 15.72 | 3.44 | 14.22 / 16.29 | 41.14 / 41.56 |

All columns are medians in MiB. The last two columns use the first
and last 60 samples. The other columns use the full hour. The
[162](evidence/ios-164-2026-12-20/memory-162.csv),
[164](evidence/ios-164-2026-12-20/memory-164.csv) and
[165](evidence/ios-164-2026-12-20/memory-165.csv) tables also give the
original counters in bytes for each ten-minute window.

Median RSS increased 5.52 MiB between 162 and 164. Median private memory
decreased 2.28 MiB, median anonymous memory decreased 3.94 MiB and
peak RSS decreased 3.39 MiB. At 1,790–1,794 s in 164, the compressed
counter rose from zero to about 3 MiB as RSS fell from 45.00 to
41.44 MiB. Median footprint over the last three ten-minute windows
was 16.24, 16.30 and 16.31 MiB. These counters overlap and cannot
account for every RSS page. The RSS difference alone is insufficient
evidence of a leak. This measurement contains no allocation backtraces.

In 165, median RSS was 4.42 MiB higher than in 162, while peak RSS
was 3.91 MiB lower. Median private memory fell by 3.11 MiB and median
anonymous memory by 3.83 MiB. Over the final three ten-minute windows
median footprint rose from 16.20 to 16.34 and 16.63 MiB. Median RSS
was 41.02, 41.08 and 41.58 MiB. The small late increase merits tracking
across longer sessions. This hour cannot rule out slow retention.

## Within each connection

The figures for memory in the following tables are medians. CPU is
duration-weighted. Each packet column comes from the receiver's clock.

### Release 165

[Receipt](evidence/ios-164-2026-12-20/final-165/receipt.json) ·
[CPU and memory](evidence/ios-164-2026-12-20/final-165/intervals.csv) ·
[Offered packets](evidence/ios-164-2026-12-20/final-165/offered.csv) ·
[Received packets](evidence/ios-164-2026-12-20/final-165/delivery.csv)

| Minutes | Received | User % | System % | CPU % | Peak % | ≥50 / samples | Footprint MiB | RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0–10 | 2,457,600 | 9.47 | 15.21 | 24.68 | 47.25 | 0 / 585 | 15.53 | 44.09 |
| 10–20 | 2,457,600 | 7.69 | 11.63 | 19.32 | 32.32 | 0 / 586 | 15.81 | 42.27 |
| 20–30 | 2,457,600 | 10.89 | 19.03 | 29.92 | 46.88 | 0 / 587 | 16.03 | 40.80 |
| 30–40 | 2,457,600 | 12.95 | 23.23 | 36.19 | 48.34 | 0 / 586 | 16.20 | 41.02 |
| 40–50 | 2,457,600 | 6.88 | 9.94 | 16.82 | 21.94 | 0 / 586 | 16.34 | 41.08 |
| 50–60 | 2,457,600 | 11.15 | 19.03 | 30.18 | 51.20 | 1 / 587 | 16.63 | 41.58 |

Mean CPU was 24.64% in the first half and 27.73% in the second.
The highest rolling five-sample average, 46.37%, occurred in the
fourth ten-minute window. CPU then averaged 16.82% over the next ten
minutes. In the last minute it averaged 43.75%.

#### The interval above 50%

The only crossing was at 3,542.583–3,543.630 s. CPU rose from 44.14%
to 51.20%, then fell to 46.75% and 42.38%. The 30 preceding intervals
averaged 44.94% and the 30 following ones 44.18%. Even the highest
five-sample average containing the peak measured 46.32%.

| Extension observation | Previous | Peak |
| --- | ---: | ---: |
| User CPU % | 16.16 | 17.26 |
| System CPU % | 27.99 | 33.93 |
| UNIX calls/s | 21,431 | 23,814 |
| Context switches/s | 9,436 | 10,929 |
| Interrupt wakeups/s | 5,256 | 6,379 |
| Physical footprint MiB | 16.39 | 15.89 |
| RSS MiB | 41.56 | 41.56 |

Most of the change came from system time. The peak interval contained
no new page faults or page-ins. The [whole-device counter](evidence/ios-164-2026-12-20/final-165/device-cpu.csv)
moved from 184.13% to 321.50%, then 262.24% and 182.46%. This includes
all processes on the phone, including the peer and traffic generator.
The 321.50% interval overlapped the extension peak by 0.923 s. The phone
reached or exceeded the unrounded value in 434 of 3,518 samples. This
counter cannot substitute for an independent fixed CPU task. It gives
no evidence of the extension itself returning to 300%.

In seconds 3,538 through 3,548 on the traffic clock, each second had
4,096 sends and 4,096 deliveries. Individual receive bins contained
402–418 packets. The largest dip and catch-up, 212 then 604 in adjacent
100 ms bins, occurred near 2,445 s. No comparable burst is visible
near the late CPU peak. Separate clocks limit precise attribution.
There is no full-hour worker, GC or CPU frequency trace to establish
the cause. Keep this event open for review.

### Release 164

[Receipt](evidence/ios-164-2026-12-20/receipt.json) ·
[CPU and memory](evidence/ios-164-2026-12-20/intervals.csv) ·
[Offered packets](evidence/ios-164-2026-12-20/offered.csv) ·
[Received packets](evidence/ios-164-2026-12-20/delivery.csv)

| Minutes | Received | User % | System % | CPU % | Peak % | ≥50 / samples | Footprint MiB | RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0–10 | 2,457,600 | 7.82 | 12.03 | 19.86 | 27.28 | 0 / 585 | 15.66 | 44.45 |
| 10–20 | 2,457,600 | 7.89 | 12.43 | 20.32 | 25.90 | 0 / 585 | 15.41 | 44.77 |
| 20–30 | 2,457,600 | 12.05 | 22.01 | 34.06 | 49.53 | 0 / 585 | 15.45 | 44.88 |
| 30–40 | 2,457,600 | 6.71 | 9.77 | 16.48 | 20.58 | 0 / 586 | 16.24 | 41.12 |
| 40–50 | 2,457,600 | 7.24 | 10.96 | 18.21 | 26.21 | 0 / 585 | 16.30 | 42.08 |
| 50–60 | 2,457,600 | 8.31 | 13.21 | 21.53 | 48.17 | 0 / 585 | 16.31 | 42.14 |

The peak ended at 1,720.496 s and lasted 1.001 s. At 1,080–1,320 s
CPU averaged 16.35%, compared with 45.37% at 1,440–1,740 s. Both
windows had a median of 15 threads. Median physical footprint was
15.63 and 15.36 MiB respectively. The receiver counted 4,080–4,112
packets per second across the hour, with 344–476 in each 100 ms bin.
The last minute averaged 35.09% CPU and peaked at 48.17%.

## Short controls on 165

Each row used another connection with the same signed extension.
The [control files](evidence/ios-164-2026-12-20/short-controls) include
each interval. The short trials cover different traffic patterns and
cannot replace the hour.

### UDP at the same aggregate rate

Each 60 s trial verified 245,760 packets and 314,572,800 bytes. Each
of four associations delivered 61,440 packets, each of eight delivered
30,720. The counters for loss, duplicates, corruption, reordering,
wrong clients and unsent packets were all zero on every association.

| Flows | Mbit/s | Trace s | Mean % | p99 and peak % | ≥50 / samples | Rolling five peak % | Peak footprint / RSS MiB | Max gap, aggregate / single flow ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [4](evidence/ios-164-2026-12-20/short-controls/flows04/receipt.json) | 41.943542 | 61.813 | 44.211 | 47.880 | 0 / 60 | 46.513 | 17.52 / 44.41 | 24.346 / 31.669 |
| [8](evidence/ios-164-2026-12-20/short-controls/flows08/receipt.json) | 41.942155 | 61.591 | 48.297 | 53.575 | 30 / 60 | 50.823 | 17.31 / 44.33 | 15.969 / 33.223 |
| [8, profiled](evidence/ios-164-2026-12-20/short-controls/repeat08/receipt.json) | 41.943398 | 42.408 | 45.166 | 49.383 | 0 / 41 | 46.879 | 15.89 / 42.77 | 24.883 / 50.006 |

**The first eight-flow trial fails CPU qualification.** Its longest
continuous stretch at or above 50% lasted 5.111 s. The last six
datagrams arrived in the first bin after the 60 s mark. All were
verified by 60.001266 s. The CSV includes 600 bins for the scheduled
load and 100 additional bins for draining, including unused zero bins.

Comparing the 10–40 s trace window of the first two trials gives the
following rates. These are sequential runs. The difference cannot be
attributed to association count alone.

| Flows | User % | System % | CPU % | UNIX calls/s | Context switches/s | Interrupt wakeups/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 4 | 16.05 | 29.59 | 45.64 | 22,241 | 9,779 | 5,655 |
| 8 | 17.16 | 32.71 | 49.87 | 24,117 | 10,741 | 6,261 |

The repeat included Time Profiler. It covered only 42.408 s of process
CPU and cannot clear the original failure. Over a fixed 38 s, the
[profile](evidence/ios-164-2026-12-20/short-controls/repeat08/pilot.json)
attributed 11,946 sampled milliseconds to Go including Xray (31.44%),
2,928 to HEV (7.71%), 1,889 to the native channel (4.97%) and two
to other work. [Core labels](evidence/ios-164-2026-12-20/short-controls/repeat08/pilot-cores.csv)
placed 16,755 of 16,765 samples on efficiency cores. There is no stack
capture from the actual failing trial. Repeat the one, four and eight
association runs in alternating order with identical monitoring and
a fixed aggregate rate before changing the forwarding policy.

### Other transports

The sender scheduled 80 chunks of 65,536 bytes per second. Five 50 MiB
bodies were verified. The balancer reached two distinct nodes. Timing
columns in that row cover its final response only. CPU reflects the
recorded portion of each trial.

| Transport | Verified MiB | Sampled s | Mean / peak CPU % | Body span s | Last byte s | Additional time to EOF s | Request Mbit/s | Longest body gap ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Vision TLS](evidence/ios-164-2026-12-20/short-controls/vision01/receipt.json) | 50 | 10.287 | 13.94 / 22.31 | 9.993 | 10.019 | 2.003 | 34.89 | 18.983 |
| [WebSocket TLS](evidence/ios-164-2026-12-20/short-controls/ws01/receipt.json) | 50 | 8.246 | 29.73 / 32.48 | 9.992 | 10.062 | 1.002 | 37.91 | 15.590 |
| [XHTTP H2 TLS](evidence/ios-164-2026-12-20/short-controls/xhttp01/receipt.json) | 50 | 9.291 | 22.85 / 30.45 | 9.993 | 10.013 | 2.005 | 34.90 | 24.311 |
| [Vision TLS balancer](evidence/ios-164-2026-12-20/short-controls/balance01/receipt.json) | 100 | 19.725 | 19.27 / 24.03 | 9.989 | 10.006 | 2.004 | 34.92 | 15.119 |

The body spans were close to the paced ten seconds. Request throughput
includes an additional one to two seconds after the last byte. The
origin of that close delay has not been isolated. These short checks
do not qualify sustained TCP speed.

## What ran on the phone

The physical iPhone 13 Pro Max ran an Apple Network Extension. The
ordinary Release Example supplied the entire signed `XrayTunnel.appex`.
A temporary app on the phone ran the workload and a local VLESS peer
using WebSocket and TLS. The verifier checks the full payload, the
intended client and the sequence number. The provider had no added
profiler callbacks, sampling timers or artificial CPU load. External
internet speed, public server latency, other VPN clients and battery life
are outside this experiment.

The [reproduction procedure](../../tool/fixtures/ios-udp-channel/device/README.md)
checks both app signatures and compares every extension file. Each
measurement starts a new provider on a disabled, dedicated test profile.
The sender offers 4,096 numbered 1,280-byte datagrams per second in
groups of eight through one UDP association. This is 41.94304 Mbit/s,
0.0311% above the 41.93 Mbit/s target, the same load as on
[Release 162](ios-signed-hour-162.md). The test receiver uses a
512 KiB socket buffer. An exact hour contains 18,874,368,000 payload bytes.

Instruments Activity Monitor recorded XrayTunnel over USB. Provider CPU
equals elapsed user plus system CPU time divided by measured wall time.
100% means one logical CPU. Means are weighted by elapsed time. The
nearest-rank p99 and the peak use the individual intervals that ended
within the first 3,600 trace seconds. Later samples are kept separately.
The rolling five-sample maximum uses every possible starting position.
The five-sample p99 uses complete, non-overlapping groups. Footprint
and RSS are different OS measurements and must not be added.

Packets use sender time while CPU and memory use trace time. The table
uses ten-minute slices of each clock independently. Do not assign a packet
to a specific CPU sample. The 100 ms counts and the maximum gap in the
receiver provide separate checks for stalls.

### Which build was measured

[Source 66f3042f](https://github.com/XIIIFOX/flutter_vless/commit/66f3042fdb71fb9adf29086fc0fad827f880f113)
contains the integrated iOS runtime. Release 164 used the extension
executable with SHA-256
`775c2152fa26c86f700df8704ad3116686a2eaf667c84ec6f138736a6e721189`.
[Example 165](https://github.com/XIIIFOX/flutter_vless/commit/01847059be398bc77a031c71d38c987273ea31c9)
retains the same Xray and HEV archives. It changes the Apple startup DNS
deadline handling and the build number. Its executable SHA-256 is
`d05dbd88511b9661a89687d21d026a62075d9dea876916cf2ad249c70ffe5dc0`.
The controlled UDP path uses a numeric local endpoint.

The [Apple producer run](https://github.com/XIIIFOX/flutter_vless/actions/runs/50657307347)
built Xray 26.11.9 with Go 1.27.3. All 88 recorded input hashes matched
the local producer at `66f3042f`. The [artifact comparison](evidence/ios-164-2026-12-20/binaries.json)
records both sets of file hashes and all three architecture slices.
The hosted Xcode 26.6 / SDK 26.5 and local Xcode / SDK 27.3 produced
different archives. In each architecture the `go.o` text section matched
after excluding bytes 16 through 98 containing the Go build ID. Native
objects and metadata can still differ. The phone used the local, signed
build. A later change to the routing CLI test affects a source manifest
entry only.

Two subsequent builds on [910e6e57](https://github.com/XIIIFOX/flutter_vless/actions/runs/50665649848)
and [e36a6358](https://github.com/XIIIFOX/flutter_vless/actions/runs/50667908615)
passed on both iOS and macOS. For the latter, all 88 iOS and 83 macOS
source hashes matched the integration checkout. The iOS producer retained
the same strong exports. The [comparison for 165](evidence/ios-164-2026-12-20/final-165/binaries.json)
includes the hashes of the three iOS and two macOS Go text sections
computed as above. All five matched their respective local archives.
Both macOS slices came from r2 in the checkout. The hosted artifacts
were used for validation only.

The iOS candidate is bundled in this checkout. Consumers downloading
the public SDK still receive r2, with HEV recovery and the original SOCKS
UDP path. A separate public runtime release and pin update are needed.

## What changed in the library

The [earlier diagnostic 161](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release/udp-transfer-and-close.md#one-hour-on-the-physical-phone)
averaged 43.75% CPU and peaked at 52.03% in approximately five-second
samples. That extension had internal counters and experimental code.
The signed [Release 162](ios-signed-hour-162.md) included the utun queue
fix and used native SOCKS UDP for each reply. A difference between those
two hours alone cannot identify the cost of the recovery fix.

[Example 164](../../third_party/xray-ios-udp/README.md) uses one Go
scheduler processor in the iOS VPN extension. The HEV worker and native
threads run independently. Xray can put up to eight ready datagrams
through the same native call. A real UDP datagram wakes the HEV reader.
Before draining the remaining replies, HEV checks the entire first frame.
Queue storage stays below 448 KiB across all associations. The first
pressured utun send stops the accelerated drain, retaining the shared
retry budget from 162. Other platforms and the app-side proxy keep their
own scheduler policy.

The 163 prototype could mistake a reader paused between recvmsg and
acknowledgement for a lost wakeup. A deterministic 2.1 s pause produced
a false close. The final implementation records the read until completion
even on an empty socket. [Regression tests](../../tool/fixtures/ios-udp-channel)
also cover a genuinely missing first datagram, descriptor and port reuse,
cancellation, unsupported peers, IPv4/IPv6, full queues, short stalls and
counter accuracy. The producer's Go tests passed with the race detector.
The native address/undefined-behaviour and thread sanitizer runs each
verified 32,768 replies through eight concurrent pairs.

### Recovery with the two linked archives

The iOS 26.5 simulator linked the actual Xray and HEV archives. The
fixture used two authenticated loopback SOCKS associations and supplied
the sender inputs directly to the Xray archive. Results from the second
test, with the HEV-only control alongside it, are below. Both address
families used a 1,500-byte MTU. All subsequent requests stayed on their
original associations. The first eight replies on each of the two flows
are counted as probes. The two extra payloads per family test the FIFO
after pressure.

| Path | Hold, IPv4 / IPv6 ms | Held packets delivered | Subsequent probes | Extra FIFO replies |
| --- | ---: | ---: | ---: | ---: |
| Xray + HEV | 100.02 / 100.02 | 2/2 | 32/32 | 4/4 |
| Xray + HEV | 350.02 / 350.01 | 0/2 | 32/32 | 4/4 |
| HEV only | 100.38 / 100.05 | 2/2 | 32/32 | — |
| HEV only | 350.02 / 350.02 | 0/2 | 32/32 | — |

The long hold deliberately exceeds HEV's retry budget. Its two dropped
datagrams per path are real. This verifies recovery after exhaustion.
The signed hour has no forced reader stall and requires zero loss.

The [hosted build](https://github.com/XIIIFOX/flutter_vless/actions/runs/50667908615/job/156345096669)
also delivered both held packets at 100.16 and 100.22 ms. The two
350.17 and 350.04 ms holds each lost the held packet. All 32 probes
and all four FIFO replies in each setup arrived after pressure.

### Why test system time and GC separately

In a [separate instrumented 162 diagnostic](evidence/ios-164-2026-12-20/diagnostic-162/runs.csv),
both worker groups became more expensive together. In
[D04](evidence/ios-164-2026-12-20/diagnostic-162/d04-tagged.csv) the
eight-second spans 33.82–41.81 s and 42.81–50.81 s measured 41.54% and
81.71% total CPU. System time went from 27.35% to 56.78%. Both spans
had 30 GC cycles. Allocation rates were 2.80 and 2.82 MiB/s. The live
heap measured 2.61 and 2.63 MiB. In the reverse direction
[D08](evidence/ios-164-2026-12-20/diagnostic-162/d08-tagged.csv)
delivered the same number of packets each minute. In its
[first and last minutes](evidence/ios-164-2026-12-20/diagnostic-162/d08-minutes.csv)
Go including Xray averaged 63.53% and 25.56%, while HEV averaged
18.38% and 7.24%. These diagnostics recorded worker thread deltas
inside the extension without Instruments. Only intervals with stable
thread membership support the worker split. System time is already
included in those totals. These observations argue against a sudden
increase in allocation or GC frequency as the primary explanation.

For the signed 164 extension a separate 60 s trial delivered
245,760 packets with a 20.12 ms maximum gap. Its
[41 process intervals](evidence/ios-164-2026-12-20/component-check/intervals.csv)
covered 42.059 s and averaged 19.81%, peaking at 25.84%. The
[Time Profiler sample counts](evidence/ios-164-2026-12-20/component-check/pilot-stacks.csv)
use the fixed interval from second 4 up to second 42 in the same trace.
The first identified frame in the extension image assigned each sample
to one group. The [image offsets and marker counts](evidence/ios-164-2026-12-20/component-check/pilot.json)
are specific to this signed binary.

| Stack group | Samples of 1 ms | Estimated CPU over 38 s |
| --- | ---: | ---: |
| Go, Xray and bindings | 5,276 | 13.88% |
| HEV and its native dependencies | 1,423 | 3.74% |
| Native reply channel | 869 | 2.29% |
| Other | 2 | 0.01% |

The samples include both `fv_tx_group` and `flv_udp_v1_rx_pop`.
This establishes that the linked path ran. Each count represents a
sampled millisecond. The pilot has a different profiler and observation
window from the full hour. The production extension contains no per-worker
timing hooks or GC journal.

### Component costs on 165

The [one-minute check](evidence/ios-164-2026-12-20/component-check-165/receipt.json)
on 165 also delivered all 245,760 packets. The longest gap was 19.77 ms.
The 41 [Activity Monitor intervals](evidence/ios-164-2026-12-20/component-check-165/intervals.csv)
covered 42.071 s, averaging 27.73% CPU and peaking at 47.30%.
The [matching Time Profiler samples](evidence/ios-164-2026-12-20/component-check-165/pilot-stacks.csv)
recorded the following change within a single connection.

| Trace s | Go + Xray % | HEV % | Channel % | Other % | Process % | UNIX calls/s | Wakeups/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4–14 | 9.61 | 2.47 | 1.70 | 0.00 | 14.48 | 16,476 | 3,126 |
| 14–24 | 13.61 | 3.64 | 2.29 | 0.00 | 19.40 | 17,633 | 3,519 |
| 24–34 | 26.61 | 6.66 | 4.50 | 0.14 | 38.06 | 21,100 | 5,042 |
| 34–42 | 31.55 | 8.11 | 5.05 | 0.03 | 46.13 | 21,966 | 5,606 |

Over those 38 s, the [stack counts](evidence/ios-164-2026-12-20/component-check-165/pilot.json)
give 19.76% for Go including Xray, 5.07% for HEV, 3.30% for the
channel and 0.04% for other frames. Process CPU and event rates
come from elapsed intervals ending in each window. The stacks come
from individual millisecond samples over slightly different boundaries.
Each category grew. The median thread count stayed at 14. Activity
Monitor showed system CPU increasing from 8.12% to 30.20% while median
physical footprint moved from 15.25 to 15.47 MiB.

Instruments labelled 10,700 of 10,702 samples on
[165](evidence/ios-164-2026-12-20/component-check-165/pilot-cores.csv)
and 7,565 of 7,570 on
[164](evidence/ios-164-2026-12-20/component-check/pilot-cores.csv) as
E Core. Only one of the final 3,579 samples on 165 used another label.
The distribution gives little support for a change in core type as the
cause of this particular transition. The traces have no clock frequency
counter. They cannot establish why each unit of work cost more or assign
the full-hour peak to a particular worker. The
[exporter](../../tool/fixtures/ios-udp-channel/device/export-pilot.py)
checks the signed image, sample weights and symbol order before emitting
relative counts.

## The interrupted 163 comparison

The [receiver](evidence/ios-164-2026-12-20/comparison-163/receipt.json)
verified 14,745,600 packets at 41.943044 Mbit/s, maximum gap 45.020 ms.
Two USB interruptions discarded early Instruments data. The same
extension process remained present. The
[resumed trace](evidence/ios-164-2026-12-20/comparison-163/intervals.csv)
contains only 2,379 intervals covering 2,436.161 s, with a new time
origin. Mean CPU in this part was 23.53%, p99 46.39%. Three samples
reached 50% or above near seconds 1,932–1,936 of the resumed trace.
The worst interval measured 51.52% over 1.040 s. The largest rolling
five-interval average was 49.65%. Footprint stayed at 16.28 MiB in
those high samples. This partial capture cannot qualify a complete
hour or attribute the peaks to a particular worker.

## Restoration and replay

After the controls the phone had the signed ordinary Release 165 installed
over the temporary host. There was no uninstall. The [restoration record](evidence/ios-164-2026-12-20/final-165/restore.json)
shows the matching installation location, retained test receipt, valid
signature and stopped provider. The test profile returned to its original
disabled state. The signed extension digest matches every 165 receipt.

Run from the repository root with Python 3. No device is needed for replay.

~~~sh
checks=tool/fixtures/ios-udp-channel
evidence=doc/release/evidence/ios-164-2026-12-20
python3 -B "$checks/test-hour.py"
python3 -B "$checks/check-hour.py" "$evidence"
python3 -B "$checks/check-hour.py" "$evidence/final-165"
~~~

The last command deliberately returns a nonzero result and requests
review of the 51.195% peak. The regression tests require that outcome.
They also preserve the 162 failure, the 164 result, the interrupted
trace verdict, the eight-flow failure and delivery through the drain.
Passing the test suite only validates these decisions and the recorded
measurements.

The evidence directory retains its original 164 name to keep links
stable. Times are relative. The optional whole-device CSV contains
only the interval end time and total CPU load from `sysmon-system`.
Process counters come from the selected extension. No credentials,
network configuration, other process names or signing files are needed.
