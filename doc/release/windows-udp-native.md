# Windows IPv6 UDP under TCP pressure, 20–21 December 2026

**Release decision for commit [423a826d](https://github.com/XIIIFOX/flutter_vless/commit/423a826d) — mixed traffic failed on all four hosts.**
Xray 26.11.9-r2 and the helper with 16 MiB Wintun rings delivered
58,982,400 of 58,982,400 UDP datagrams across four steady hours.
When a second TCP stream sent 7.5 MB during a delayed TCP read,
three runs stopped early and the fourth lost 1.917% of its datagrams.
Keep this as a regression case for the next Core and helper pairing.
These measurements predate Xray 26.12.22.

## Mixed traffic with 16 MiB Wintun rings

The [mixed run](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717922884)
used the same 41.94304 Mbit/s UDP downlink as the steady control.
During each 180-second cycle, one TCP reader paused for 1,703, 1,766
and 2,100 ms on successive transfers. A second TCP connection downloaded
7,500,000 bytes during each pause. All four delivery jobs failed.
The two separate worker recovery jobs passed on
[Server 2022](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717922884/job/156509085679)
and [Server 2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717922884/job/156509085741).
Their [restart timings](evidence/windows-udp-native/recovery.csv)
measure recovery after an induced stall.

### Completed hour with packet loss

[Server 2022 / 8 MiB](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717922884/job/156509085737)
sent all 14,745,600 datagrams, verified 14,462,967 and missed 282,633.
No duplicates, corruptions, reordering or association changes were recorded.
The longest sender gap was 16.58 ms. The longest receiver gap was 1,669.62 ms.
See [metric definitions](#reading-the-hourly-tables) for the socket and CPU columns.

| Server / app MiB | Mean / p99 / peak CPU % | ≥50% | 5 s p99 / rolling peak % | Peak RSS MiB | Private MiB, early → late | Socket % | Gap ms | Mbit/s | Unsent / lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022 / 8 | 30.36 / 54.68 / 73.45 | 80 | 40.31 / 44.68 | 98.28 | 143.92 → 143.81 | 0.12 | 1669.62 | 41.13911 | 0 / 282633 |

Each of the [59 missing sequence ranges](evidence/windows-udp-native/lost_ranges.csv)
began 256–535 ms after a different [TCP burst](evidence/windows-udp-native/mixed.csv),
using the first missing ID divided by 4,096 to estimate its send time.
The first range covered IDs 255,421 through 261,175 inclusive.
The receiver verified all 450,000,000 TCP bytes across 60 bursts.
In 56 cases all bytes arrived before the slow reader resumed.
This timing points to contention during overlapping TCP transfers.
Earlier [instrumented trials](#how-a-slow-tcp-reader-interrupted-ipv6-udp)
observed allocation failures directly on smaller rings. This 16 MiB
run lacked packet-level ring tracing, so the exact drop location remains open.

### Three incomplete runs

| Server / app MiB | Recorded seconds | UDP verified | Completed TCP bursts | Mean / p99 / peak CPU % | ≥50% | Peak RSS MiB |
|---|---:|---:|---:|---:|---:|---:|
| [2022 / 2](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717922884/job/156509085764) | 296 | 1,181,488 | 5 | 9.04 / 28.12 / 34.37 | 0 | 97.77 |
| [2025 / 2](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717922884/job/156509085753) | 1,144 | 4,585,178 | 18 | 17.14 / 39.06 / 97.74 | 1 | 102.02 |
| [2025 / 8](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717922884/job/156509085735) | 476 | 1,895,464 | 8 | 13.51 / 31.24 / 65.61 | 1 | 104.63 |

These [partial measurements](evidence/windows-udp-native/partial_mixed.csv)
cover only [recorded intervals](evidence/windows-udp-native/partial_seconds.csv).
The service reported a silent periodic reply and began recovery in
each case. Server 2025 / 2 also saw a silent TCP open. The
[incomplete receipts](evidence/windows-udp-native/incomplete.csv)
lack final sender counters. Full-hour loss, throughput and memory
trends therefore remain unknown on those three hosts. The Server 2022
interruption occurred with a 34.37% peak. CPU alone cannot diagnose it.

## Steady traffic with 16 MiB Wintun rings

[Windows validation](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717929394)
passed all ten jobs. The four one-hour UDP streams retained one
association each and showed no loss, reordering, duplication or
corruption. [CI](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717928664)
and the [ordinary app checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717926200)
also passed on this revision.

| Server / app MiB | Mean / p99 / peak CPU % | ≥50% | 5 s p99 / rolling peak % | Peak RSS MiB | Private MiB, early → late | Socket % | Gap ms | Mbit/s | Unsent / lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022 / 2 | 16.42 / 32.81 / 45.33 | 0 | 23.75 / 26.56 | 84.56 | 142.19 → 142.32 | 0.49 | 16.06 | 41.94304 | 0 / 0 |
| 2022 / 8 | 14.08 / 31.25 / 40.61 | 0 | 21.25 / 25.62 | 83.58 | 142.71 → 143.01 | 0.12 | 13.95 | 41.94304 | 0 / 0 |
| 2025 / 2 | 24.15 / 45.30 / 95.37 | 12 | 33.44* / 40.27 | 89.70 | 143.97 → 143.36 | 0.98 | 67.24 | 41.94304 | 0 / 0 |
| 2025 / 8 | 26.85 / 46.88 / 140.59 | 15 | 36.25* / 51.57 | 89.29 | 143.22 → 142.92 | 0.12 | 71.06 | 41.94304 | 0 / 0 |

All one-second p99 values were below 50%. The two Server 2025
hosts recorded 27 intervals at or above 50%. At the 140.59% maximum
on the 8 MiB receiver, tun2socks accounted for 115.59% and Xray
24.99%. The interface recorded 64.79 MB beyond the measured UDP
stream in that interval. Counter scope prevents attribution of
that entire volume to one application. The same host reached
51.57% over a rolling five seconds. Sender phase was confirmed for
712 of 720 blocks there and 717 of 720 on the 2 MiB receiver.
The Server 2022 hosts recorded five and fifteen five-second windows
with zero reported tun2socks CPU time respectively. See the
[trial counters](evidence/windows-udp-native/summary.csv) and
[high intervals](evidence/windows-udp-native/events.csv).
The largest increase between early and late private-byte medians
was 0.30 MiB. This steady sample alone cannot exclude a leak.

Before reconsidering delivery, repeat both workloads with the exact
published Xray and staged helper, require four complete mixed hours
and review the [CPU and delivery criteria](performance-acceptance.md).

## Windows x64 packages tested at 423a826d

[PR 32](https://github.com/XIIIFOX/flutter_vless/pull/32) included the
tested [archive](../../lib/src/setup/windows/tun2socks-windows-amd64.zip)
and upstream notices in the dependency. The
[automatic Example setup](../../example/windows/CMakeLists.txt)
and [consumer setup](../../lib/src/setup/windows.dart) stage the same
verified executable. The helper SHA-256 is
`964c3899315147ee3cd653f426c898bf9beefce7888fbb328abb6d5a8c5d8330`.
The tests used the public Windows release 26.11.9-r2 with Wintun
0.14.1. The standalone older executable in the Example source tree
supplies a baseline for comparison. An app that supplies its own
complete runtime retains it. Proxy setup only needs the Core files.

[Commit 423a826d](https://github.com/XIIIFOX/flutter_vless/commit/423a826d)
was tested via the normal CMake configuration without manually placing
an Xray executable, copying the helper, or creating a custom marker.
Both independent builds exactly matched the archive and both members.
The [manifest](evidence/windows-udp-native/worker.json) pins inputs
and the [shipment record](evidence/windows-udp-native/shipment.json)
identifies the artifacts and jobs. The test compared all five binaries
and datasets in the installed bundle. It also checked the helper and
its license in both the staging folder and the installed app.

| Server | Rebuild and probe tests | Release Example | New consumer apps | Live worker checks |
|---|---|---|---|---|
| 2022 | [Passed](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717929394/job/156503286733) | [Passed](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717929394/job/156506095463) | [Passed](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717926200/job/156503277710) | 3 VPN, 2 proxy |
| 2025 | [Passed](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717929394/job/156503286887) | [Passed](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717929394/job/156506095522) | [Passed](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717926200/job/156503277984) | 3 VPN, 2 proxy |

The clean apps performed HTTPS and routing checks on the VMs. The
[child process hashes](evidence/windows-udp-native/consumer.csv)
are from those running applications. They cover the private Xray
copy and, for VPN mode, the expected tun2socks path. These are separate
from the Example build and the hourly native manager measurements.

The [local package rehearsal](evidence/windows-udp-native/setup-proof.json)
installed the candidate packages from a private loopback registry without
path overrides. Clean installation and upgrading from public 1.1.8+1
produced identical sets of eight managed files. The only changes from
that public install were Xray, tun2socks and its notices. A separate local
CLI test also migrated the 8 MiB test build. The setup command preserved
a modified runtime, and repeated runs were idempotent. This rehearsal
used unpublished Dart packages. See the [release plan](README.md)
for the current platform versions.

## What was measured

The [native Windows VPN manager](../../packages/flutter_vless_windows/windows/vpn_service.cpp)
started the actual workers under Windows Filtering Platform (WFP)
protection on disposable Windows Server x64 VMs. The marked reply
travelled from a controlled SOCKS endpoint over a local IPv4 underlay,
through the published [Xray r2](xray-windows-v26.11.9-r2.md), tun2socks,
gVisor and Wintun, to a connected IPv6 Winsock socket. A challenge to
`2001:db8:85::7` proved routing. The [test](../../tool/windows/release_ipv6_udp.py)
verified the endpoint, full payload, order, sequence and single SOCKS
association. It checked the live executable hashes and cleanup. This
isolates the Windows downlink. The measurements do not cover WAN
congestion, arbitrary packet sizes, Wi-Fi, or a full QUIC video client.

Each hour offers 4,096 × 1,280-byte payloads per second in groups of
eight, for 14,745,600 packets and 18,874,368,000 useful bytes (18,000 MiB).
A single missing packet, duplicate, corrupt byte, reordered packet,
unsent tail, association change, one-second gap or rate below 41.93 Mbit/s
fails delivery. Wintun rings were 8 MiB before `423a826d` and 16 MiB in that build.
**2 and 8 MiB in the tables are application socket capacities** on
separate hosts. The 1 MiB diagnostic ring is identified separately.

### Reading the hourly tables

* CPU is the sum of Xray and tun2socks user and kernel time per elapsed
  interval as a percentage of one logical CPU. The measurement client,
  test controller, system driver threads and Flutter UI are outside this sum.
  Mean, nearest-rank p99, peak and count at or above 50% use one-second
  intervals. The 5 s column shows the p99 of 720 non-overlapping intervals
  and the maximum of rolling five-second windows.
* An asterisk marks incomplete sender phase confirmation. All windows
  remain in the computation. Treat the 5 s p99 as unconfirmed in this case.
  The [release criteria](performance-acceptance.md) require a separate
  review of high events, time accounting, and each p99. The original
  workflow verdict covers one-second CPU and delivery. A green run
  alone does not clear a flagged result.
* Peak RSS sums simultaneous working sets. Early and late are median
  summed private bytes in minutes 10–20 and 50–60. These memory views
  overlap and must never be added together. This method cannot identify
  retained objects or attribute a step to Go GC. Socket fill is the
  highest sampled occupancy. Gap is the longest pause between verified
  datagrams. Unsent and sent-but-missing counts have separate columns
  in the [receipts](evidence/windows-udp-native/summary.csv).
* See the [earlier measurements](windows-release-ipv6-udp.md) for the
  152 unsent packets, 1,686 missing packets with a full client socket
  and peak CPU over 140% under the previous measuring client.

### What changed in the measuring client

* The old test charged the seven remaining writes of each eight-packet
  group on top of the minimum interval. The sender now measures the
  interval from the first completed write of one group to the first
  completed write of the next. It still stops at the original deadline.
  Catch-up is limited to 1.5 times the offered rate. A would-block error
  waits for writability. A successful write is never replayed. A
  [deterministic slow-write test](../../tool/windows/test_release_ipv6_udp.py)
  reproduces missed sends with the original accounting.
* The [receiver](../../tool/windows/udp_receiver.cpp) takes one datagram
  at a time from the original connected IPv6 socket. A reusable receive
  buffer, sequence bitmap and per-100 ms counters stay in memory. There
  is no second packet queue, batch of posted reads or larger socket in
  the new path. The Python sampler runs independently of the Winsock
  receive and full payload comparison. The [loopback test](../../tool/windows/test_native_udp_receiver.py)
  includes truncation, a zero-length packet, a bad nonce, a wrong tail,
  duplicates, reordering and cancellation.
* A receive-queue reading uses
  [FIONREAD](https://learn.microsoft.com/en-us/windows/win32/winsock/winsock-ioctls#fionread).
  Maxima are sampled approximately every 10 ms and can miss shorter bursts.
  Sender and receive histograms include two seconds for late arrivals.
  Time after the deadline never provides extra sending budget. Received
  bytes after the nominal duration increase the throughput denominator.
* Each second records both workers, the Wintun interface, existing
  managed counters and [host TCP statistics](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-gettcpstatisticsex).
  The CPU percentage sums aligned user and kernel times as a fraction
  of one logical processor. [Process cycles](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryprocesscycletime)
  give a separate check on unusual intervals. No conversion to seconds
  or division by host speed is applied.

The [offline replay](../../tool/windows/report_udp_events.py) compares
Wintun received bytes with 1,328 bytes per verified datagram (1,280
payload, 40 IPv6, 8 UDP). The residual can include other flows and
packets crossing sample boundaries. A queue draining in the next second
can cancel an earlier excess. Compare adjacent intervals, queue depth,
interface packets and TCP counters before drawing a conclusion.
The managed counter is asynchronous and measures payload at a different
boundary. Empty fields mean no fresh sample. No remote endpoint or
individual application is identified by these counters.

## Earlier checks with an 8 MiB Wintun ring

The [previous helper](evidence/windows-udp-native/worker-8m.json)
verified every packet in the first three four-host hours. A subsequent
[Server 2025 repeat](#the-server-2025-repeat-exposed-a-second-limit)
exposed a loss under concurrent traffic. Keep these measurements
separate from the 16 MiB build.

The 8 MiB [build jobs](evidence/windows-udp-native/shipment-8m.json),
[installed files](evidence/windows-udp-native/setup-proof-8m.json),
[running process hashes](evidence/windows-udp-native/consumer-8m.csv)
and [executable layout](evidence/windows-udp-native/image-layout-8m.json)
identify the earlier image.

### First combined build

[Windows validation](https://github.com/XIIIFOX/flutter_vless/actions/runs/50701055828)
passed all 12 jobs. [CI](https://github.com/XIIIFOX/flutter_vless/actions/runs/50701059616)
passed all 11 jobs. The [clean app test](https://github.com/XIIIFOX/flutter_vless/actions/runs/50701052246)
passed on both VMs. The [separate forced timeout test](https://github.com/XIIIFOX/flutter_vless/actions/runs/50701058914)
confirmed recovery with an intentionally smaller diagnostic ring.
All four runs used commit `decc3e62`.

Each row covers one hour at 41.94304 Mbit/s using a real Windows VPN
and 20 rounds of delayed reads on separate sockets. See
[metric definitions](#reading-the-hourly-tables). RSS is the sum of
the two worker working sets. The asterisk denotes unconfirmed sender
phase in a five-second measurement.

| Server / app MiB | Mean / p99 / peak CPU % | ≥50% | 5 s p99 / rolling peak % | Peak RSS MiB | Private MiB, early → late | Socket % | Gap ms | Mbit/s | Unsent / lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022 / 2 | 13.66 / 31.25 / 39.06 | 0 | 20.63 / 26.88 | 70.88 | 127.67 → 127.73 | 0.98 | 453.12 | 41.94304 | 0 / 0 |
| 2022 / 8 | 7.66 / 20.31 / 31.24 | 0 | 13.44 / 16.88 | 74.24 | 128.58 → 128.22 | 0.12 | 443.55 | 41.94304 | 0 / 0 |
| 2025 / 2 | 12.45 / 26.57 / 79.69 | 1 | 19.69 / 33.44 | 75.15 | 129.91 → 129.44 | 0.92 | 473.32 | 41.94304 | 0 / 0 |
| 2025 / 8 | 21.75 / 39.06 / 84.44 | 3 | 30.00* / 48.09 | 74.78 | 128.25 → 127.83 | 0.43 | 376.38 | 41.94304 | 0 / 0 |

Every hour verified all 18,000 MiB in order. There were no missing,
duplicate, corrupt, reordered or unsent packets, no change of SOCKS
association and no one-second interruption. The highest gap was
473.32 ms during a 2,100 ms TCP read delay. Minimum five-second rates
ranged from 41.45 to 41.94 Mbit/s. These brief dips are visible even
though each full hour averaged 41.94304 Mbit/s. Private bytes changed
by −0.47 to +0.06 MiB after warm-up. The
[static memory increase](#memory-cost-of-the-new-windows-executable)
merits separate attention.

### Did pressure reach the application?

The [independent socket test](../../tool/windows/udp_side_flow.py) issued
120 TCP and 120 UDP exchanges on each VM. It delayed reads by 0, 250,
1,703, 1,766, 2,100 and 0 ms for each protocol in every round. All 960
replies were verified. Each TCP response carried 31 bytes, and each
UDP response 43. This exercises cross-flow contention with slow
consumers. It differs from the ten-connections-per-second TCP churn
workload on other platforms.

| Server / app MiB | TCP / UDP replies | TCP / UDP windows above 100 packets | Max. increase, TCP / UDP | Largest difference at +1 s |
|---|---:|---:|---:|---:|
| 2022 / 2 | 120 / 120 | 27 / 0 | 1832 / 8 | 8 |
| 2022 / 8 | 120 / 120 | 27 / 0 | 1799 / 8 | 8 |
| 2025 / 2 | 120 / 120 | 26 / 0 | 1824 / 8 | 8 |
| 2025 / 8 | 120 / 120 | 25 / 0 | 1448 / 8 | 8 |

A window counts when the observed difference between sent and verified
increases by **more than 100** above its starting value. This descriptive
threshold is not a pass criterion. The [per-reply series](evidence/windows-udp-native/slow_peer.csv)
uses a 100 ms grid and records both adjacent readings around the start
of each read. A grid maximum is a lower bound on the true maximum.
The difference includes in-flight packets and earlier loss. One second
after the first grid point at or after the read, the difference was
at most eight packets. We cannot infer the exact occupancy of a driver
queue from these readings. The ordinary worker has no diagnostic hooks.

### All four high intervals in the combined pressure hour

| Server / app MiB | End s | Width s | CPU % | tun2socks / Xray % | Host TCP4 in | Extra Wintun MB | Verified |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2025 / 2 | 307 | 1.0000 | 79.69 | 73.44 / 6.25 | 60,329 | 71.37 | 4,096 |
| 2025 / 8 | 203 | 0.9998 | 50.01 | 25.00 / 25.00 | 148 | 0.01 | 4,096 |
| 2025 / 8 | 401 | 0.9998 | 59.39 | 45.32 / 14.07 | 20,346 | 24.55 | 4,096 |
| 2025 / 8 | 402 | 1.0362 | 84.44 | 66.35 / 18.09 | 33,845 | 43.63 | 4,248 |

Three intervals had substantial additional TCP and Wintun activity.
After the 79.69% interval the next second used 24.99%. After the 84.44%
peak it used 32.41%. The 4,248 / 3,944 packet split followed a longer
then a shorter sample. The 50.01% interval at second 203 had normal
traffic, and tun2socks cycles were 0.96 times the median. Its cause is
unresolved. We cannot assign it to the runner or to GC. No independent
fixed-work CPU task or Go heap profiler ran inside this release worker.
See [each event and its neighbors](evidence/windows-udp-native/events.csv).

On 2022 the tun2socks CPU-time counter recorded no advance in 10 and
83 five-second intervals respectively, despite measurable cycles.
Read the 2022 averages with caution. On 2025 / 8, 718 of 720 five-second
windows met the sender phase check. The two [flagged windows](evidence/windows-udp-native/phase_flags.csv)
at 710 s and 775 s used 17.50% and 24.36%. A conservative
[sensitivity check](evidence/windows-udp-native/phase_bounds.csv)
puts every off-phase value above all measured ones and recomputes
nearest-rank p99. The resulting bound is 30.003% rounding up.
It cannot turn the unconfirmed result into a pass.

### The Server 2025 repeat exposed a second limit

[Run 50709177832](https://github.com/XIIIFOX/flutter_vless/actions/runs/50709177832)
repeated both hours to check phase timing. Both senders confirmed all
720 five-second blocks. With the **8 MiB Wintun ring** of `decc3e62`,
one host missed 5,984 datagrams and the other delivered everything.

| Server / app MiB | Mean / p99 / peak CPU % | ≥50% | 5 s p99 / rolling peak % | Peak RSS MiB | Private MiB, early → late | Socket % | Gap ms | Mbit/s | Unsent / lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2025 / 2 | 12.01 / 26.57 / 65.63 | 1 | 18.12 / 24.38 | 76.59 | 129.53 → 128.82 | 0.79 | 1462.28 | 41.92602 | 0 / 5984 |
| 2025 / 8 | 18.34 / 35.95 / 46.86 | 0 | 26.25 / 29.69 | 74.77 | 128.35 → 128.37 | 0.21 | 365.56 | 41.94304 | 0 / 0 |

On the 2 MiB receiver, all 14,745,600 datagrams were sent. IDs 1,835,416
through 1,841,399 inclusive were missing. The sender's maximum pause
was 19.76 ms, compared with a 1,462.28 ms pause at the receiver.
The application socket peaked at 0.79% sampled fill. In the 448–449 s
interval, 400 measured datagrams arrived. Interface counters showed
an additional 5,724 packets and 7,964,266 bytes. The workers used 14.06%
CPU. The 65.63% peak occurred later, at 451–452 s with another 63.07 MB
of traffic, while all 4,096 expected datagrams arrived.

The 31-byte TCP response started at 448.029 s. UDP progress stopped
at 448.099 s and resumed at 449.561 s, **241 ms before** the scheduled
slow read. Windows can release storage before the application reads.
The interface counters cover the whole adapter. They cannot identify
the other transfer or prove where this uninstrumented trial lost data.
The timing fits a finite shared ring. Allowing 4–7 bytes of header
and alignment per record, the other traffic would leave room for
roughly 288–301 more 1,332-byte records, or about 70 ms. That motivated
a controlled simultaneous download instead of changing the timeout.

### Controlled reproduction on the earlier 8 MiB helper

The [180-second test](https://github.com/XIIIFOX/flutter_vless/actions/runs/50717568873)
introduced a second TCP stream to a fast reader, while keeping the
independent small reply unread in the first stream. All four hosts failed.
On three, a periodic check received no traffic, the service reported
unavailable forwarding, and the original SOCKS control closed. WFP
protection stayed in force during recovery. The assay requires the same
association, so it stopped. These partial counts are observed arrivals,
not estimates of permanent loss.

| Server / app MiB | Last sample | UDP verified | Result |
|---|---:|---:|---|
| 2022 / 2 | 90 s | 356,880 | Control lost after the second burst began |
| 2022 / 8 | 64 s | 255,768 | Control lost during the first episode |
| 2025 / 2 | 90 s | 357,056 | Control lost after the second burst began |
| 2025 / 8 | 180 s | 718,872 | 18,408 sent and missing, longest gap 1,695.72 ms |

On 2025 / 8 the initial missing IDs occurred at nominal times 62.125,
88.107 and 114.109 s, all within 0.1 s of the small TCP response.
The three gaps lost 6,640, 6,944 and 4,824 datagrams respectively.
All 22,500,000 TCP bytes arrived intact. Mean / p99 / peak CPU was
19.11 / 40.63 / 42.19%. Low CPU alone could not detect this failure.
See the [incomplete trials](evidence/windows-udp-native/incomplete.csv),
[their second-by-second measurements](evidence/windows-udp-native/partial_seconds.csv)
and [sequence ranges](evidence/windows-udp-native/lost_ranges.csv).

### Steady hour with the same tun2socks.exe

The [ordinary traffic test](https://github.com/XIIIFOX/flutter_vless/actions/runs/50693412168)
used the same helper and the earlier manager on four VMs without
slow-peer injection. All sent datagrams arrived. This is separate
from the pressure repeat on the combined build.

| Server / app MiB | Mean / p99 / peak CPU % | ≥50% | 5 s p99 / rolling peak % | Peak RSS MiB | Private MiB, early → late | Socket % | Gap ms | Mbit/s | Unsent / lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022 / 2 | 7.62 / 20.32 / 32.82 | 0 | 12.50 / 17.50 | 68.54 | 126.38 → 126.52 | 0.49 | 16.24 | 41.94304 | 0 / 0 |
| 2022 / 8 | 23.63 / 43.76 / 56.27 | 5 | 34.06 / 39.69 | 68.71 | 127.14 → 127.27 | 0.17 | 16.77 | 41.94304 | 0 / 0 |
| 2025 / 2 | 25.80 / 45.32 / 98.14 | 9 | 35.00* / 50.32 | 72.21 | 127.54 → 126.87 | 0.49 | 55.21 | 41.94304 | 0 / 0 |
| 2025 / 8 | 16.34 / 32.82 / 107.81 | 1 | 24.06 / 37.50 | 74.11 | 128.13 → 127.47 | 0.12 | 291.14 | 41.94304 | 0 / 0 |

On 2025 / 8 a 291.14 ms gap ended at 504.407 s. The Wintun counters
showed 11 additional packets and 629 bytes beyond the measured flow.
The same residual had accompanied the earlier loss of 513 packets on
2022 / 8. The [100 ms windows](evidence/windows-udp-native/gap_windows.csv)
show two different outcomes. On the published worker, the cumulative
difference between sent and verified remained at 513. Here it reached
1,160, then fell to zero as 1,568 packets arrived in the next 100 ms.
All 4,096 arrived during that second. This timing and byte-count match
supports the same mechanism. It cannot prove the identity of the
other flow or exclude scheduling delay without a kernel trace.

| Server / socket | Time from start | Sent | Received | Cumulative difference |
|---|---:|---:|---:|---:|
| Published 2022 / 8 | 503.5–503.6 s | 416 | 55 | 361 |
| Published 2022 / 8 | 503.6–503.7 s | 408 | 256 | 513 |
| Published 2022 / 8 | 503.7–503.8 s | 408 | 408 | 513 |
| Guard 2025 / 8 | 504.1–504.2 s | 408 | 72 | 336 |
| Guard 2025 / 8 | 504.2–504.3 s | 409 | 0 | 745 |
| Guard 2025 / 8 | 504.3–504.4 s | 415 | 0 | 1,160 |
| Guard 2025 / 8 | 504.4–504.5 s | 408 | 1,568 | 0 |

The 107.81% peak occurred at 469 s with 57,520 IPv4 TCP segments,
70.09 MB of additional Wintun input and 10.63 times the median
tun2socks cycles. The following second used 14.06%. Both intervals
delivered 4,096 packets. On 2025 / 2 the rolling five-second maximum
was 50.32%. The consecutive 62.50% and 98.14% samples coincided with
20,599 and 32,638 TCP segments, then CPU returned to 28.21%.
Seven phase windows missed tolerance on this host. The five 2022 / 8
high samples lacked a large TCP burst. On 2022 / 2 there were 79 whole
five-second periods with no recorded tun2socks CPU time, and on 2022 / 8
there was one. CPU still merits review despite complete delivery.

### Memory cost of the new Windows executable

Private bytes increase by about 32 MiB at startup. This is a real
[commit cost on Windows](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-process_memory_counters_ex). The resident working set does not show the
same increase. In the [second prototype hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/50690429846)
the median of 240 one-minute endpoints per image showed tun2socks
private bytes of 69.40 MiB vs 36.93 MiB in the published control.
Median worker RSS was 19.72 vs 19.13 MiB. The Xray private medians
were 57.64 vs 57.91 MiB. Compare each worker in the [minute series](evidence/windows-udp-native/minutes.csv).

The [image comparison](evidence/windows-udp-native/image-layout.json)
isolates a static cost. For the `.data` section the difference between
[VirtualSize and SizeOfRawData](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format#section-table-section-headers)
increased from 323,968 to 33,915,920 bytes. The zero-filled tail grew by
32.04 MiB. Both an unmodified v2.6.0 build and the overlay built with Go
1.27.5 contain an identical 33,554,432-byte BSS symbol,
`crypto/internal/fips140/drbg.memory`. [Go documents the 32 MiB BSS allocation](https://go.dev/doc/security/fips140)
for this [static buffer](https://github.com/golang/go/blob/go1.27.5/src/crypto/internal/fips140/drbg/entropy_fips140.go)
with a [fixed size](https://github.com/golang/go/blob/go1.27.5/src/crypto/internal/entropy/v1.0.0/entropy.go#L25)
in the runtime distribution. We confirmed the sizes in the Go 1.27.5 sources and
executables. The presence of this symbol does not establish that FIPS
mode is active. No security setting was changed.

To repeat the symbol comparison in the [producer workspace](../../third_party/tun2socks-windows/pressure.py),
compile the pinned vendor tree for windows/amd64 with and without
`-overlay=../guard.json`. Keep `-mod=vendor -trimpath -buildvcs=false`
and use `-ldflags=-buildid=` for these symbol-bearing copies. Inspect
each with `go tool nm -size -sort size`. Compare the stripped delivery
images separately with the section headers from `dumpbin /headers`.
The static buffer accounts for most of the starting difference. It
does not explain changes during a session. Neither the observation
period nor these OS counters can rule out all longer-term leaks.

### First pressure hour with the 8 MiB helper

The [independent build](https://github.com/XIIIFOX/flutter_vless/actions/runs/50693408422)
preceded the change to periodic TCP checks. The ZIP, notices and live
tun2socks hashes on both OS versions match the subsequent managed
package. The Example build in this run used custom staging. All 960
separate replies and all 58,982,400 regular datagrams arrived.

| Server / app MiB | Mean / p99 / peak CPU % | ≥50% | 5 s p99 / rolling peak % | Peak RSS MiB | Private MiB, early → late | Socket % | Gap ms | Mbit/s | Unsent / lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022 / 2 | 8.04 / 20.32 / 31.25 | 0 | 14.37 / 21.25 | 71.08 | 128.32 → 128.75 | 0.98 | 469.25 | 41.94304 | 0 / 0 |
| 2022 / 8 | 7.53 / 20.31 / 28.13 | 0 | 12.81 / 15.31 | 70.12 | 128.57 → 128.54 | 0.12 | 378.88 | 41.94304 | 0 / 0 |
| 2025 / 2 | 17.50 / 32.82 / 45.32 | 0 | 24.06* / 30.31 | 74.93 | 128.51 → 128.66 | 0.49 | 421.68 | 41.94304 | 0 / 0 |
| 2025 / 8 | 20.88 / 37.50 / 100.00 | 1 | 28.44* / 38.13 | 75.09 | 129.19 → 128.44 | 0.46 | 467.65 | 41.94304 | 0 / 0 |

| Server / app MiB | TCP / UDP replies | TCP / UDP windows above 100 packets | Max. increase, TCP / UDP | Largest difference at +1 s |
|---|---:|---:|---:|---:|
| 2022 / 2 | 120 / 120 | 21 / 0 | 1783 / 8 | 8 |
| 2022 / 8 | 120 / 120 | 25 / 0 | 1415 / 8 | 8 |
| 2025 / 2 | 120 / 120 | 24 / 0 | 1447 / 8 | 8 |
| 2025 / 8 | 120 / 120 | 19 / 0 | 1839 / 8 | 8 |

On 2025 / 8 the second ending at 406 s reached 100.005% before rounding.
49,256 IPv4 TCP segments coincided with 62.28 MB of additional Wintun
input and 8.94 times the median tun2socks cycles. The helper used
78.13% and Xray 21.88%. In the following second the sum fell to 21.87%.
All 4,096 datagrams arrived in each second. The host counters cannot
identify the other transfer. Two phase blocks on each 2025 host fell
outside the tolerance. On 2022 the recorded tun2socks CPU time was zero
in 59 and 61 five-second windows despite non-zero cycles. The low absolute
CPU levels on these two VMs are not reliable savings estimates.

### Second prototype under steady traffic

| Server / app MiB | Mean / p99 / peak CPU % | ≥50% | 5 s p99 / rolling peak % | Peak RSS MiB | Private MiB, early → late | Socket % | Gap ms | Mbit/s | Unsent / lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022 / 2 | 24.97 / 45.30 / 54.70 | 7 | 34.37 / 38.44 | 69.59 | 127.02 → 126.86 | 0.49 | 17.16 | 41.94304 | 0 / 0 |
| 2022 / 8 | 15.78 / 32.81 / 48.44 | 0 | 23.13* / 28.13 | 70.10 | 126.81 → 126.91 | 0.12 | 98.20 | 41.94304 | 0 / 0 |
| 2025 / 2 | 13.21 / 29.69 / 95.34 | 2 | 22.81* / 35.32 | 73.68 | 127.14 → 126.84 | 0.98 | 30.94 | 41.94304 | 0 / 0 |
| 2025 / 8 | 12.11 / 26.57 / 60.10 | 1 | 19.38* / 24.93 | 81.66 | 127.42 → 127.18 | 0.12 | 119.00 | 41.94304 | 0 / 0 |

The second prototype delivered all datagrams. The two high 2025 peaks
coincided with 59,400 and 58,011 host TCP segments, and 71.89 and 71.48 MB
of additional Wintun traffic respectively. The 2022 / 8 run included
eleven five-second intervals with no measured tun2socks CPU time.

## When a periodic TCP check can interrupt forwarding

The [first deadline test](https://github.com/XIIIFOX/flutter_vless/actions/runs/50693897118)
used an **instrumented 1 MiB ring** to exceed the retry deadline. It
delayed a TCP read by 950 ms at 50 and 110 seconds. A separate
950 ms UDP hold served as a control. Three 500 ms TCP delays tested
successful retry. Missing IDs are expected in this negative control.
The original UDP verdict remains failed even when the subsequent
[recovery checks](../../tool/windows/trace_udp_path.py) pass.

* Server 2022 reported two timeouts after 650.205 and 650.314 ms.
  Each of the 6,243 missing IDs matched an allocation refusal. The
  original association then carried 41.94304 Mbit/s in the last 30 s.
* On Server 2025 the writer recorded 6,267 marked allocation refusals
  and four additional refusals during the second incident. After the
  pause, the receiver verified 4,096 packets between seconds 111 and
  112. Both worker PIDs were still present. The service then reported
  unavailable forwarding, retained WFP protection and closed the SOCKS
  control channel during recovery. The [incomplete trial](evidence/windows-udp-native/incomplete.csv)
  lacks a final receiver ledger. Its allocation refusals cannot be
  counted as confirmed end-to-end losses.

In the old [monitor](https://github.com/XIIIFOX/flutter_vless/blob/7b255394/packages/flutter_vless_windows/windows/vpn_service.cpp#L410-L440)
one missing check could trigger this restart. The logs do not identify
the missing TCP segment or prove the point where this check failed.
The [controlled tests](../../tool/test_windows_packet_probe_budget.py)
reproduced a specific failure by keeping the first connection pending
while allowing a fresh one. They exercise the actual periodic check
and client code with an injected clock and socket boundary.

The [open-only repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/50695890762)
caught another control loss at 112 s on Server 2022. The open retry
did not fire. Its last sample contained 452,462 verified packets. The
worker recorded 6,290 marked allocation failures. Server 2025 completed,
with 6,299 marked losses followed by successful recovery. The simulation
then reproduced another case where TCP opened, the complete challenge
was sent, and no response byte arrived. The open-only code failed both
new silence controls. All 43 checks passed after the following change.

The [new check](../../packages/flutter_vless_windows/windows/packet_path_probe.cpp)
allows one fresh IPv4 TCP socket after 1,250 ms of silence during a
periodic open or while waiting for the very first reply byte. It retains the original 2,250 ms deadline for both attempts
and the entire challenge. [Winsock select](https://learn.microsoft.com/en-us/windows/win32/api/winsock2/nf-winsock2-select)
reports failed nonblocking opens in the exception set. Explicit errors
fail immediately. No timeout restarts a partial challenge. A wrong
response, an address or interface change, loss of a worker or WFP
protection, or a stop request cannot authorize the retry. Startup
continues to require its original checks. A silent second attempt
still triggers protected recovery. This code never replays user data.

Both hosts [completed the next test](https://github.com/XIIIFOX/flutter_vless/actions/runs/50697056239)
with the original SOCKS association and a verified 41.94304 Mbit/s
tail. Neither logged the new retry. In the [repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/50698149694)
both associations also survived. Server 2025 left 168 unsent with
a 50.07 ms maximum sender gap. The tail reached only 41.88297 Mbit/s.
The check failed. The 6,307 missing **sent** IDs matched the controlled
overflow ranges. This remains a separate failure from the unsent tail.

The [probe ledger](evidence/windows-udp-native/health.csv) counts
reopens during connect and while awaiting the first reply. It preserves
incomplete probes, deliberate losses and sender failures. The
[deadline log](evidence/windows-udp-native/deadline.csv) includes
wait times and rearming checks. A successful recovery requires a
later successful retry, matching ranges, complete timing, a surviving
association, a clean tail and cleanup in addition to the timeouts.

In the [final diagnostic](https://github.com/XIIIFOX/flutter_vless/actions/runs/50701058914)
the deliberate 1 MiB overflow caused 6,260 marked losses on 2022 and
6,251 on 2025. All missing IDs matched the expected allocation refusals.
Neither trial changed association. The largest gaps were 766.56 and
768.41 ms. Both reached 41.94304 Mbit/s over the last 30 s. The natural
timing again did not fire the periodic retry. This result proves
recovery in the tested scenarios without establishing which packet
was lost during the earlier restarts.

A [separate Windows loopback check](../../packages/flutter_vless_windows/windows/native_runtime_test.cpp)
held the local responder busy while a socket opened successfully.
Both OS versions observed exactly one retry before the first byte
and verified the complete response under the original deadline.
The controlled suite now also tests Stop during close. All 44 cases
and the real loopback test passed on both hosts.

### Genuine worker failures

A separate VM per OS deliberately suspended the owned tun2socks and
Xray processes in turn. The test checked both running image hashes at
startup and after each replacement, required WFP protection through
recovery, then verified byte integrity and teardown. No owned workers
or WFP filters remained. These [interruption results](evidence/windows-udp-native/recovery.csv)
are outside continuous UDP timing.

| Server | First verified MiB after tun2socks stall | After Xray stall | After both restarts |
|---|---:|---:|---:|
| [2022](https://github.com/XIIIFOX/flutter_vless/actions/runs/50701055828/job/156452296974) | 5.297 s | 5.031 s | 41.94 Mbit/s |
| [2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/50701055828/job/156452297075) | 5.969 s | 5.125 s | 41.94 Mbit/s |

## The 12-minute repeat caught a second failure

The [native-reader pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/50682506382)
on the published images sent all 2,949,120 datagrams in each trial. The
calibrated Xray downlink counter matched the sender in all four. That
counter records the origin read. It does not confirm delivery to the
SOCKS reader or the application.

| Server / app socket MiB | Mean / p99 / peak CPU % | Peak RSS MiB | Peak socket fill % | Longest gap ms | Missing |
|---|---:|---:|---:|---:|---:|
| 2022 / 2 | 8.14 / 23.43 / 34.36 | 67.40 | 0.49 | 8.18 | 0 |
| 2022 / 8 | 7.83 / 23.43 / 27.31 | 67.63 | 0.12 | 170.53 | 680 |
| 2025 / 2 | 18.89 / 40.63 / 64.08 | 73.29 | 0.49 | 229.46 | 936 |
| 2025 / 8 | 12.90 / 26.56 / 31.25 | 71.71 | 0.12 | 22.69 | 0 |

* The missing ranges were [2,089,728, 2,090,408) and
  [2,094,536, 2,095,472), starting about 510.19 and 511.36 seconds
  after the first scheduled group. Both Wintun receive totals were
  short in the same interval. The residual after subtracting delivered
  IPv6 packets was 11 packets and 629 bytes in each case. Two nominal
  health checks account for 10 packets and 558 bytes. There were no
  interface discards or full application-queue samples.
* On Server 2025, the peak CPU interval ended at 471 seconds. All 4,096
  scheduled datagrams arrived in that interval. Host IPv4 TCP input was
  34,780 segments against a median of 111. Wintun received approximately
  42.78 MB beyond the test traffic. The CPU peak preceded the packet
  loss by about 40 seconds.

### Cost of the SOCKS read

The [paired test](https://github.com/XIIIFOX/flutter_vless/actions/runs/50683495024)
used the same host, Go 1.23.1 and upstream v2.6.0 sources for both arms.
The order was original, bounded read, bounded read, original, with four
independent VPN sessions of 180 seconds per host. The
[reader change](../../third_party/tun2socks-windows/README.md) removes
an unnecessary copy of 64,233 bytes per datagram.

| Server | Original / bounded read ns per call | Original / bounded tun2socks cycles per nominal packet | Original / bounded combined mean CPU % |
|---|---:|---:|---:|
| 2022 | 595.00 / 57.51 | 40,984 / 37,355 | 6.63 / 6.46 |
| 2025 | 722.75 / 81.43 | 63,869 / 58,937 | 19.05 / 19.06 |

The first column is a [microbenchmark](evidence/windows-udp-native/microbench.csv).
Each cycles figure averages the two session medians divided by 4,096.
The cycle reductions were 8.85% and 7.72%. The combined CPU means varied
little. Zero-tick samples and background work limit the precision of small
differences. Every sent packet arrived. Server 2022 session 3 missed its
last eight sends. This remains a failed trial. An initial timer correction covered the last eight groups. V3
uses a bounded 300 µs clock check in the final half second or when at least
one group behind. The original deadline and catch-up limit remain in force.

In Server 2025 session 2, a 93.73% interval coincided with 39,601 IPv4 TCP
segments and 48.10 MB of additional Wintun traffic. Such peaks cost real
CPU. Comparing CPU alone across hosts obscures the difference in work.

### Recovery and startup

The [published-worker recovery tests](https://github.com/XIIIFOX/flutter_vless/actions/runs/50685002647)
deliberately stalled each worker with traffic protection enabled.
The first verified MiB after the tun2socks and Xray interruptions took
5.375 and 4.937 seconds on 2022, and 5.312 and 5.906 seconds on 2025.
All four recovered to 41.94 Mbit/s. These are separate fault tests.
[Recovery measurements](evidence/windows-udp-native/recovery.csv) are
excluded from ordinary UDP gap and CPU statistics.

An [independent 2022 routing job](https://github.com/XIIIFOX/flutter_vless/actions/runs/50685002647/job/156400884103)
saw an early Xray exit during reverse startup. The log does not establish
the cause. The fixture now reserves its loopback ports together through
configuration and releases them immediately before launch. The
[repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/50686618317/job/156406005144)
passed. A separate native regression test holds a private runtime file
open for 50 ms during teardown. The manager retries transient sharing
failures within 300 ms while retaining its protected directory handle.

## Hourly controls before the Wintun fix

### Published tun2socks

[Four hours across four hosts](https://github.com/XIIIFOX/flutter_vless/actions/runs/50685002647)
reproduced loss with ample headroom in the final socket. On 2022 / 8,
513 consecutive IDs `[2062391,2062904)` disappeared around 503.5 s.
The same second included 11 extra packets and 629 bytes at the Wintun
receive boundary after subtracting delivered UDP. The largest CPU value
came much later, at 1,982 s. On 2025 / 2 the 98.01% sample coincided with
56,917 TCP segments and 70.26 MB of other Wintun traffic. Three of the
720 phase checks missed tolerance. On 2022 / 2 the tun2socks process
recorded zero CPU time in 49 separate five-second intervals. The low
average on that machine cannot serve as a speedup baseline.

| Server / app MiB | Mean / p99 / peak CPU % | ≥50% | 5 s p99 / rolling peak % | Peak RSS MiB | Private MiB, early → late | Socket % | Gap ms | Mbit/s | Unsent / lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022 / 2 | 6.85 / 18.74 / 26.55 | 0 | 11.87 / 14.06 | 68.88 | 94.32 → 94.32 | 0.49 | 16.29 | 41.94304 | 0 / 0 |
| 2022 / 8 | 26.04 / 46.89 / 57.83 | 17 | 36.25 / 41.88 | 67.55 | 95.23 → 95.20 | 0.17 | 130.02 | 41.94158 | 0 / 513 |
| 2025 / 2 | 18.36 / 40.63 / 98.01 | 4 | 27.50* / 39.69 | 72.42 | 95.26 → 94.87 | 0.49 | 47.56 | 41.94304 | 0 / 0 |
| 2025 / 8 | 12.46 / 26.55 / 34.39 | 0 | 18.12 / 21.87 | 72.08 | 95.16 → 95.01 | 0.37 | 35.37 | 41.94304 | 0 / 0 |

### Bounded SOCKS read alone

[Four more hours](https://github.com/XIIIFOX/flutter_vless/actions/runs/50684877012)
delivered all 58,982,400 datagrams. On 2025 / 2 a 1.048 s interval
reached 116.31%, including 105.87% tun2socks and 10.44% Xray.
There were 41,229 IPv4 TCP segments, 52.35 MB of other Wintun traffic
and 7.41 times the median tun2socks cycles. The interval accounted for
4,296 verified datagrams. The next interval recorded 27.89% and 3,896.
The rolling maximum crossed 50% and nine phase blocks missed tolerance.
On 2022, the largest samples occurred without a comparable cycle or
traffic increase. Their cause remains uncertain. The paired test above
is the controlled comparison for the reader change.

| Server / app MiB | Mean / p99 / peak CPU % | ≥50% | 5 s p99 / rolling peak % | Peak RSS MiB | Private MiB, early → late | Socket % | Gap ms | Mbit/s | Unsent / lost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022 / 2 | 25.43 / 45.31 / 57.81 | 11 | 33.75 / 38.75 | 67.42 | 94.04 → 93.94 | 0.49 | 16.04 | 41.94304 | 0 / 0 |
| 2022 / 8 | 21.59 / 39.07 / 56.24 | 3 | 30.31 / 36.25 | 69.18 | 94.74 → 94.82 | 0.12 | 16.47 | 41.94304 | 0 / 0 |
| 2025 / 2 | 25.95 / 45.30 / 116.31 | 4 | 35.31* / 50.95 | 72.33 | 95.15 → 94.88 | 0.49 | 48.62 | 41.94304 | 0 / 0 |
| 2025 / 8 | 11.75 / 25.01 / 40.63 | 0 | 17.50 / 21.25 | 75.49 | 94.97 → 94.97 | 0.12 | 28.08 | 41.94304 | 0 / 0 |

## How a slow TCP reader interrupted IPv6 UDP

The [12-minute control](https://github.com/XIIIFOX/flutter_vless/actions/runs/50686618317)
used instrumented workers on Windows Server 2022 and 2025. On each OS
we tested the standard 8 MiB Wintun ring and a diagnostic 1 MiB ring with
a 2 MiB application socket. All four trials delivered IDs `[0,2949120)`
at 41.94304 Mbit/s. Each [forwarding counter](evidence/windows-udp-native/boundaries.csv)
from SOCKS read through Wintun submission reached 2,949,120, with zero
allocation overflows.

The [180-second experiment](https://github.com/XIIIFOX/flutter_vless/actions/runs/50687169320)
delayed reads on an [independent IPv4 socket](../../tool/windows/udp_side_flow.py).
Only delayed TCP reads reproduced the loss. On the standard ring, both
servers lost packets during the [1,703 and 1,766 ms delays](evidence/windows-udp-native/slow_peer.csv).
Only Server 2025 also lost packets during the 2,100 ms delay.
In each completed trial,
all 737,280 marked datagrams reached the Wintun writer. Every missing ID
matched a failed allocation. Every submitted datagram arrived intact
and in order. **All three completed trials failed delivery.**

| Server | Ring MiB | Submitted and verified | Marked overflows | [Missing IDs](evidence/windows-udp-native/lost_ranges.csv), end exclusive |
|---|---:|---:|---:|---|
| 2022 | 8 | 735,698 | 1,582 | `[260337,260952)` `[366881,367848)` |
| 2025 | 8 | 734,517 | 2,763 | `[260357,261088)` `[366840,367832)` `[473344,474384)` |
| 2022 | 1 | 722,946 | 14,334 | `[148274,148544)` `[254786,260992)` `[361299,364712)` `[467827,472272)` |

The [incomplete Server 2025 trial](evidence/windows-udp-native/incomplete.csv)
with 1 MiB recorded 263,936 marked writes, 257,470 submissions and 6,466
overflows at `[148363,148600)` and `[254811,261040)`. The final receiver
ledger is unavailable. These are worker observations only. Including
unmarked traffic, the 1 MiB runs recorded 14,342 allocation refusals
on Server 2022 and 6,471 on Server 2025.

[Wintun 0.14.1](https://github.com/WireGuard/wintun/blob/0.14.1/driver/wintun.c#L349-L400)
reclaims ring space in order. One outstanding TCP buffer can hold the
head while later UDP packets reach the application. Each 1,328-byte IPv6
packet [occupies 1,332 bytes](https://github.com/WireGuard/wintun/blob/0.14.1/api/session.c#L232-L260).
At 4,096 packets/s the first refusal followed a 71-byte TCP reply by
1,537 ms on both 8 MiB runs and 193 ms on both 1 MiB runs. The traces
locate the loss at allocation. They do not directly measure kernel
buffer ownership or establish the cause of earlier uninstrumented losses.

The [original adapter](https://github.com/WireGuard/wireguard-go/blob/f333402bd9cb/tun/tun_windows.go#L184-L210)
silently dropped packets on `ERROR_BUFFER_OVERFLOW`.
[Candidate v3](https://github.com/XIIIFOX/flutter_vless/commit/3932e8ce3f66c7f3a278315d4e25af98f3166374)
keeps the 8 MiB ring and queues up to 4,096 packet references. It
[retries only full-ring allocation failures](../../third_party/tun2socks-windows/wait.go.in)
under a shared 650 ms budget. It never resends a submitted packet.
The writer must submit at least 1,280 bytes before another wait budget
becomes available. A single small TCP acknowledgment cannot reset the
budget. Sustained pressure can still cause loss. Both diagnostic
runs predate this change.

The [NDIS buffer return contract](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ndis/nf-ndis-ndismindicatereceivenetbufferlists)
allows asynchronous return for [this indication mode](https://github.com/WireGuard/wintun/blob/0.14.1/driver/wintun.c#L500-L515).
The distance to refusal changed in proportion to ring size. This supports
an in-order reclamation bottleneck. It does not identify which external
flow held a buffer in an uninstrumented session.

### Safeguards and limits

* The [pinned build](../../third_party/tun2socks-windows/README.md)
  changes only tun2socks and its embedded dependencies. The Wintun DLL
  and Xray remain pinned. Buffering up to 4,096 references adds 24 KiB
  of pointer slots on x64, plus the memory of any packets actually queued.
  About 2,663 marked packets arrive in 650 ms at this offered rate.
  Smaller packets, fragments or additional traffic can fill the queue sooner.
* [Regression tests](../../third_party/tun2socks-windows/wait_test.go.in)
  exercise the overlaid methods with a simulated clock and session.
  They verify partial writes, cancellation, progression after timeout
  and small leading packets. A 40-byte acknowledgment could previously
  start a second wait, causing about 1,300 ms of accumulated delay. Both
  small-first and partial-progress tests now share one deadline.
  Active users release the session before teardown.
* The [gVisor channel](https://github.com/google/gvisor/blob/eede7a881b20/pkg/tcpip/link/channel/channel.go#L278-L291)
  has finite capacity. An exhausted ring or outbound queue can still
  drop datagrams. An application must tolerate loss beyond these bounds.

### Prototypes and sender controls

The [first prototype](https://github.com/XIIIFOX/flutter_vless/actions/runs/50689434891)
and [second prototype](https://github.com/XIIIFOX/flutter_vless/actions/runs/50690435793)
used 180 s per host with delayed reads. None of the sent packets went
missing. On 2025 / 8 the first version left 176 unsent at the deadline.
On 2025 / 2 the second version left 16 unsent. Both failed delivery.
These trials motivated the separate sender timing correction. They do
not qualify either prototype. The [first hour of the second prototype](https://github.com/XIIIFOX/flutter_vless/actions/runs/50690429846)
and both pilots are retained by run ID for comparison.

## Data and reproduction

[Per-trial results](evidence/windows-udp-native/summary.csv) and
[minute series](evidence/windows-udp-native/minutes.csv) retain the
original worker, run, attempt, server, socket and trial identifiers.
[Artifact receipts](evidence/windows-udp-native/artifacts.json) include
the head revisions, archive digests and sampled file digests. The
[boundary events](evidence/windows-udp-native/trace_events.csv)
preserve snapshots around diagnostic overflows. Blank fields denote
unavailable observations. The committed extracts omit packet contents
and machine-specific paths.

Use the [Windows validation recipe](../../third_party/tun2socks-windows/README.md#run-on-a-disposable-windows-vm)
on a disposable runner. For the combined hour use `udp_worker=guard`,
`udp_seconds=3600`, `udp_scenario=mixed`, `recovery_transport=direct`
and `runner=both`. Use `steady` for the repeat without side traffic.
With a matching extracted raw artifact, run
`python -B tool/windows/report_udp_events.py path/to/udp-r2-results.json`.
For prototype images use their recorded revision and exact worker
digest. The current CLI rejects earlier binaries on purpose.
