# Windows IPv6 UDP on the published release

This is the historical comparison with the original receiver and
published workers. See the [native receiver and Windows UDP update](windows-udp-native.md)
for the Wintun failure reproduction and subsequent hours. With 16 MiB
rings at `423a826d`, four steady hours passed and all four
[mixed TCP and UDP trials](windows-udp-native.md#mixed-traffic-with-16-mib-wintun-rings)
failed. The failures below remain part of the release record.

**Release assessment on 20 December 2026.** Both one-hour tests with
an 8 MiB receiver delivered all 14,745,600 packets on both Windows
versions. Windows Server 2022 still needs CPU investigation. Server 2025
lost data when the 2 MiB test receiver filled. The 2 MiB Server 2022
repeat also missed its sender budget. These results establish functional
IPv6 VPN delivery with the published workers. They do not establish
unconditional zero loss or CPU below 50%.

The [Windows runtime workflow](../../.github/workflows/windows-runtime.yml)
exercises the native VPN manager on disposable Windows Server x64 runners.
The [test](../../tool/windows/release_ipv6_udp.py) checks the released
[Xray 26.11.9-r2](xray-windows-v26.11.9-r2.md) archive, manifest, executable,
Example tun2socks and Wintun DLL digests. It verifies both serving child
processes, including the private Xray copy. No diagnostic worker or queue
overlay is selected.

The test client uses the owned Wintun IPv6 source. A marked request for
`2001:db8:85::7` must reach a controlled SOCKS endpoint over the local
IPv4 underlay. The sustained direction is downlink. The last challenge
must use the same association. This qualifies IPv6 application traffic
through Wintun on the hosted VM. Public IPv6 connectivity, WAN loss,
continuous uplink and the Flutter UI are outside this measurement.

The source offers 4,096 payloads of 1,280 bytes every second, in groups of
eight. This gives **41.94304 Mbit/s**, 0.0311% above the 41.93 Mbit/s
target. The receiver verifies the entire payload, run nonce and sequence
without retransmission. Timed throughput includes late delivery and uses
at least the full nominal duration. Each receiver capacity below is an
explicit test client setting. The two capacities use independent hosts.
No socket in either serving worker is resized.

## Final hour with a dedicated receiver

The [final run](https://github.com/XIIIFOX/flutter_vless/actions/runs/50625199931)
used `377325ff`, the swept schedule and the threaded test reader.
Every row ran for 3,600 seconds. Each complete run covered 18,874,368,000
verified payload bytes. All eight companion jobs, including both Release
Example builds, routing, proxy and protected recovery, passed.

| Server | Sink MiB | Unsent | Missing after send | Mbit/s | Mean CPU | p99 | Peak | Peak rolling 5 s | Peak RSS MiB | Longest gap ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022 | 2 | 152 | 0 | 41.94261 | 29.30% | 53.13% | 142.18% | 59.06% | 68.82 | 147.3 |
| 2022 | 8 | 0 | 0 | 41.94304 | 13.87% | 31.24% | 145.33% | 48.43% | 68.95 | 152.7 |
| 2025 | 2 | 0 | 1,686 | 41.93824 | 22.77% | 42.18% | 51.57% | 34.69% | 72.37 | 172.1 |
| 2025 | 8 | 0 | 0 | 41.94304 | 19.40% | 40.63% | 51.58% | 32.19% | 73.58 | 134.4 |

Both 8 MiB jobs passed their automated gates. Both 2 MiB jobs failed.
There were no duplicate, corrupt or reordered datagrams, association
changes or Wintun interface errors or drops. The calibrated Xray counter
matched every **sent** packet on all four VMs.

* **2022 with 2 MiB.** The sender fell up to 3.854 s behind its target
  schedule cumulatively. Only 28 of 720 five-second blocks achieved
  the requested sweep. The sender stopped at its original deadline,
  leaving 152 datagrams unsent. This is a failed load test. Its p99 is
  also over the CPU limit. There was no corresponding multi-second
  delivery pause.
* **2025 with 2 MiB.** The [receiver observations](evidence/windows-ipv6-r2/queues.csv)
  show 11 full Winsock queue readings at 2,097,152 bytes in two intervals.
  At 162.396 s the first missing ID was 1,639 packets above the verified
  count. At 456.292 s the difference was 1,637 after accounting for the
  previous losses. The nominal limit is 1,638.4 payloads. The two
  episodes account for 1,436 and 250 missing packets. These observations
  directly confirm saturation of the final test socket and strongly
  implicate it in the loss. They cannot exclude a concurrent downstream
  loss elsewhere. The 8 MiB sink on another host peaked at 18.23%.
  The corresponding 2022 peaks were 97.05% and 38.30%. These measurements
  do not justify a blanket change to production socket buffers.
* **CPU.** The counts at or above 50% were 66, 2, 2 and 1 in table
  order. The 2022 peaks ended at 495 and 354 s. Tun2socks alone reached
  121.87% and 129.71%, with 6.12 and 9.87 times its median cycle count.
  The second peak coincided with only 8,960 queued test bytes. These
  events merit profiling independently of receiver saturation. In the
  8 MiB job 35 five-second windows had zero tun2socks ticks despite
  traffic. On 2025 both CPU peaks had tun2socks cycles within 1% of the
  median. The [peak criteria](performance-acceptance.md) require review
  separately from a passing job.
* **Memory.** Median combined private memory between minutes 10–20
  and 50–60 changed by −0.31, +0.13, −0.21 and −0.20 MiB in table
  order. End RSS was 36.35, 36.79, 38.40 and 36.02 MiB. No upward trend
  of several MiB was reproduced in these windows. These counters do not
  measure the Go heap or kernel allocations.

## Hour on the original reader

The [first sweep hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/50618552718)
used `3298a757` and the inline reader. Every VM sent 14,745,600 packets.
The calibrated Xray counter saw all of them. There were no duplicate,
reordered or damaged packets. No association changed and cleanup passed.
CPU covers the long-lived Xray and tun2socks processes on one logical
core. RSS is the sum of their working sets. All p99 and peak columns use
one-second samples unless specified. The [hourly checks](evidence/windows-ipv6-r2/hour-checks.csv)
include non-overlapping five-second rate minima. The
[event table](evidence/windows-ipv6-r2/hour-events.csv) keeps the seconds
around CPU spikes, missing data and worker cycle peaks.

| Server | Sink MiB | Missing | Mbit/s | Mean CPU | p99 | Peak | Peak rolling 5 s | Peak RSS MiB | Longest gap ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022 | 2 | 0 | 41.94304 | 7.86% | 20.32% | 101.63% | 34.69% | 67.76 | 134.2 |
| 2022 | 8 | 0 | 41.94304 | 7.92% | 20.32% | 93.76% | 26.87% | 68.14 | 153.7 |
| 2025 | 2 | 30 | 41.94295 | 12.99% | 28.13% | 44.23% | 23.75% | 74.21 | 109.6 |
| 2025 | 8 | 0 | 41.94304 | 22.16% | 40.62% | 51.58% | 34.07% | 76.96 | 156.1 |

Server 2025 with 2 MiB failed the delivery requirement. Three missing
ranges, IDs 231664–231679, 231684–231695 and 231702–231703, fall near
56.6 seconds of scheduled traffic. This is a downstream deficit of
0.000203%. The reader saw 4,194 valid packets in the affected one-second
interval. No Wintun error, Wintun drop or UDP receive error was recorded.
Queue occupancy was unavailable in this run. The data cannot distinguish
loss in the local relay, the worker, the driver or the final receiver.

**Review both 2022 spikes.** Each occurred once during the hour, ending
at 535 s and 503 s. Both intervals verified 4,096 packets. Their
tun2socks CPU contributions were 92.25% and 90.63%. The corresponding
cycle counts were 9.36 and 10.51 times that worker's one-second median.
They show extra work even with a periodic CPU clock. Managed download
totals for the entire hour exceeded the dedicated outbound by 41.73 MB
and 41.75 MB. There is no per-second breakdown of other traffic or GC
in the release workers, so neither can be identified as the cause.
In 83 and 81 of 720 five-second intervals, respectively, tun2socks
reported zero CPU despite delivery. Those low percentages are uncertain.
The three high intervals on 2025 with 8 MiB all verified 4,096 packets
and recorded combined cycles within 5% of the one-second median.

Median combined private memory between minutes 10–20 and 50–60
changed by −0.17, −0.21, −0.35 and −0.54 MiB in table order. These
samples show no sustained increase over the measured hour. A longer
leak cannot be excluded. CPU and delivery remain independent checks.

## Pilots on 20 December 2026

Each row covers 180 seconds and 737,280 sends. CPU percentages sum user
and kernel time across Xray and tun2socks, relative to one logical core.
The native manager, short-lived queries, test endpoints and UI are excluded.
The peak and nearest-rank p99 use one-second intervals. RSS is the sum
of both process working sets in MiB. The [acceptance criteria](performance-acceptance.md)
also require intact delivery.

| Timing | Server | Sink MiB | Missing | Mbit/s | Mean CPU | p99 | Peak | Peak RSS | Longest gap ms | Original verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Burst | 2022 | 2 | 0 | 41.943 | 1.42% | 9.29% | 12.50% | 68.93 | 113.8 | Pass |
| Burst | 2022 | 8 | 0 | 41.943 | 0.68% | 6.32% | 7.81% | 67.32 | 90.7 | Pass |
| Burst | 2025 | 2 | 2,280 | 41.813 | 4.45% | 15.62% | 17.20% | 74.55 | 149.6 | Loss and rate |
| Burst | 2025 | 8 | 80 | 41.938 | 1.52% | 10.99% | 11.02% | 73.49 | 171.3 | Loss |
| Paced | 2022 | 2 | 0 | 41.943 | 28.03% | 54.68% | 56.26% | 67.63 | 136.6 | CPU |
| Paced | 2022 | 8 | 0 | 41.943 | 16.71% | 32.83% | 35.92% | 66.86 | 93.3 | Pass |
| Paced | 2025 | 2 | 0 | 41.943 | 2.91% | 10.94% | 12.50% | 75.30 | 93.7 | Pass |
| Paced | 2025 | 8 | 0 | 41.943 | 77.68% | 136.00% | 140.67% | 72.16 | 165.4 | CPU |

The [first pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/50615504421)
at `686c873c` permitted a backlog of 32 groups, up to 256 datagrams, to be
sent together after a pause. The first missing IDs on Server 2025 were
26,874 and 320,630 respectively. The original JSON saved the count of
sampling intervals over the samples array. The summary survives, with
no per-second series or calibrated per-outbound packet counter for that
pilot. The location of its loss remains unknown.

The [second pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/50616922843)
at `91b1824b` spaced late groups by at least 1.302 ms. Each receiver
verified all 737,280 datagrams without duplicates, reordering or damage.
All four Wintun interface drop counters and host UDP error deltas were zero.
This changes the sender schedule. It does not repair or disprove the loss
under the original burst schedule.

The paced 2022 run with a 2 MiB sink had two one-second intervals at or
above 50%. The 2025 run with an 8 MiB sink had 165. The other 2025 runner
reported zero combined CPU time in 64 one-second intervals despite traffic.
All 1,440 individual worker CPU-time increments across the four runs
are multiples of 15.625 ms. The nominal group interval of 1.953125 ms is
exactly one eighth of that step. Sensitivity to timer phase is plausible,
as seen in a [prior controlled phase test](https://github.com/XIIIFOX/flutter_vless/blob/a3a96314b11f12f23253685225539417fae89c3f/doc/release/udp-attribution-and-xray.md#interpreting-windows-cpu).
The runners differ, so a
comparison between those percentages alone cannot attribute a CPU change
to the library, the host or the receiver capacity.

Both workflows passed the native build, proxy tests, Release Example build,
Wintun routing, DNS, protection, balancer and recovery jobs on both systems.
Both workflows failed overall because of the UDP rows above.

## Measurement controls

The `sweep` schedule retains the paced catch-up limit and moves group
deadlines smoothly by up to 0.9765625 ms in both directions. Each
second starts exactly on the original schedule. Adjacent target times
differ by 1.953125 ms ± 0.0076294 ms. To verify the shift, compare the
median of first send completions in each group with positive offsets
of at least 0.732421875 ms against the corresponding negative offsets,
after subtracting each group's original scheduled timestamp. An ideal
sweep produces a difference of 1.708984375 ms.

The program reads [process cycle counts](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryprocesscycletime)
independently of CPU time. Cycles per delivered datagram are a
cross-check. They are never converted into seconds or percentages.
The [UDP statistics](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getudpstatisticsex)
are host-wide. Wintun interface totals can include unrelated traffic.
An additional check calibrates the existing Xray `udp-origin` outbound
downlink counter with one full-size packet on the warmed association.
This yields aggregate counts before and after the counter. Locating
an individual missing ID or proving a particular socket overflow
requires further instrumentation.

## Fixed and swept timing on the same host

The [ABBA control](https://github.com/XIIIFOX/flutter_vless/actions/runs/50619691733)
at `6a4f62f1` alternated five-second blocks of fixed (A) and swept (B)
deadlines on the same worker pair. Each arm has 18 blocks per host.
The [phase windows](evidence/windows-ipv6-r2/phase-controls.csv) retain
all observations, including a 2025 B block outside the expected timing
tolerance. The [grouped results](evidence/windows-ipv6-r2/phases.csv)
use the actual time and verified packet count in each window.

| Server | Sink MiB | A / B mean CPU | A / B cycles per packet | Missing | Mbit/s | p99 / peak 1 s | Peak RSS MiB |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2022 | 2 | 0.69% / 7.71% | 118,199 / 117,726 | 195 | 41.932 | 17.19% / 20.32% | 68.94 |
| 2022 | 8 | 8.26% / 15.95% | 126,907 / 126,614 | 0 | 41.943 | 32.81% / 34.37% | 66.83 |
| 2025 | 2 | 2.64% / 30.07% | 178,711 / 178,870 | 1,637 | 41.850 | 54.68% / 65.63% | 71.82 |
| 2025 | 8 | 3.51% / 18.83% | 117,243 / 118,109 | 0 | 41.943 | 32.82% / 40.61% | 74.18 |

On each VM, cycles per verified datagram changed by less than 1%
between A and B. Reported CPU time changed by factors of 1.9 to 11.4.
This shows that the process time reading is sensitive to the test
cadence. Neither the highest nor the lowest result establishes true
scheduled time. Each protocol and rate check remains in force.

The calibrated Xray counter saw all 737,280 datagrams in each job.
Both 2 MiB jobs failed downstream of that boundary. On Server 2022 the
reader had verified 19,381 datagrams at 5.036 s before the first missing
ID 21,027. On Server 2025 the corresponding readings were 699,265 at
171.131 s and ID 700,909. The differences of 1,646 and 1,644 are close
to the test queue's nominal capacity of 1,638.4 payloads. These time
samples cannot establish instantaneous occupancy. The two 8 MiB hosts
delivered all their data. No Wintun interface error, interface drop or
increase in host UDP receive errors was recorded.

The dedicated reader in `377325ff` receives and verifies payloads on
another thread while the sampler records the maximum
[Winsock FIONREAD](https://learn.microsoft.com/en-us/windows/win32/winsock/winsock-ioctls#fionread)
value observed in each interval. Polling approximately every 10 ms can
miss a short peak. A saturated queue can report exactly the configured
byte ceiling even when it is not a multiple of the packet size. The
original serial reader remains available with `udp_reader=inline`.

The [dedicated-reader ABBA test](https://github.com/XIIIFOX/flutter_vless/actions/runs/50621660453)
verified **737,280 of 737,280 packets on each VM** at 41.94304 Mbit/s.
All four calibrated Xray counts match. No queue sample reached the
requested ceiling. The highest observed occupancy was 95.52% of 2 MiB.
The short trial shows little headroom on that host. These new runners
cannot identify the exact queue responsible for earlier missing packets.

| Server | Sink MiB | Max queue bytes | Mean CPU | p99 / peak 1 s | Peak RSS MiB | Longest gap ms | Original verdict |
|---|---:|---:|---:|---:|---:|---:|---|
| 2022 | 2 | 1,099,520 | 3.69% | 17.19% / 17.19% | 67.46 | 138.0 | Pass |
| 2022 | 8 | 1,387,520 | 4.52% | 18.75% / 20.31% | 66.89 | 74.1 | Pass |
| 2025 | 2 | 2,003,200 | 17.07% | 45.33% / 46.87% | 84.88 | 146.7 | Pass |
| 2025 | 8 | 1,820,160 | 39.99% | 84.38% / 85.94% | 71.84 | 152.6 | CPU |

On the 2025 8 MiB host all 62 intervals at or above 50% belonged to
the fixed arm. A averaged 56.11% at 137,966 cycles per verified packet.
B averaged 23.87% at 139,166 cycles per packet and peaked at 48.43%.
The timing check requires the expected shift within ±0.4 ms in at
least four seconds of a five-second block. It confirmed 34 of 36 blocks
on that host, 28 of 36 with the smaller sink and all 72 on 2022.
All blocks are retained. The very low 2022 CPU results include five-second
windows with zero recorded worker time despite progress. They cannot
establish CPU headroom. The reported failure on 2025 remains open.

## Protected worker recovery

The [TCP recovery test](../../tool/windows/runtime_soak.py) runs on
separate VMs. It verifies 900 one-MiB responses at five per second.
It then suspends one owned test worker at a time, requires a failed
transfer, checks Windows Filtering Platform protection while forwarding
is unavailable and verifies that both workers are replaced. Recovery
timings below run from the injected suspension to the first complete
one-MiB response. They include stall detection and restart.

| Run | Server | tun2socks ms | Xray ms | Verified after both restarts | Recovery job |
|---|---:|---:|---:|---:|---|
| [Original](https://github.com/XIIIFOX/flutter_vless/actions/runs/50618552718) | 2022 | 6,125 | 5,140 | 75 MiB | Pass |
| Original | 2025 | 6,016 | 9,234 | Not reached | Counter failed |
| [Repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/50619691733) | 2022 | 5,406 | 5,031 | 75 MiB | Pass |
| Repeat | 2025 | 5,812 | 5,140 | 75 MiB | Pass |
| [Final](https://github.com/XIIIFOX/flutter_vless/actions/runs/50625199931) | 2022 | 6,281 | 9,016 | 75 MiB | Pass |
| Final | 2025 | 5,156 | 5,031 | 75 MiB | Pass |

On the original 2025 VM the post-Xray response passed byte verification.
The first positive manager counter update was short of the full response.
The old test stopped there, before the 15-second continuation. It did
not retain the first counter value. The updated test waits within the
original five-second deadline for the full byte delta. It retains distinct
updates and makes no additional request. The regression test rejects a
one-byte deficit at the deadline. The [recovery ledger](evidence/windows-ipv6-r2/recovery.csv)
and [phase metrics](evidence/windows-ipv6-r2/recovery-windows.csv) retain
all attempts. The original failed counter assertion remains a failure.
The final 2025 run observed a zero initial download delta after each
restart and received complete counter updates within the same deadline.
The final 900 MiB loads averaged 41.932 and 41.940 Mbit/s over 180.047
and 180.015 s. The separate 15-second continuation averaged 41.90 and
41.94 Mbit/s, respectively. Recovery uses a 99% throughput floor and
requires every response intact. It does not qualify hourly UDP delivery.

## Evidence and reproduction

The [per-run table](evidence/windows-ipv6-r2/summary.csv) separates unsent
datagrams from missing sends. The [interval table](evidence/windows-ipv6-r2/windows.csv)
groups available samples into windows up to five minutes long. Counts at
a sampling boundary may lag the last receive during the drain. The
[receipts](evidence/windows-ipv6-r2/receipts.json) preserve the original
aggregate fields and SHA-256 digests of the source JSON files. Empty
measurements mean that the run lacked the corresponding instrumentation.
The [phase controls](evidence/windows-ipv6-r2/phase-controls.csv) contain
all five-second ABBA blocks and the exceptional hour blocks with an
unconfirmed shift or a CPU threshold crossing. No interval is excluded
from the totals. A zero worker counter despite active traffic remains
an accounting limitation. No CPU adjustment is applied.

Use the `windows-runtime.yml` workflow on a test branch, select
`validation=ipv6-udp`, `runtime_source=published` and `runner=both`.
Use `udp_seconds=180` for pilots. The original schedules remain available
as `udp_schedule=burst` and `udp_schedule=paced`. A separate
`udp_schedule=abba` control alternates the fixed and swept schedules in
five-second A/B/B/A blocks. Use `udp_reader=inline` for the older runs and
`udp_reader=threaded` for the dedicated reader. The hourly run uses
`udp_seconds=3600` and `udp_schedule=sweep`. No schedule changes the
packet budget. Select `recovery_transport=direct` for separate TCP recovery
jobs or `validation=wintun-recovery` to skip the UDP workload.
