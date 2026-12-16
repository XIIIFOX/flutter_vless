# Sustained UDP and simultaneous iPhone flows

This work uses `fr/macos-connected-progress-cpu`. All binaries described
here are private measurement builds or existing published dependencies.
The [earlier controls](udp-attribution-and-xray.md) describe the packet
format and the CPU accounting. An interval at or above 50% of one core,
a pause of one second or longer, missing bytes or inadequate coverage
prevents an overall pass. A short run cannot qualify an hour of load.
The [Actions manifest](evidence/sustained-2026-12-16/actions.json) records
the tested commits, conclusions and verified SHA-256 digests of the downloaded
result archives. Timings in the manifest use UTC.

## Tracking the performance goal

The [next measurements](udp-transfer-and-close.md) extend the same index
with physical iPhone grouping, mixed Android traffic, an independent
Windows sender clock and induced HEV reader delays on hosted Macs.

The [combined UDP table](evidence/sustained-2026-12-16/udp-trials.csv) joins
the individual trials and their time series in this report, the [Android
measurements](evidence/sustained-2026-12-16/android.md) and the [physical
iPhone measurements](udp-attribution-and-xray.md#physical-iphone-13-pro-max).
All use 4,096 numbered 1,280-byte payloads per second. The target is 5 MiB/s,
or 41.94304 Mbit/s. A full hour requires 14,745,600 checked datagrams.
Preserve incomplete attempts, short trials, negative controls and errors.
Do not average a high CPU interval away. A working connection must continue
delivering data, including after reconnect.

* Check for less than 50% of one logical CPU in every measured interval,
  at least 41.93 Mbit/s over the transfer and gaps below one second. Require
  exact payloads with no missing, unsent, duplicated or reordered packets.
  `min_full_mbit_s` and `full_below_41_93` retain rate dips separately.
  Small differences can arise when a packet group crosses a sample boundary.
* The `source_passed` column preserves the original verdict. The `flags`
  column marks an original failure, volume or order error, low mean rate,
  stall, CPU breach, incomplete TCP waves and short duration separately.
  An empty field cannot establish general release readiness. The scope of
  each test is different. Missing values are left blank.
* Full intervals are nominally five seconds. Mac keeps its measured
  intervals of four seconds or longer here and retains short tails in
  the raw peak. Android includes a second peak for one-second samples.
  Windows also preserves scheduled time independently of process ticks.
  `worker_gap_windows` counts intervals with a zero-tick worker on Windows
  or incomplete thread attribution on the iPhone. The latter can coexist
  with a complete process CPU measurement.
  iPhone CPU windows use their actual lengths and rates use whole 100 ms
  bins inside each window. Memory is process footprint on the phone
  and RSS or working set on the other platforms.
* A combined soak adds 200 short TCP exchanges at ten per second after
  20, 40 and 55 minutes. Compare the initial connection, reconnects and
  late CPU, Go, session and memory trends separately. Earlier [TCP and
  memory regressions](vpn-forwarding-performance-regressions.md),
  [allocation controls](macos-memory-attribution.md) and [protocol tests](macos-spike-and-protocols.md)
  document other configurations. They cannot qualify a different build.

Regenerate the index from the repository root with the following command.
Add `--check` to validate the saved CSV byte for byte. The command checks
index consistency only. The platform-specific reports own their test gates.

```sh
python3 -B tool/report_udp_trials.py doc/release/evidence/sustained-2026-12-16 \
  doc/release/evidence/udp-attribution-2026-12-16
```

### Minute trends after warm-up

The [minute table](evidence/sustained-2026-12-16/udp-minutes.csv)
keeps each full hour in 60 consecutive blocks of twelve samples. Times
at the left are nominal. CPU uses each process interval's measured
duration and scheduler CPU uses the separate ETW clock. Goodput divides
verified payload by sampled duration, including any final sample delay.
Each row keeps the original flags, the peak five-second CPU, the Android
one-second peak where available, worker gaps, median and peak RSS and
the number of five-second windows overlapping a TCP wave. The regular
Windows Xray snapshot is requested at second 13 of each minute. Its
GC and pause fields are cumulative. No Go values are inferred on Android.

For a separate view of late growth, `quiet_us_per_packet` uses CPU time
per verified packet in each nonempty five-second window without a TCP
wave, then takes the median for that minute. It uses both workers in
the Windows scheduler trace or Android process counters. There is no
substitution for an invalid trace. An empty delivery window remains in
the table, including its CPU and a zero-payload count. Cost for lossy
runs is diagnostic. The same work per transmitted packet can cost more
per verified packet when packets are missing.

```sh
python3 -B tool/report_udp_hours.py doc/release/evidence/sustained-2026-12-16 \
  doc/release/evidence/udp-attribution-2026-12-16 --check
```

## Current scope and open checks

The cross-platform goal remains open. These are measurements of separate
candidates. None of the private UDP variants is selected for general use.
Window CPU is relative to one logical core. For Windows the first peak is
process time and the second is scheduled time. For Android they are the
one-second and five-second peaks. The minimum rate uses full intervals.

| Hour | Peak CPU % | Peak MiB | Mbit/s mean / min | Lost UDP | Longest gap ms | Remaining issue |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Android, instrumented | 33.99 / 16.40 | 59.50 | 41.940 / 40.883 | 992 | 132.29 | Drops at the test server and Java sink |
| Android, clean | 18.00 / 15.80 | 60.75 | 41.943 / 41.913 | 0 | 93.61 | Server buffer and generator also changed |
| Windows 2022 IPv4, diagnostic | 19.69 / 21.39 | 67.27 | 41.943 / 40.686 | 0 | 179.42 | Passed this workload, diagnostic binary |
| Windows 2025 IPv6, diagnostic | 42.19 / 15.19 | 72.22 | 41.942 / 40.905 | 507 | 152.68 | Missing IDs after the outbound counter |
| Windows 2022 IPv6, clean | 16.56 / 30.97 | 68.09 | 41.943 / 41.427 | 0 | 136.29 | CPU coverage and one TCP wave |
| Windows 2025 IPv4, clean | 27.83 / 31.00 | 78.74 | 41.943 / 39.485 | 0 | 271.11 | CPU coverage |
| Windows 2025 IPv6, checkpoints | 23.75 / 31.27 | 73.13 | 41.943 / 36.910 | 0 | 233.89 | CPU coverage in 87 intervals |
| Windows 2025 IPv6, sweep | 25.63 / 19.84 | 73.14 | 41.943 / 40.452 | 0 | 188.70 | Sender timing in 6 intervals |
| Windows 2022 IPv6, sweep | 15.00 / 23.65 | 67.69 | 41.943 / 40.976 | 0 | 116.35 | Sender timing in 1 interval, CPU coverage in 95 |

Android used an isolated ARM64 API 35 emulator with VpnService and Xray
VLESS/WS. The separate [TCP check](evidence/sustained-2026-12-16/android-tcp-candidate-waves.csv)
completed 1,080 fresh and 120 repeated connections with zero connect
timeouts. This did not run concurrently with the Android UDP hour.
The [socket checks](evidence/sustained-2026-12-16/android.md) separate
the 844 server drops and 148 sink drops in the first hour from the
tun2socks receive drops reproduced by an injected reader delay.

On the real iPhone 13 Pro Max, the first queue pair averaged 52.55%
for the whole extension, including 40.92% on Xray threads and 11.60% on
HEV. The process peaked at 55.01%. Two intervals in one trial have partial
thread attribution. All 30 earlier trials verified their data, but the
new multiple-flow fixture still needs device testing. In the [hosted Mac
comparisons](#hosted-mac-comparisons-of-grouped-writes-and-reads), Intel
showed both high CPU and packet loss. Apple Silicon had two brief raw
peaks above 50% and losses after fallback. These short forwarding tests
cannot rule out late growth, a stall during a real VPN session or a
reconnect failure.

### Early and late measurements

Each pair compares minutes 5–15 with 50–60, taking medians of the
ten entries in the [minute table](evidence/sustained-2026-12-16/udp-minutes.csv).
The quiet cost alone excludes intervals with concurrent TCP. In
particular, CPU still includes the final wave. Zero-tick and failed
trials remain in this table and retain the limitations listed above.
The final two columns use all 60 minutes.

| Trial | Process CPU % | ETW % | Quiet µs / verified packet | RSS MiB | Private MiB | Lowest minute Mbit/s | Minutes below 41.93 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Android hour | 11.93 / 14.31 | — | 29.18 / 35.52 | 59.12 / 59.50 | — | 41.8550 | 2 |
| Android steady-hour | 14.95 / 15.07 | — | 36.86 / 36.87 | 60.38 / 60.75 | — | 41.9407 | 0 |
| 49657760979 | 10.77 / 6.48 | 16.65 / 14.71 | 40.82 / 35.86 | 34.78 / 35.41 | 91.92 / 92.79 | 41.9100 | 1 |
| 49657770313 | 30.70 / 31.48 | 9.81 / 9.88 | 24.01 / 24.11 | 37.29 / 36.17 | 93.67 / 94.10 | 41.8565 | 2 |
| 49663906448 | 4.92 / 4.43 | 24.45 / 24.78 | 59.36 / 59.78 | 35.04 / 35.05 | 92.63 / 93.19 | 41.8996 | 1 |
| 49663915807 | 1.17 / 1.25 | 19.94 / 21.32 | 48.68 / 52.13 | 36.29 / 36.15 | 93.96 / 93.31 | 41.8989 | 1 |
| 49673546133 | 2.11 / 2.20 | 22.93 / 23.14 | 56.27 / 56.70 | 36.18 / 35.66 | 93.43 / 93.15 | 41.9100 | 1 |
| 49687985243 | 13.41 / 13.82 | 13.91 / 13.90 | 33.88 / 33.96 | 37.25 / 36.11 | 93.47 / 93.56 | 41.9100 | 1 |
| 49687989784 | 5.48 / 5.33 | 13.56 / 13.40 | 33.01 / 32.64 | 35.36 / 35.27 | 92.38 / 92.70 | 41.9100 | 1 |

The Android clean hour had ten short five-second dips and zero minute
blocks below the target. For each of the two new Windows hours, only
the last minute was below target. Both final snapshots were at
3,600.047 s. Timing matters when comparing these rates with the exact
payload counts. None of the averages override an individual failure.

## Windows

[2022 IPv4](https://github.com/XIIIFOX/flutter_vless/actions/runs/49657760979)
and [2025 IPv6](https://github.com/XIIIFOX/flutter_vless/actions/runs/49657770313)
use commit `655412bf`. These jobs test different family and OS combinations.
They cannot isolate an effect of Windows version or IP family.

The dedicated `windows-runtime.yml` workflow uses `validation=wintun-transports`,
published runtime, UDP downlink, origin comparison, `origin_factor=parallelism`,
scheduler capture and `udp_duration=hour-ipv4` or `hour-ipv6`. The two
`pilot-*` modes last 180 seconds. Only the candidate is tested here. It
runs public Xray r2 and an adaptive test build of tun2socks with GOMAXPROCS
set to 1 in each process's environment. Winsock confirms the tun2socks
receive buffer. The request to Xray for 512 KiB has no in-process readback.

[The sustained fixture](../../tool/windows/runtime_udp_sustained.py) schedules
14,745,600 replies of 1,280 bytes in an hour through the owned Wintun adapter
and the loopback SOCKS relay. The same two workers also carry three series
of 200 short TCP connections over VLESS/WebSocket/TLS starting at 20, 40
and 55 minutes. Each series starts ten connections per second for 20 seconds.
Each exchange checks 5,120 request bytes, 8,192 response bytes, an origin
receipt, EOF and adapter identity. A failed wave remains visible while UDP
continues. The fixture asks the existing Xray StatsService for Go counters
once per minute and around each wave, then measures recovery after idle.
The UDP origin counts a calibration packet separately. The hourly target
is exactly 18,874,368,000 useful bytes with no duplication or reordering.

Count both Xray and tun2socks. Preserve process time, query cycles and
[scheduled time](../../tool/windows/scheduling_probe/README.md) independently
in each of the 720 five-second windows. Reject lost ETW events, incorrect
boundaries and incomplete coverage. A tail received after the final sample
counts toward final delivery but fails sampled coverage. The service, local
peer, generator, Python's packet history and the ETW reader are outside
both worker memory and CPU totals. TCP adds work on top of UDP.

### Portable worker and the two three-minute pilots

The [opt-in overlay](../../third_party/tun2socks-udp-queue/README.md)
builds a worker without counters for the socket size. This tests the same
adaptive algorithm against both Android and Windows bases. Verify the seven
local socket tests in the build receipt before interpreting a run. A separate
socket readback cannot prove what Winsock granted inside this worker.

The [2022 IPv6 pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/49661496874)
and [2025 IPv4 pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/49661506882)
used `1913fe3a`. IPv4 and IPv6 refer to the inner packet. The outer transport
used local IPv4 in both. Each verified all 737,280 UDP payloads (900 MiB)
at 41.943 Mbit/s plus three complete waves of 200 TCP exchanges. CPU is summed
for both workers. The original process gates and scheduler gates both apply.

| Windows | Process mean / peak % | ETW mean / peak % | Peak RSS MiB | Max verification gap ms | Original failure |
| --- | ---: | ---: | ---: | ---: | --- |
| 2022 IPv6 | 35.84 / 55.94 | 28.52 / 45.41 | 80.33 | 151.31 | Three process windows ≥50% |
| 2025 IPv4 | 7.18 / 21.70 | 25.75 / 32.54 | 78.76 | 164.52 | Two individual worker time gaps |

Every process CPU increment in these two jobs was a multiple of 15.625 ms.
The intended burst period of 1.953125 ms divides that exactly. Tick sampling
may be sensitive to the phase of a periodic workload. On 2025 Xray recorded
zero CPU time in seconds 25–30 and tun2socks in seconds 75–80, although
each made progress and accumulated over a billion cycles in that interval.
On 2022 the process peak in seconds 45–50 during TCP churn coincided with
the ETW peak. The runner alone cannot explain all of this variation.
[Context switches](https://learn.microsoft.com/en-us/windows-hardware/test/wpt/cswitch)
provide a second estimate of scheduled time. No correction for ISR/DPC or VM
preemption was applied. Do not convert [cycles](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryprocesscycletime)
to elapsed time. All sub-window peaks remain unknown.

[Run totals](evidence/sustained-2026-12-16/windows-sustained.csv),
[intervals](evidence/sustained-2026-12-16/windows-intervals.csv),
[Go samples](evidence/sustained-2026-12-16/windows-go.csv) and
[TCP waves](evidence/sustained-2026-12-16/windows-waves.csv) retain failures.
Recreate them with [the reporter](../../tool/windows/report_udp_sustained.py)
using the destination directory followed by one `run:runner:json` per artifact.
The reporter exits nonzero after writing failed or short trials.

### Instrumented hour on Wintun

The first pair used the diagnostic worker with Winsock readback. Each
completed three waves of 200 TCP exchanges and 720 five-second samples.
The test records aggregate UDP goodput, and keeps the individual windows
so short delivery rate dips remain visible. RSS is the sum of both worker
working sets. Go heap samples are from Xray alone.

| Windows | UDP received / planned | Mbit/s | Process mean / peak % | ETW mean / peak % | RSS warm / late / peak MiB | Max receive gap ms | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 2022 IPv4 | 14,745,600 / 14,745,600 | 41.943 | 8.12 / 19.69 | 15.45 / 21.39 | 65.95 / 34.37 / 67.27 | 179.42 | Pass |
| 2025 IPv6 | 14,745,093 / 14,745,600 | 41.942 | 31.00 / 42.19 | 10.00 / 15.19 | 70.09 / 36.95 / 72.22 | 152.68 | Failed delivery |

No corrupt, duplicate, reordered or unsent packets were recorded in
either run. Five-second goodput reached minima of 40.686 and 40.905 Mbit/s.
Xray allocated heap peaked at 5.59 and 6.70 MiB, with 2,745 and 2,744 GC
cycles from preparation through drain. Initial and late private memory
measured 89.10 / 92.76 MiB and 90.33 / 94.63 MiB. A drop in RSS alone
cannot establish that allocations were released.

[The missing interval](evidence/sustained-2026-12-16/windows-losses.csv)
spans IDs 10,213,013 through 10,213,519 on Server 2025. All 507 UDP
payloads (648,960 bytes) crossed the calibrated Xray outbound counter.
The sender recorded them between 2,493.411 and 2,493.534 s. Verification
paused for 125.060 ms. The previous sender pause of at least 10 ms had
ended 1.110 s before the first missing ID. The second TCP wave ended over
72 s earlier. Xray's recorded GC pause time stayed flat across the
surrounding samples. There was no preceding large verification pause
followed by old buffered IDs. A stalled reader filling its receive queue
has yet to be demonstrated for this event.

The initial counter only narrows the loss to the path after Xray accepted
the replies. Its shared inbound byte count also includes TCP and cannot
reconstruct individual datagrams. The aggregate speed and CPU gates
passed while delivery failed. Preserve that distinction.

### One hour on the clean worker

[Server 2022 IPv6](https://github.com/XIIIFOX/flutter_vless/actions/runs/49663906448)
and [Server 2025 IPv4](https://github.com/XIIIFOX/flutter_vless/actions/runs/49663915807)
used `362cb905`. Each transferred 14,745,600 of 14,745,600 UDP packets
at 41.94304 Mbit/s. No corrupt, reordered, duplicate or unsent packets
were recorded. Both had zero lost ETW events. Both failed qualification.

| Host and UDP family | Scheduled CPU mean / peak % | Process mean / peak % with gaps | RSS warm / late / peak MiB | Max gap ms | Min 5 s Mbit/s | TCP waves |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 2022 IPv6 | 24.69 / 30.97 | 4.81 / 16.56 | 66.23 / 34.72 / 68.09 | 136.29 | 41.43 | 200 / timeout / 200 |
| 2025 IPv4 | 20.79 / 31.00 | 1.38 / 27.83 | 73.61 / 35.78 / 78.74 | 271.11 | 39.48 | 200 / 200 / 200 |

| Host | ETW 0–10 min % | 10–20 | 20–30 | 30–40 | 40–50 | 50–60 | Go alloc peak / idle MiB | GC through drain |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2022 | 24.36 | 24.51 | 24.64 | 25.03 | 24.73 | 24.90 | 6.50 / 4.37 | 2,837 |
| 2025 | 20.36 | 19.83 | 21.23 | 20.24 | 21.65 | 21.41 | 5.93 / 2.56 | 2,649 |

The private memory totals from start to late load changed from 91.02 to
93.05 MiB and 90.74 to 93.11 MiB. The ten-minute CPU figures average 120
adjacent five-second estimates. They describe a trend only. On 2022 two
windows recorded no tun2socks ticks. On 2025 there were 183 Xray and
141 tun2socks zero-tick windows, including 55 that affected both, for
269 distinct windows. Every affected worker accumulated cycles. Process
time increments fell on a 15.625 ms grid, equal to eight burst periods.
The phase hypothesis still requires a separate control. Scheduled time
is independent evidence and cannot retroactively repair process coverage.

Server 2022 reported a `TimeoutError` in the second wave of inner IPv4
TCP through VLESS/WebSocket/TLS. The UDP load used inner IPv6. All five
UDP windows between seconds 2,400 and 2,425 verified their full 20,480
packets. Scheduled CPU peaked at 30.67% there. Xray reported about 0.75 ms
of cumulative GC pause between seconds 2,397 and 2,423. The two missing
process ticks were outside the wave. There is no evidence here of a
complete tunnel stall or a multi-second Go collection.

All 200 tasks had been submitted before the original collector consulted
the futures. One exception prevented return of all per-flow rows. How
many connections succeeded in that wave and where the timeout happened
remain unknown. The [updated TCP fixture](../../tool/windows/runtime_tcp_churn.py)
keeps each task, the last attempted operation, numeric error codes if
provided by the OS, completion times, a connection index for source port
reuse and independent origin receipts. It keeps the original six-second
client and five-second server socket limits. Any unverified attempt
still fails the wave. A successful response body followed by an EOF
timeout also fails.

### Following an IPv6 gap through the worker

The [checkpoint variant](../../tool/windows/runtime_udp_checkpoint.py)
copies the pinned worker and Wintun adapter inputs into a private
build overlay. The published Xray binary and the delivery limit are
unchanged. Select `checkpoint-ipv6` for 180 s or `checkpoint60-ipv6`
for one hour. All three counters check the challenge, calibration,
sequence, nonce and deterministic payload. Only the fixture's single
IPv6 flow is eligible. No packet data is saved.

* `read` counts SOCKS replies decoded by tun2socks before forwarding.
* `written` counts successful full writes to the user-space IP stack.
* `tun` counts frames reported written by the adapter. The probe also
  checks lengths, IPv6 UDP checksum and a separate Wintun ring overflow
  counter. A successful return alone could hide a dropped frame.

The controller collects one bounded response after drain and idle.
[Stage counts](evidence/sustained-2026-12-16/windows-checkpoints.csv)
keep the first eight missing ranges per stage. The exporter replays
the validation, checks continuity across stages and compares missing
IDs from each stage with the final sink, even when a later stage truncates
its list or the sink receives out of order. An absent or inconsistent
response fails validation. Checkpoint and portable workers differ in socket
matching and instrumentation. A checkpoint run cannot identify the cause
of a drop in a different binary.
A synthetic regression removes 507 consecutive IDs and tests inconsistent
ranges, invalid checksums and hidden overflow separately.

[Windows Server 2025 pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/49671757017)
on `aec81efd` delivered 737,280 of 737,280 packets at every stage with no
overflow, checksum, ordering or write errors. The three TCP waves delivered
600 exchanges. Throughput was 41.943 Mbit/s, maximum gap 140.56 ms and
peak RSS 79.53 MiB. Process mean / peak were 12.18 / 25.94% and scheduled
mean / peak were 15.99 / 20.58%. These 36 five-second samples confirm that
the counters work on a live runner. They cannot explain a loss at minute 42.

#### One hour with the IPv6 checkpoints

[Server 2025, IPv6](https://github.com/XIIIFOX/flutter_vless/actions/runs/49673546133)
at `abc56ec3` recorded 14,745,600 replies at the calibrated Xray counter,
at each of `read`, `written` and `tun`, and at the final verifier. All
18,874,368,000 useful bytes matched. No ring overflow, write failure, bad
checksum, corruption, reordering or duplicate was observed. Winsock reported
131,072 bytes before and 524,288 bytes after tuning. All 600 concurrent
TCP exchanges completed. The slowest took 1.500 seconds including EOF.
This run did not reproduce the earlier 507 lost datagrams.

| Metric | Measurement |
| --- | --- |
| Mbit/s over the hour | 41.94304 |
| Largest send / verification gap | 172.41 / 233.89 ms |
| ETW CPU mean / peak | 23.14 / 31.27% |
| ETW CPU by successive ten-minute intervals | 22.98 / 22.97 / 23.37 / 23.02 / 23.23 / 23.26% |
| ETW peak during / outside TCP waves | 29.86 / 31.27% |
| Process CPU mean / peak with missing observations | 2.35 / 23.75% |
| Combined RSS warm / late / peak / idle | 70.75 / 35.79 / 73.13 / 36.57 MiB |
| Combined private memory initial / late / peak / idle | 88.82 / 93.23 / 99.97 / 93.70 MiB |
| Xray Go allocated heap peak / after drain / idle | 6.35 / 2.66 / 3.57 MiB |
| Xray GC cycles from preparation to drain | 2,788 |

**CPU coverage failed** despite a complete 720-window scheduler trace with
no lost events. In 74 intervals Xray accumulated cycles with zero process
time. In 20 intervals tun2socks did likewise. Seven affected both, giving
87 distinct intervals. Do not rely on the 2.35% process mean. The ETW series
shows no sustained rise during this run.

Eight five-second intervals fell below 41.93 Mbit/s. At the minimum
(120.015–125.031 s) the source sent 18,093 packets and the receiver
verified 18,080, or 36.910 Mbit/s. In the next interval the counts were
22,867 and 22,880, or 47.009 Mbit/s. Together they account for exactly
40,960 packets in ten seconds. The deficit in the first interval was
already visible at the sender. The largest receive gap ended at 124.040 s.
The socket return times alone cannot isolate what delayed the sender or
receiver. The first TCP wave began at 1,200 s.

### Timing the end of each TCP exchange

On Server 2022 the [first trace](https://github.com/XIIIFOX/flutter_vless/actions/runs/49676201733)
at `16851e70` and the [peer timer control](https://github.com/XIIIFOX/flutter_vless/actions/runs/49678113607)
at `416ded7b` each delivered all 737,280 IPv6 UDP packets at 41.943 Mbit/s
and all 600 inner IPv4 TCP exchanges in 180 seconds. Both used the clean
worker. They ran on separate hosted machines. The only intentional change
to traffic configuration was a request for two seconds of `uplinkOnly` at
policy level zero on the VLESS test server. Neither job changed the six-second
client timeout, the five-second origin timeout or the 320 ms origin delay.

| Peer policy | Connect ms | TLS ms | To headers ms | Read body ms | EOF ms | Total ms | Max EOF ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Default | 15.349 | 9.282 | 322.808 | 0.104 | 1,000.148 | 1,348.190 | 1,047.780 |
| Peer 2 s | 15.230 | 8.863 | 322.566 | 0.108 | 1,000.102 | 1,347.709 | 1,131.840 |

[Per-exchange timings](evidence/sustained-2026-12-16/windows-tcp-phases.csv)
are medians in the table except for the last column. Both jobs used 600
different source ports. Waiting for stream closure after validating the
entire body accounts for most elapsed time. Changing the peer timer did
not produce a corresponding change in this delay. Neither replay reproduced
the earlier timeout. Both continuous UDP streams kept progressing.

| Peer policy | Process mean / peak % | ETW mean / peak % | Peak RSS MiB | Max UDP gap ms | Windows with missing worker time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default | 20.16 / 29.06 | 30.28 / 35.15 | 75.90 | 215.46 | 0 |
| Peer 2 s | 4.23 / 13.44 | 29.69 / 38.06 | 76.07 | 125.54 | 5 |

The second run failed process coverage. Xray recorded zero ticks in three
windows and tun2socks in two others. Do not compare the process means as
a saving. Neither three-minute experiment qualifies an hour.

### Isolating the client timer

[The client control](https://github.com/XIIIFOX/flutter_vless/actions/runs/49680079471)
at `990683c8` selected policy level 1 only for the test client's VLESS TCP
outbound and requested `uplinkOnly=2`. The peer retained the default
policy. The concurrent SOCKS UDP outbound stayed at level 0. Median EOF
wait changed from 1,000.148 to 2,000.145 ms after validating the reply.
All 600 connections had distinct tuples. All 600 had an origin receipt.
The source for the pinned Xray VLESS outbound selects the session policy
by user level in `proxy/vless/outbound/outbound.go` and sets its activity
timer to `UplinkOnly` when response processing ends.

The first client control recorded all 737,280 datagrams at the receiver
but failed before calibration of the Xray byte counter. The [Windows
configuration builder](../../packages/flutter_vless_windows/windows/xray_config.h)
supplies all four traffic counters when the policy root is absent. With
an explicit policy it fills only the missing inbound defaults. Adding
the level without also preserving the outbound counters changed the
measurement. The [exporter](../../tool/windows/report_udp_sustained.py)
retains the independent observations and leaves both inferred loss counts
blank on a failed counter snapshot. The origin and exact delivery gates
remain failed. Three Xray and two tun2socks intervals also lacked ticks.

[The repeat with all four counters](https://github.com/XIIIFOX/flutter_vless/actions/runs/49681857406)
at `4bb4c298` restored the original system statistics in the test profile.
The separate VLESS level, owned server, six-second client limit and UDP
route stayed unchanged. Both client controls delivered 600 TCP exchanges,
all 737,280 UDP payloads at 41.94304 Mbit/s and no duplicates, corruption
or reordering. Both failed qualification.

| Client 2 s | Connect ms | TLS ms | To headers ms | Read body ms | EOF ms | Total ms | Max EOF ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Missing counter | 15.482 | 6.681 | 322.289 | 0.052 | 2,000.145 | 2,344.781 | 2,041.515 |
| Restored | 14.825 | 8.783 | 322.605 | 0.091 | 2,000.163 | 2,347.204 | 2,157.214 |

| Client 2 s | Process mean / peak % | ETW mean / peak % | Peak RSS MiB | Max UDP gap ms | Windows with missing worker time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing counter | 3.66 / 12.19 | 14.73 / 18.59 | 77.27 | 109.09 | 5 |
| Restored | 34.39 / 50.94 | 29.12 / 36.51 | 78.50 | 238.37 | 0 |

All reported durations are medians except the maximum columns. The
ordinary one-second wait follows the **client** timer in this profile.
This is elapsed time after the last verified byte, and it cannot by
itself explain the original six-second timeout. Preserve the shipping
policy and the EOF check. No transfer or retry deadline was relaxed.

In the repeat the only process CPU failure occurred at 70–75 s, between
TCP waves, with all 20,480 packets verified. The process and scheduled
figures were 37.19% and 16.70% for Xray and 13.75% and 13.67% for
tun2socks. The total process peak of 50.94% ranked 14th of 36 windows
by scheduled CPU (30.37%) and 14th by cycles for each worker. The next
five seconds consumed more cycles and scheduled time while the process
reading fell to 45.00%. Across the surrounding 53–87 s Xray reported
0.468 ms of cumulative GC pause. This supports a process time accounting
discrepancy. Its exact cause remains unproven. Both measurements stand.

### Verifying scheduler time independently

A five-second interval with work and missing process ticks fails
coverage. Do not repair it with averages. In the [earlier checkpoint
hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/49673546133),
87 of the 705 intervals outside TCP waves had at least one such worker.
No worker was missing ticks in the 15 intervals overlapping a wave.
These are unweighted means of the individual quiet intervals from
[the sampling table](evidence/sustained-2026-12-16/windows-intervals.csv).

| Quiet interval | Count | Process % | Scheduled % | Cycles / verified datagram |
| --- | ---: | ---: | ---: | ---: |
| Missing worker ticks | 87 | 0.790 | 23.061 | 131,532 |
| Both workers nonzero | 618 | 2.448 | 23.027 | 131,375 |

Even the latter process values disagree with the independent schedule.
Scheduled CPU differs by 0.034 percentage points and cycles per packet
by 0.12% between the groups. This makes the process counter unreliable
as a sole measure of cost on this host. It cannot establish that the
worker actually stopped. Cycles are compared as counts only, following
[Microsoft's guidance](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-querythreadcycletime).

The [scheduler validator](../../tool/windows/runtime_udp_schedule.py)
cross-checks the original two workers against every boundary, verifies
a single clock offset common to all samples, and reconstructs integer
ticks for each scheduled slice. The strict limit requires twice the
combined ticks to be less than elapsed ticks. Live validation obtains
the frequency from QueryPerformanceFrequency. The offline report
reconstructs the frequency from the complete trace before replaying
the same arithmetic. This cannot identify an unknown clock scale
from a single sample. Dropped events, worker changes and incomplete
samples invalidate coverage. ETW measures scheduled time, which can
include interruptions while a thread was scheduled. The [scheduler
data](https://learn.microsoft.com/en-us/windows-hardware/test/wpt/cswitch)
and process time remain separate checks. Replaying all 3,852 previous
five-second intervals preserved all seven tables byte for byte.

### Timing sensitivity within the same process

The [Windows 2025 checkpoint](https://github.com/XIIIFOX/flutter_vless/actions/runs/49685683950)
and [Windows 2022 portable client control](https://github.com/XIIIFOX/flutter_vless/actions/runs/49685689768)
used 180 s IPv6 loads. Both delivered 737,280/737,280 UDP payloads
at 41.94304 Mbit/s, three waves of 200 TCP exchanges and no missing,
duplicate, reordered or invalid packets. The longest gaps between verified
payloads were 91.18 and 101.55 ms respectively. Peak working sets were
79.26 and 77.62 MiB. Both failed. The first exceeded the process CPU
limit and the second missed worker ticks. Neither is an hour. The 2022
profile retains the two-second client timer control from the previous
experiment. Compare arms within each host, not absolute values between
profiles.

Each process ran nine consecutive A–B–B–A blocks. Each letter covers five
seconds and 20,480 planned packets. A sends eight at each 1/512 s deadline.
B moves those deadlines in a triangle by up to 0.9765625 ms with zero net
shift over a second. Neither the packet count nor the catch-up limit
changed. Observations of the first send return confirmed the phase change
in [all 72 intervals](evidence/sustained-2026-12-16/windows-abba.csv).
They measure the timing of the sender, not the operating system timer.
No sample was removed. The report retains individual IDs crossing a
phase boundary as counts. It also retains mixed TCP and quiet intervals.

| Windows | Arm | Process mean / peak % | ETW mean / peak % | Cycles / packet | Process ≥50% | Incomplete worker time |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 2025 | A | 53.244 / 63.75 | 22.818 / 27.507 | 131,720 | 14/18 | 0/18 |
| 2025 | B | 22.257 / 33.13 | 22.792 / 27.474 | 131,594 | 0/18 | 0/18 |
| 2022 | A | 3.108 / 8.75 | 17.164 / 22.909 | 93,509 | 0/18 | 8/18 |
| 2022 | B | 10.313 / 18.44 | 17.244 / 22.995 | 93,844 | 0/18 | 0/18 |

Means above are arithmetic means across intervals. Each arm verified
368,640 packets. In [every paired block](evidence/sustained-2026-12-16/windows-abba-pairs.csv)
the mean absolute process/ETW difference fell in B, including the three
quiet blocks per host. The direction of the process change reversed
between the hosts. Across both hosts the largest paired change in mean
scheduled time was 1.02 percentage points. Total cycles per verified
packet changed by less than 0.4% on each host. At 100–105 s on 2025 the
process peak split into 40% for Xray and 23.75% for tun2socks. Scheduled
values were 15.31% and 12.20%, with all 20,480 packets verified during
the second TCP wave.

This is strong evidence of timing-sensitive process accounting. The
large change in reported CPU cannot be claimed as a saving in the
library. Small differences in true workload remain possible. TCP
overlap was 30 s for A versus 33.735 or 36.734 s for B and statistics
polls were unevenly distributed. Keep the original steady load, all
failed process checks and any missing samples visible.

### Two IPv6 hours with shifted sender deadlines

[Windows 2025 with checkpoints](https://github.com/XIIIFOX/flutter_vless/actions/runs/49687985243)
and [Windows 2022 with the portable worker](https://github.com/XIIIFOX/flutter_vless/actions/runs/49687989784)
used commit `d72de744`, the respective `checkpoint60sweep-ipv6` and
`portable60sweep-ipv6` profiles, and the original TCP client timeout.
The local VLESS peer sent 4,096 UDP datagrams per second through Wintun.
Both hours used schedule B throughout. This changes the test sender only.
The hour cannot measure savings against schedule A on a different VM.

| Windows | UDP verified | TCP verified | Process mean / peak % | ETW mean / peak % | Peak working set MiB | Max receive gap ms | Confirmed timing windows | Incomplete worker clocks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2025 | 14,745,600 | 600 | 13.48 / 25.63 | 14.05 / 19.84 | 73.14 | 188.70 | 714 / 720 | 0 |
| 2022 | 14,745,600 | 600 | 5.65 / 15.00 | 13.93 / 23.65 | 67.69 | 116.35 | 719 / 720 | 95 |

**Both hours failed the timing control.** The [sweep table](evidence/sustained-2026-12-16/windows-sweep.csv)
retains 1,440 intervals and the five underlying per-second phase
differences in each one. The difference between median first-send
return offsets at opposite ends of the triangle must be within 0.4 ms
of 1.708984375 ms in at least four seconds of **every** nominal
five-second interval. On 2025 windows 3, 42, 44, 73, 74 and 200 missed
this check. On 2022 window 9 missed it. All seven misses occurred
outside the TCP waves. This tests the sender's observed cadence.
A failure does not locate the scheduling delay inside the tunnel.

* Both ETW traces passed validation with zero lost events. No five-second
  process or scheduler interval reached 50%. On 2022, tun2socks
  reported no process CPU increment in 95 windows with positive cycle
  counts and 5.76–8.06% scheduled time on that same worker. These
  windows all passed the timing control. The change to sender timing
  therefore does not guarantee complete process readings. Keep the
  failed worker gate. The reported process mean of 5.65% understates
  the scheduled CPU in that run.
* Both delivered exactly 18,874,368,000 useful bytes at 41.94304 Mbit/s.
  Neither had a missing, invalid, duplicate, reordered or unsent packet.
  The three [2025 worker checkpoints](evidence/sustained-2026-12-16/windows-checkpoints.csv)
  also verified every sequence. There were no TCP timeouts in the six
  waves of 200 short exchanges. Those waves do not restart the VPN.
* During seconds 360–365 on 2025, the sender and verifier fell 704 and
  728 packets behind the nominal count of 20,480. Both caught up in
  the next interval. The rate went from 40.4521 to 43.4340 Mbit/s.
  The CPU peak coincided with that recovery. The 96-packet deficit
  at 980–985 s also reversed in one interval. The 2022 deficit of 472
  at 385–390 s recovered in the same way. The last sample on both
  systems covered 5.047 s and 20,479 packets, including time after the
  nominal end. Report all these short dips alongside the hourly mean.
* On 2025 and 2022 respectively, the [Xray heap](evidence/sustained-2026-12-16/windows-go.csv)
  reached sampled peaks of 5.89 and 6.33 MiB, then 3.17 and 2.86 MiB at
  the idle snapshot. From before load to the post-load reading, GC counts
  increased by 2,779 and 2,832 with 10.44 and 34.56 ms cumulative recorded
  pauses. No sustained late rise appears in the worker memory or quiet
  cost comparison above. The heap figures cover Xray alone.

## Mac UDP forwarding

[First comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/49660063744)
on `a35beb59` ran the ordinary bridge from `f5ed9874`, published Xray r2
and two private HEV builds, first with up to ten ready reads per turn,
then with direct wait on an empty socket. The order was reversed within
IPv6. Separate processes on hosted Intel and Apple Silicon Macs used the
owned loopback origin. No installed Network Extension or physical VPN
was in this measurement. Forwarding CPU subtracts sender and verifier
threads. HEV CPU is included in forwarding CPU. RSS covers the test process.
A nominal minute offers 245,760 packets. A slow sender can extend the run.

| Host | IP / HEV | Sender s | Mbit/s | Mean / peak CPU % | HEV mean % | Peak RSS MiB | Missing | Max receive gap ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Intel | v4 drain | 69.71 | 35.08 | 47.63 / 85.35 | 9.78 | 32.99 | 49 | 451.00 |
| Intel | v4 wait | 70.23 | 35.83 | 44.00 / 79.34 | 8.14 | 31.28 | 0 | 359.29 |
| Intel | v6 wait | 60.01 | 41.94 | 57.05 / 70.34 | 9.99 | 27.40 | 0 | 56.23 |
| Intel | v6 drain | 60.00 | 41.94 | 62.44 / 93.64 | 13.07 | 30.77 | 0 | 117.58 |
| Apple Silicon | v4 drain | 80.62 | 31.21 | 14.37 / 30.51 | 3.01 | 37.50 | 0 | 231.58 |
| Apple Silicon | v4 wait | 75.25 | 33.44 | 20.06 / 32.27 | 4.37 | 38.16 | 0 | 407.05 |
| Apple Silicon | v6 wait | 60.00 | 41.94 | 26.30 / 39.40 | 5.54 | 37.55 | 0 | 52.12 |
| Apple Silicon | v6 drain | 60.01 | 41.93 | 32.17 / 39.67 | 7.51 | 37.95 | 0 | 55.46 |

Only the two arm64 IPv6 trials passed their short gates. All eight
transfers had full Xray byte counts at both boundaries. On Intel v4 drain,
49 missing IDs coincided with an increase of 49 in the host-wide full
UDP socket buffer counter. The HEV frame count, bridge frame count and
verified payload agree after accounting for control traffic. This localizes
the observed difference to the Xray-to-HEV leg. The OS counter is shared
with the rest of the runner. Low CPU at sub-target rates cannot qualify.
The first two trials in each job both used IPv4. Order and IP family
are confounded.

[Trials](evidence/sustained-2026-12-16/macos-trials.csv),
[aligned windows](evidence/sustained-2026-12-16/macos-intervals.csv) and
[post-load samples](evidence/sustained-2026-12-16/macos-idle.csv) come from
[the Mac reporter](../../tool/fixtures/intel_attribution/report_udp_comparison.py).
Pass an output directory and one `run:artifact_directory` per architecture.
It rechecks log hashes and payload counts, keeps fractional final samples,
and returns a failing status after exporting any failed trial.

### Reversing the order and locating timer delays

[Second comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/49664668531)
used `43751595` with `macos_udp_native_wait=true` and
`macos_udp_sender_trace=true` in the same `macos-udp-fanout-spike` scope.
The test logs all 30,720 eight-packet groups per trial after forwarding
and the 15 s cooldown. Its 2.11 MiB temporary storage is included in RSS.
The [offline checker](../../tool/fixtures/intel_attribution/sender_trace.py)
replays each 1/512-second deadline and the 32-group limit over 31.25 ms.
It checks each 100 ms sender bin against the original measurement and
matches all four maxima. See the [timer summary](evidence/sustained-2026-12-16/macos-sender.csv).

| Host | IP / HEV | Mbit/s | Mean / peak CPU % | Missed IDs | Starts ≥40 ms apart | Late waits ≥40 ms | With independent work inside |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | v6 drain | 24.83 | 8.52 / 18.35 | 144 | 802 | 644 | 232 |
| Apple Silicon | v6 wait | 25.96 | 10.94 / 27.23 | 0 | 630 | 537 | 208 |
| Apple Silicon | v4 wait | 41.94 | 23.37 / 27.79 | 0 | 0 | 0 | 0 |
| Apple Silicon | v4 drain | 41.94 | 27.40 / 33.24 | 0 | 0 | 0 | 0 |
| Intel | v6 drain | 36.74 | 48.08 / 83.32 | 0 | 260 | 204 | 68 |
| Intel | v6 wait | 30.70 | 28.30 / 64.78 | 32 | 531 | 415 | 162 |
| Intel | v4 wait | 35.60 | 30.47 / 59.20 | 0 | 354 | 252 | 97 |
| Intel | v4 drain | 36.95 | 35.95 / 54.55 | 46 | 183 | 152 | 56 |

Changing the order moved the low-rate arm64 result to IPv6. Of 3,928
waits longer than the ordinary 1.953125 ms group period, 2,196 were at
least 40 ms late (55.9%). Only 8 of 35,402 shorter waits were that late
(0.023%). In 823 long delays, a separate process completed a socket and
digest workload entirely inside the wait interval. A complete VM freeze
cannot explain those entire gaps. These times bracket the call and also
include any time the sender thread was descheduled.

Catch-up bursts repeatedly reached the rolling cap. This delayed later
groups even though their original deadline had passed. A late wake after
that extra wait could immediately repeat the pattern. All 222 missing
packets in three trials matched the increases in host full-buffer drops.
Xray accounted for the complete volume. These are separate failures of
paced load and delivery. Keep the CPU peaks even when the target rate fails.

### The local channel on Intel and Apple Silicon

[The Intel job](https://github.com/XIIIFOX/flutter_vless/actions/runs/49664011380)
used `e2e8339c`. GitHub cancelled the arm64 job for lack of capacity before
it acquired a runner. [A dedicated arm64 repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49666853608)
used `6c240a70` with sender tracing disabled. Both use a private rebuild
from `369900f8` with the original desktop runtime policy and header.
For each paired trial a fresh process runs the same executable. The native
control disables registration. The second arm pins the local SOCKS peer and
uses the bounded queue after checking the complete native response.
The relay then has two descriptors for one connected socket. The checker
requires both to point at the HEV client. The setup exchange is excluded
from payload counts.

| Host | IP / policy | Mbit/s | Mean / peak CPU % | RSS MiB peak | Missing | Enqueued | First fallback sample s | Later native writes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Intel | v4 control | 41.94 | 59.95 / 82.28 | 28.55 | 0 | 0 | — | — |
| Intel | v4 channels | 41.94 | 44.34 / 67.16 | 28.79 | 0 | 198,065 | 56.01 | 19,028 |
| Intel | v6 channels | 36.06 | 39.31 / 59.96 | 31.21 | 0 | 16,628 | 5.00 | 225,503 |
| Intel | v6 control | 41.94 | 62.09 / 77.91 | 28.23 | 0 | 0 | — | — |
| Apple Silicon | v4 control | 26.58 | 7.68 / 17.57 | 38.33 | 0 | 0 | — | — |
| Apple Silicon | v4 channels | 41.94 | 11.63 / 14.24 | 38.22 | 0 | 7,075 | 2.01 | 238,178 |
| Apple Silicon | v6 channels | 32.72 | 8.86 / 13.29 | 38.36 | 0 | 35,157 | 9.02 | 209,092 |
| Apple Silicon | v6 control | 24.86 | 13.56 / 28.43 | 38.88 | 40 | 0 | — | — |

All four channel trials hit the per-association high-water mark of 128,
reported one fallback and drained every queued packet. The original build
had no dedicated overflow counter. A fallback permanently selects native
sends for that association. All four mixed trials fail the channel gate.
Native writes after fallback are total peer writes less successful heads
and enqueues. Idle and forwarding counters include a single proof packet.

The worst five-second Intel IPv4 channel window occurred at 5–10 s, well
before fallback. Peak queue occupancy was only 55. Native head frequency
increased from about 480 to 1,128 per second compared with 0–5 s. HEV
increased from 6.93% to 9.84% and total forwarding CPU from 42.81% to
67.16%. The Go collector recorded about 0.73% of one core in this window.
CPU on the generator and verifier rose too. The data support investigating
wakeups and upstream batch sizes. They cannot establish that the queue,
GC or runner caused the entire spike.

### Same workload with shorter generator waits

The [Intel](https://github.com/XIIIFOX/flutter_vless/actions/runs/49667140851)
and [Apple Silicon](https://github.com/XIIIFOX/flutter_vless/actions/runs/49670089352)
tests keep the same HEV wait build within each comparison. The first job
did not produce the ARM result, so the ARM job is separate. Both tests
use the original group deadline and cap of 32 groups of eight in 31.25 ms.
The sliced generator breaks a long wait into sleeps of at most 1/512 second.
The offered load and the tunnel have no knowledge of the variation.

| Host | Family | Original / sliced Mbit/s | Original CPU mean / peak % | Sliced CPU mean / peak % | Original / sliced gaps ≥40 ms between group starts |
| --- | --- | ---: | ---: | ---: | ---: |
| Intel | ipv6 | 34.1331 / 41.9420 | 38.71 / 64.03 | 52.15 / 66.66 | 324 / 2 |
| Intel | ipv4 | 30.3228 / 41.9431 | 18.17 / 42.55 | 53.75 / 80.52 | 644 / 10 |
| Apple Silicon | ipv6 | 25.2006 / 41.9365 | 9.83 / 24.18 | 21.75 / 24.38 | 684 / 11 |
| Apple Silicon | ipv4 | 23.5795 / 41.9353 | 10.10 / 12.45 | 22.32 / 58.01 | 780 / 2 |

On Apple Silicon IPv4 the whole-wait origin timed out with 15,128 unsent
packets. All other transfers delivered every expected ID. The 58.01%
Apple Silicon IPv4 peak was a final 1.779 ms interval. The maximum over
the twelve full windows was 24.30%. The original failure remains visible.
On Intel even full windows exceeded 50% at target speed. The waits address
the generator's shortfall and do not establish a forwarding improvement.
See the [sender totals](evidence/sustained-2026-12-16/macos-sender.csv)
and [aligned observations](evidence/sustained-2026-12-16/macos-intervals.csv).

### Letting one active association use the whole existing pool

[Paired experiment](https://github.com/XIIIFOX/flutter_vless/actions/runs/49668034066).
These two policies use the same binary per architecture with sliced waits.
Mode 1 admits 128 frames per association. Mode 2 can use the unused half
of the 256-frame pool when only one pair is active. New admissions return
to the lower limit while multiple pairs are active. Previously accepted
frames remain in order. Static registry size stays at 467,296 bytes.
The extra counter in the later diagnostic is separate. Touching additional
pages may increase RSS even when the static allocation stays unchanged.

| Host | IP / limit | Mbit/s | Mean / peak CPU % | RSS peak MiB | Missing | Peak slots | First fallback sample s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | ipv6 / 128 | 41.9257 | 13.94 / 15.88 | 40.30 | 0 | 128 | 5.03 |
| Apple Silicon | ipv6 / 256 | 41.9439 | 10.63 / 11.76 | 40.52 | 0 | 247 | — |
| Apple Silicon | ipv4 / 256 | 41.9391 | 12.66 / 15.27 | 40.59 | 0 | 191 | — |
| Apple Silicon | ipv4 / 128 | 40.5673 | 15.63 / 22.72 | 39.66 | 118 | 128 | 32.23 |
| Intel | ipv6 / 128 | 41.9438 | 40.15 / 49.01 | 29.60 | 0 | 122 | — |
| Intel | ipv6 / 256 | 41.9411 | 37.91 / 49.77 | 31.37 | 0 | 256 | 54.0 |
| Intel | ipv4 / 256 | 41.9425 | 43.34 / 55.77 | 30.14 | 0 | 256 | 56.01 |
| Intel | ipv4 / 128 | 41.9434 | 54.75 / 88.34 | 31.32 | 0 | 128 | 13.01 |

Apple Silicon's two single-pair trials at the larger limit completed
at target speed, with no fallback. In the 128-frame IPv4 trial the
system-wide UDP full-buffer counter rose by 118, equal to the missing
count. The counter alone cannot name a socket. Intel's 256-frame
IPv4 peak at 5–10 s preceded its fallback. Enlarging the queue does
not explain or solve all CPU peaks.

### Dispatcher batches and the cost of the same work

[Instrumented Intel repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49669054203).
The [dispatcher counters](../../tool/fixtures/intel_attribution/channel_batches.py)
count datagrams already returned in one ReadMultiBuffer. The last column
estimates how many calls would suffice if each such return were split
into chunks of at most eight, without waiting to accumulate new data.
Each row includes one proof packet in addition to the 245,760 data packets.
The CPU column uses forwarding time after removing the generator and verifier.

| IP / limit | Mbit/s | CPU mean / peak % | RSS peak MiB | Overflows | Singletons | Hypothetical calls / 245,761 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ipv6 / 128 | 41.9074 | 74.54 / 116.38 | 31.55 | 1 | 12,827 | 51,924 |
| ipv6 / 256 | 41.9428 | 71.95 / 89.95 | 32.72 | 0 | 16,568 | 56,074 |
| ipv4 / 256 | 41.9435 | 69.33 / 89.33 | 31.38 | 1 | 12,493 | 52,078 |
| ipv4 / 128 | 41.9428 | 63.67 / 82.99 | 30.82 | 1 | 12,107 | 51,647 |

All packets arrived. The 116.38% IPv6 peak covers a 38 ms tail.
The maximum over full windows for this arm was 99.61%. Each observed
fallback in this repeat corresponded to a recorded queue overflow.
IPv6 at 256 slots reached 89.95% across a full interval with zero overflows.

| Same IPv6 association | CPU % | HEV % included | Native heads | Mean / p90 µs per group | Independent socket / hash µs | GC CPU ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Window 2 | 89.95 | 15.44 | 2,228 | 991 / 2,570 | 1,173 / 2,797 | 75.95 |
| Window 12 | 51.99 | 8.41 | 2,047 | 282 / 562 | 807 / 2,434 | 41.58 |

The [per-window join](evidence/sustained-2026-12-16/macos-dispatch.csv)
uses group completion times and cross-checks the later sender snapshot.
Native heads count actual sends. They are an imperfect proxy for wakeups.
Before fallback, the Pearson correlation of CPU and head count was 0.937
in the first Intel run (35 windows) and 0.287 in the repeat (18 windows).
The respective correlations with time to send a group were 0.903 and
0.866. Independent fixed work also became more expensive in the repeat.
Those controls support a runner contribution. They cannot assign all
of the extra CPU to the runner. The GC difference is too small to
explain the jump. No CPU adjustment or discarded peak is used for grading.

To reproduce the last table, give [dispatch_windows.py](../../tool/fixtures/intel_attribution/dispatch_windows.py)
an output directory and one `run:artifact_directory` per architecture.
It revalidates the original decisions and log hashes, keeps mixed windows
and reports the correlations separately for windows before fallback.

### Go scheduling with unchanged queue capacity

[Same executable per architecture](https://github.com/XIIIFOX/flutter_vless/actions/runs/49672309433).
A fresh process used the default Go scheduling limit or one P. Each
sample verified the effective setting, GOGC 100, a 192 MiB soft limit
and queue mode 2. Each arm delivered all 245,760 packets. The staged
order was IPv6 default then one P, followed by IPv4 one P then default.
CPU includes HEV. Raw peak includes any fractional last interval.

| Host | Family | P | Mbit/s | Mean % | Peak full windows % | Raw peak % | Peak RSS MiB | Queue overflow |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | IPv6 | 3 | 41.9417 | 12.42 | 13.88 | 13.88 | 41.22 | 0 |
| Apple Silicon | IPv6 | 1 | 41.9353 | 13.75 | 19.01 | 111.02 | 39.48 | 1 |
| Apple Silicon | IPv4 | 1 | 41.9439 | 10.71 | 12.41 | 12.41 | 39.12 | 0 |
| Apple Silicon | IPv4 | 3 | 41.9430 | 13.04 | 14.61 | 14.61 | 40.61 | 0 |
| Intel | IPv6 | 4 | 41.9333 | 62.96 | 79.34 | 184.07 | 31.07 | 1 |
| Intel | IPv6 | 1 | 41.9421 | 49.88 | 71.88 | 71.88 | 31.39 | 0 |
| Intel | IPv4 | 1 | 41.9438 | 40.30 | 56.96 | 56.96 | 29.86 | 0 |
| Intel | IPv4 | 4 | 41.9367 | 50.24 | 70.65 | 76.23 | 30.47 | 0 |

The large Apple Silicon IPv6 one-P and Intel IPv6 default raw peaks
lasted 1.89 and 2.19 ms respectively. The former fell back at about
21 seconds and the latter at 28 seconds. Keep both failed trials.
Intel IPv4 stayed on the queue in both runs. Using one P reduced its
mean by 9.94 percentage points and lowered the peak across full windows
from 70.65% to 56.96%. Both still exceeded 50%. CPU savings on one flow
cannot establish that restricting unrelated streams and encryption to
the same [Go scheduling limit](https://go.dev/blog/container-aware-gomaxprocs)
would be beneficial. No defaults were changed.

### One wait for a free slot

[Mac queue pressure and Go pauses](https://github.com/XIIIFOX/flutter_vless/actions/runs/49674091041)
uses `619980a7` with the default Go scheduler. Mode 3 allows one retry
when the only confirmed pair occupies all 256 slots. Before waiting,
it releases the Go close lock, checks the generation again and tests
for free space. The writer remains serialized. A condition wait releases
the registry mutex. The reader can drain and close can proceed. The
writer checks token lifetime, occupancy, other active pairs, and whether
a real wakeup is now required before sending. The wait budget rearms after
occupancy falls to 128. No recovery of a previously disabled channel
is attempted. The extra bookkeeping is 128 bytes.

* `queue_retries` counts retry invitations. Space can become available
  before the second cgo call, so not every retry requires a wait.
* `queue_waits` counts actual waits. A wait ends in resumed admission,
  fallback after timeout, or cancellation. Sum those outcomes across
  the full trial. A wait may span a sample boundary.
* `queue_expired` separately records ETIMEDOUT. The reader may already
  have freed space when the writer regains the mutex. The requested
  2 ms deadline cannot bound scheduling and lock reacquisition time.
  The measured wait excludes the gap between cgo calls.

On the development host, each of ASan/UBSan and TSan observed 16 of 16
ordered resumes across the real full-queue test. Without a reader, waits
lasted 2.66 and 2.14 ms. A forced expiry with a free slot tested the
distinction between expiry and fallback. The Go race detector covered a
competing sender and close. These controls use test sockets only.

| Host | Family / mode | Mbit/s | Mean % | Peak full windows % | Raw peak % | RSS peak MiB | Max gap ms | Missing | Waits / overflows |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | IPv6 / 2 | 41.9376 | 13.17 | 14.44 | 147.31 | 40.75 | 94.28 | 0 | 0 / 0 |
| Apple Silicon | IPv6 / 3 | 41.9364 | 13.00 | 17.84 | 17.84 | 40.59 | 51.78 | 0 | 0 / 0 |
| Apple Silicon | IPv4 / 3 | 41.9441 | 10.38 | 14.35 | 14.35 | 40.42 | 53.77 | 0 | 0 / 0 |
| Apple Silicon | IPv4 / 2 | 40.5573 | 13.75 | 20.67 | 20.67 | 40.47 | 1003.19 | 1 | 0 / 1 |
| Intel | IPv6 / 2 | 41.9439 | 32.77 | 51.86 | 51.86 | 30.15 | 60.61 | 0 | 0 / 0 |
| Intel | IPv6 / 3 | 41.9429 | 65.61 | 114.55 | 114.55 | 30.93 | 108.14 | 0 | 1 / 1 |
| Intel | IPv4 / 3 | 41.9428 | 38.40 | 53.22 | 53.22 | 29.01 | 27.26 | 0 | 0 / 0 |
| Intel | IPv4 / 2 | 41.9433 | 52.03 | 67.02 | 67.02 | 29.13 | 36.36 | 0 | 0 / 0 |

The two Apple Silicon mode 3 arms and Intel IPv4 mode 3 never filled
the pool. They cannot demonstrate any saving from a wait. Intel IPv6
mode 3 filled it during seconds 20–25. The writer resumed once after
1.112 ms, then exhausted the pool again before rearming. The fallback
continued for the rest of the run. The same interval contained 84.14 ms
of reported Go GC CPU and reached 114.55% forwarding CPU. Independent
socket and hash work increased from 609 and 1,465 µs to 1,461 and
3,536 µs. Both the changed path and the environment matter. GC CPU
was about 1.68 percentage points in that interval.

[Go runtime histograms](https://pkg.go.dev/runtime/metrics) are process-wide
cumulative counters. The [collector](../../tool/fixtures/intel_attribution/channel_latency.py)
checks actual bucket boundaries before taking upper-tail counts and
rejects decreasing bucket deltas. There were no recorded GC stop-the-world
pauses or runnable-delay observations of 16.777216 ms or longer on Intel
in this comparison. These observations cannot exclude an individual
thread stall. Runnable samples do not measure datagram latency.

The Apple Silicon IPv6 mode 2 raw peak lasted 1.76 ms. The more serious
IPv4 mode 2 result combines a verification gap of 1,003.187 ms near second
40 and one packet missing around second 52. The fast path had already
fallen back by the latter event. The independent timer was late in both
periods. The system-wide full-buffer counter rose by one. Its scope is
insufficient to attribute the loss to a particular socket.

[Reconstruction from the pinned archive](evidence/sustained-2026-12-16/macos-gap.json)
places the verification gap after 160,656 packets. It ended by 40.264561 s.
Independent timer delays overlapped at least 943.46 ms of the gap. That
process also completed two work checks inside it. The evidence cannot
establish a complete VM freeze. The first fallback sample was at 41.006360 s.
All 152,542 queued datagrams drained.

The sole missing ID, 213,549, belonged to a group sent between 52.188977
and 52.192383 s on the native path. Only 0.88 ms of the send group overlaps
a late timer event. The exact drop time is unknown. After removing setup,
Xray counted 245,760 successful writes, HEV read 245,759 packets and the
bridge forwarded 245,759. The missing packet falls between the successful
write and the HEV read counter. Neither interval contained a recorded
GC pause of 1.048576 ms or longer. Run [mac_gap_evidence.py](../../tool/fixtures/intel_attribution/mac_gap_evidence.py)
with the ARM artifact ZIP, the saved JSON and `--check` to replay the bounds.

### Comparing wakeups after one and 32 free frames

[Wake threshold comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/49676865281)
at `5130f531` used the same maximum wait and storage as mode 3. Mode 4
signals after the reader frees 32 slots. At timeout the sender can continue
if even one slot is free. The local ASan/UBSan and TSan checks each
exercised 16 ordered wakeups. The Go race suite also passed. In Actions
the order was IPv6 mode 3, IPv6 mode 4, IPv4 mode 4, IPv4 mode 3.

| Host | Family / mode | Mbit/s | Mean % | Peak full windows % | Raw peak % | RSS peak MiB | Max gap ms | Missing | Waits / overflows |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | IPv6 / 3 | 41.9433 | 12.74 | 14.61 | 14.61 | 40.83 | 94.41 | 0 | 0 / 0 |
| Apple Silicon | IPv6 / 4 | 41.9440 | 12.20 | 13.13 | 13.13 | 40.77 | 76.12 | 0 | 0 / 0 |
| Apple Silicon | IPv4 / 4 | 41.9432 | 13.16 | 14.47 | 14.47 | 40.72 | 48.59 | 0 | 0 / 0 |
| Apple Silicon | IPv4 / 3 | 41.9432 | 13.69 | 16.36 | 16.36 | 40.67 | 110.24 | 0 | 1 / 1 |
| Intel | IPv6 / 3 | 41.9357 | 69.03 | 82.97 | 118.35 | 30.92 | 71.13 | 0 | 1 / 1 |
| Intel | IPv6 / 4 | 41.9435 | 59.90 | 83.29 | 83.29 | 30.01 | 130.10 | 0 | 0 / 0 |
| Intel | IPv4 / 4 | 41.9433 | 56.69 | 75.67 | 75.67 | 29.99 | 46.98 | 0 | 0 / 0 |
| Intel | IPv4 / 3 | 41.9423 | 67.30 | 93.10 | 93.10 | 31.03 | 90.47 | 0 | 1 / 1 |

Every run delivered 245,760 packets in order. **None of the four mode 4
runs reached a wait**. Their queue peaks were 255, 199, 109 and 166 frames
in table order. These comparisons cannot demonstrate that changing the
wakeup threshold helps. Mode 3 fell back in three runs despite resuming
once. This fails the queue test even when the ordinary socket subsequently
delivers every packet.

On Intel 44 of 48 full intervals reached at least 50% CPU. The 118.35%
reading covers a final 6.26 ms. The full-window maximum was 93.10% in
IPv4 mode 3, with 36.95 ms of Go GC CPU. Even the two Intel arms that
stayed on the fast path failed in 21 of 24 full intervals. Their peak
windows recorded 157.07 and 35.73 ms of Go GC CPU. Neither a full queue
nor GC alone explains the persistent excess. On Apple Silicon the upper
bound in this set of minute-long samples was 16.36%.

The updated receiver and [reporter](../../tool/fixtures/intel_attribution/report_udp_comparison.py)
reject reordered packets even if all IDs were verified and the stored
trial claims success. A regression injects one reversal with unchanged
volume. Replaying all 68 saved trials across the Mac comparisons found
no changed outcomes. The controls remain private to the harness.

### Where grouping UDP reads can save time

Two loopback microbenchmarks ran on arm64 with Go 1.27.3. Neither used
a tunnel. The [socket test](../../tool/fixtures/intel_attribution/receive_probe/socket.go.in)
counts user and system time on the reader thread with eight 1,280-byte
datagrams per burst, 2,048 bursts per trial and five rotations.
[All socket rows](evidence/sustained-2026-12-16/darwin-socket.csv)
include an exploratory first pass. The table uses only attempt two,
with the cgo destination pointing to the whole frame array, and groups
preloaded before each read. Each attempt verified 1,638,400 datagrams.

| Reader µs per packet, median | ReadFrom | ReadFromUDPAddrPort | Read | RawConn up to 8 | cgo up to 8 |
| --- | ---: | ---: | ---: | ---: | ---: |
| IPv4 | 1.988 | 1.924 | 1.717 | 1.741 | 1.812 |
| IPv6 | 1.872 | 1.854 | 1.678 | 1.657 | 1.774 |

The [pipe test](../../tool/fixtures/intel_attribution/receive_probe/pipe.go.in)
adds Xray's copy loop, activity updates, pipe, receiving goroutine and
byte verification. A separate child sends 768 groups of eight at
512 groups/s. Only the receiver process contributes CPU. The parent
uses GOMAXPROCS 3. Three variants rotate across six repetitions per
IP family. Medians from [36 partial tests](evidence/sustained-2026-12-16/darwin-pipe.csv)
cover 221,184 verified packets. The 1.5 s clock includes the first
wait and last drain. All measured rates of 41.92581–41.92947 Mbit/s
are **below** the 41.93 threshold. These runs cannot pass the rate or
duration target.

| Family | Original CPU % | Read CPU % | Read up to 8 CPU % | Original pipe writes | Grouped writes |
| --- | ---: | ---: | ---: | ---: | ---: |
| IPv4 | 12.256 | 10.662 | 7.223 | 6,144 | 832 |
| IPv6 | 10.782 | 9.447 | 6.591 | 6,144 | 806 |

Each syscall still reads one datagram. Grouping data already available
can cut transfers between goroutines. The result only motivates a
controlled test with HEV. It gives no estimate for the iPhone WS/TLS
leg or for ordinary UDP with source filtering. To reproduce, point
`MOBILE` at a private, pre-experiment mobile module with the
`676eaf66f8f0` Core replacement. Use absolute paths and a fresh output directory.

```sh
set -eu
mkdir "$OUT"
for name in socket pipe; do
  cp "tool/fixtures/intel_attribution/receive_probe/$name.go.in" "$OUT/$name.go"
  (cd "$MOBILE" && GOWORK=off go build -mod=readonly -o "$OUT/$name" "$OUT/$name.go")
  "$OUT/$name" > "$OUT/$name.csv"
done
```

### Restricted receive experiment

The [reader](../../tool/fixtures/intel_attribution/freedom_batch.go.in)
is compiled into the private Mac SDK. Activation requires
`FV_MAC_READ8=1`, a complete loopback UDP redirect matching the dial
destination and socket wrapper, a nonblocking UDP socket bound to that
loopback address and no final source rules. If the original reader
uses a source address for attribution or filtering, it remains in use.
Both arms keep immediate SOCKS response groups. The candidate makes a
single pipe write for up to eight ready datagrams. It waits in the Go
poller only before the first datagram and retains any successful prefix
on error. Each packet still contributes its own length to the original
Xray counter.

[Integrated loopback controls](evidence/sustained-2026-12-16/darwin-pipe-integrated.csv)
repeated the same 768-burst pipe test with the patched
`freedom.NewPacketReader` and an actual `stat.CounterConnection`. Each
condition ran in a new process. Order alternated between six pairs per
family. All 147,456 payloads passed, including original byte counters.
CPU dropped in all twelve pairs. Median CPU changed from 10.736% to
6.221% on IPv4 and from 11.623% to 6.542% on IPv6. Median pipe writes
fell from 6,144 to 848.5 and 803 respectively. Including the same initial
wait and drain, rates were 41.92557–41.92950 Mbit/s. These are partial
observations of the receiving side only.

Run `python3 -B tool/fixtures/intel_attribution/test_freedom_batch.py "$ROUTING"`
against the generated Mac SDK with Go 1.27.3 and a populated module
cache. It runs both modes, the real dialer, both families, counter
checks, fallback, closure, deadline and prefix tests with the race
detector on the freedom package. For the hosted comparison use
`macos_udp_queue_relief=read8-single`. Require nonzero grouped reads,
zero errors and a match between the read, dispatch and sent counts
including the setup packet. At most one read may still be waiting for
the next packet on this single association.

### Hosted Mac comparisons of grouped writes and reads

Each row is one minute of offered UDP. Five-second coverage and raw
peaks include unsuccessful experiments. A fallback is a failure of the
candidate channel even if every byte was received. See the [trial
verdicts](evidence/sustained-2026-12-16/macos-trials.csv), [intervals](evidence/sustained-2026-12-16/macos-intervals.csv)
and [dispatcher, queue and worker counts](evidence/sustained-2026-12-16/macos-dispatch.csv).
Compare within a run and architecture. The virtual hosts and scheduler
costs vary considerably across runs.

* [49686034004](https://github.com/XIIIFOX/flutter_vless/actions/runs/49686034004)
  tested immediate SOCKS groups with one Go P.
* [49686039802](https://github.com/XIIIFOX/flutter_vless/actions/runs/49686039802)
  tested the same code with the default number of Go Ps.
* [49687229073](https://github.com/XIIIFOX/flutter_vless/actions/runs/49687229073)
  tested up to eight ready reads in front of grouped writes with one P.

| Run, host, IP and mode | Mbit/s | CPU mean / full peak / raw peak % | Full ≥50% of 12 | Peak RSS MiB | Max gap ms | Lost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 49686034004 arm64 ipv6-borrow | 41.9355 | 10.30 / 11.34 / 11.34 | 0 | 39.53 | 71.67 | 0 |
| 49686034004 arm64 ipv6-grouped | 41.9416 | 8.95 / 10.12 / 61.56 | 0 | 39.17 | 47.07 | 0 |
| 49686034004 arm64 ipv4-grouped | 41.9439 | 9.78 / 10.90 / 10.90 | 0 | 39.31 | 71.29 | 0 |
| 49686034004 arm64 ipv4-borrow | 40.5393 | 16.83 / 29.18 / 29.18 | 0 | 39.56 | 425.79 | 51 |
| 49686034004 x86_64 ipv6-borrow | 40.5730 | 58.24 / 83.19 / 83.19 | 9 | 31.38 | 90.35 | 14 |
| 49686034004 x86_64 ipv6-grouped | 41.9433 | 60.35 / 74.97 / 74.97 | 8 | 30.98 | 76.87 | 0 |
| 49686034004 x86_64 ipv4-grouped | 39.9292 | 69.51 / 89.30 / 89.30 | 10 | 36.07 | 878.36 | 816 |
| 49686034004 x86_64 ipv4-borrow | 40.5004 | 75.49 / 92.16 / 92.16 | 12 | 38.23 | 131.34 | 335 |
| 49686039802 arm64 ipv6-borrow | 41.9413 | 13.75 / 18.62 / 18.62 | 0 | 40.78 | 78.05 | 0 |
| 49686039802 arm64 ipv6-grouped | 41.9436 | 11.25 / 16.40 / 16.40 | 0 | 40.20 | 54.34 | 0 |
| 49686039802 arm64 ipv4-grouped | 41.9412 | 9.90 / 12.66 / 12.66 | 0 | 40.33 | 67.09 | 0 |
| 49686039802 arm64 ipv4-borrow | 41.9436 | 13.61 / 17.28 / 17.28 | 0 | 40.22 | 390.00 | 0 |
| 49686039802 x86_64 ipv6-borrow | 40.4885 | 47.76 / 68.49 / 68.49 | 3 | 31.29 | 690.05 | 387 |
| 49686039802 x86_64 ipv6-grouped | 41.9424 | 41.74 / 51.15 / 51.15 | 1 | 29.73 | 32.80 | 0 |
| 49686039802 x86_64 ipv4-grouped | 41.9426 | 49.45 / 58.81 / 58.81 | 6 | 31.54 | 69.17 | 0 |
| 49686039802 x86_64 ipv4-borrow | 40.5569 | 50.92 / 80.32 / 80.32 | 6 | 31.63 | 100.07 | 41 |
| 49687229073 arm64 ipv6-grouped | 41.9438 | 9.20 / 10.95 / 10.95 | 0 | 39.02 | 96.77 | 0 |
| 49687229073 arm64 ipv6-read8 | 41.9385 | 9.42 / 11.60 / 57.08 | 0 | 38.94 | 68.84 | 0 |
| 49687229073 arm64 ipv4-read8 | 41.9428 | 8.68 / 10.33 / 10.33 | 0 | 39.08 | 62.21 | 0 |
| 49687229073 arm64 ipv4-grouped | 40.4999 | 12.22 / 18.41 / 18.41 | 0 | 38.75 | 644.72 | 330 |
| 49687229073 x86_64 ipv6-grouped | 41.9439 | 24.96 / 29.55 / 29.55 | 0 | 30.08 | 52.54 | 0 |
| 49687229073 x86_64 ipv6-read8 | 40.5112 | 30.40 / 45.89 / 45.89 | 0 | 34.44 | 1047.76 | 235 |
| 49687229073 x86_64 ipv4-read8 | 41.9436 | 30.43 / 49.15 / 49.15 | 0 | 32.36 | 117.08 | 0 |
| 49687229073 x86_64 ipv4-grouped | 41.9437 | 31.63 / 49.51 / 49.51 | 0 | 31.67 | 60.57 | 0 |

In the first two runs only the arm64 IPv6 comparisons remained on
the queue throughout both arms. With one P, GC CPU across the full
intervals went from 234 to 55 ms. With the default limit it went from
269 to 72 ms. The two arm64 IPv6 raw peaks above 50% in the table
lasted 1.378 and 1.789 ms respectively. They remain failed samples.
Neither one proves sustained saturation. On Intel the third run stayed
below 50% in every interval, but the IPv6 candidate missed 235 packets
and stalled. Its IPv4 candidate switched to the fallback. No condition
here qualifies the proposed implementation for release.

### Where the drops occurred

[Per-trial packet balances](evidence/sustained-2026-12-16/macos-losses.csv)
are reconstructed by [channel_losses.py](../../tool/fixtures/intel_attribution/channel_losses.py).
The script reconciles Xray payload and SOCKS byte counts, HEV reads, queued
and popped counts and the receiver's verified IDs. It removes the setup
reply and separates bridge control packets. The host UDP full-buffer
counter is machine-wide. A match with missing IDs supports a pressure
hypothesis but cannot identify a socket.

In the last three runs above, seven trials with missing packets had
the full Xray volume. All seven lost data between a successful SOCKS
write and HEV receiving the datagram. The other loss was 335 packets
on Intel IPv4 in 49686034004. Already at the Xray byte counter only
245,425 of 245,760 were present. Every one of those 245,425 was
subsequently verified. A queue downstream cannot repair that input loss.
The [original single gap](evidence/sustained-2026-12-16/macos-gap.json)
and an older 118-packet case lacking dispatcher telemetry are retained
in separate rows.

In 49686039802 Intel IPv6, the queue hit its cap by 24.000 s, long
before the missing group range at 47.390–47.477 s. The IPv4 control
failed over by 10.006 s and lost 41 packets from groups sent at
45.974–45.987 s. Once the registry refused a full queue, the sender
kept using the native socket for the rest of that association. On
IPv4 even the grouped arm wrote 239,215 payloads outside the channel.
It delivered every packet but could not establish grouped performance.

The 1,047.76 ms verification gap in the 49687229073 Intel IPv6
candidate was in the second sampling interval. Sending group 2,861
took 1,228.76 ms from 5.879674 to 7.108432 s. The independent timer
was overdue for 1,215.80 ms of that operation. GC CPU between the
surrounding snapshots at 5.002 and 7.138 s was 5.18 ms. The sender
trace bounds the 235 missing IDs to groups sent at 7.112728–7.124685 s.
This points to substantial runner interference plus loss under socket
pressure. The exact start and end of the receiver gap are unknown.
Neither a timer overlap nor a low GC CPU total identifies the sole cause.

### Restoring the queue after native delivery

The [diagnostic bridge](../../tool/fixtures/intel_attribution/spill_sdk.py)
uses the same 256-slot pool and one sending goroutine per association.
At capacity, a confirmed channel temporarily sends datagrams on the
existing native socket. Grouped and scalar admission to the queue
remains suspended while any native tail is unconfirmed. The reader
consumes the original head and queued prefix first. Then HEV reads the
native tail. The [registry](../../tool/fixtures/intel_attribution/spill.c.in)
checks both the count and SHA-256 over lengths and bytes, in order, at
the last acknowledgement. Only a complete match on the same live pair
can restore the queue. Neither an empty read nor a timer can restore it.
A lost packet leaves a deficit. A malformed tail, failed send or retired
token prevents resuming that queue. There is no retransmission.

The initial diagnostic version adds 3,512 bytes of static storage, keeping
the registry within 464 KiB on both Mac architectures. It allocates no new
payload buffer. C tests exercise multiple saturations, two associations,
in-flight acknowledgements and closes, reordered, truncated, lost, merged
and corrupted frames, and both initial and later send failures. Go tests
verify four cycles of 257 accepted packets and seven native continuations
per cycle followed by renewed grouping on the same socket. Repeat with
`python3 -B tool/fixtures/intel_attribution/test_spill_registry.py` and
`--thread`, and run the Go group tests above on the generated SDK.

The candidate requires zero permanent fallbacks. Each temporary episode
must be reconciled, including successful sends, confirmed receives and
recovery. A run with zero incidents establishes only the unpressured
path. Neither an incomplete episode nor unexplained writes qualify.


In [49689588950](https://github.com/XIIIFOX/flutter_vless/actions/runs/49689588950)
all eight trials delivered exactly 245,760 packets. Both `ipv4-read8`
controls permanently left the queue on the first overflow. None of the
four `spill` trials reached the 256-packet limit. They passed their
short checks without using the recovery mechanism. No CPU improvement
can be attributed to recovery here.

The first 5.002 s of Intel `ipv6-read8` reached 58.26% CPU. GC used
4.56 ms of CPU, about 0.09 percentage points of one core. The hottest
later full window was 45.03%. Compared with the median of those eleven
later windows, the first window used 5,866 vs 3,584 grouped read calls,
2,544 vs 466 scalar packets, and 734 vs 406 native heads per second.
Generator CPU rose from a median 14.36% to 21.93%, sink CPU from
8.16% to 12.29%. Those two threads are already excluded from the
reported tunnel CPU. Whole-process system time increased from 41.60%
to 68.04%. More fragmentation and wakeups coincided with the peak.
This cannot distinguish slower system calls on the host from costs
incurred by the tunnel.

[49692446568](https://github.com/XIIIFOX/flutter_vless/actions/runs/49692446568)
uses `spill-pressure` instead of `spill-single` on both architectures.
With `FV_MAC_PRESSURE64=1`, one confirmed pair admits 64 queued packets
in both arms. Multiple pairs still use the existing 128 per association.
The diagnostic limit cannot discard a previously admitted prefix or
change the physical pool. Both variants use one Go P, immediate groups,
up to eight ready reads and identical deadlines. Only the candidate
adds `FV_MAC_SPILL=1`. Its pressure test requires at least one confirmed
recovery. The control keeps the original permanent fallback. An inactive
path, an unresolved episode or an unexercised candidate fails the test
even if all numbered datagrams arrive.

| Run, host, IP and mode | Mbit/s | CPU mean / full peak / raw peak % | Full ≥50% of 12 | Peak RSS MiB | Max gap ms | Lost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 49689588950 arm64 ipv6-read8 | 41.9421 | 9.77 / 11.80 / 32.34 | 0 | 38.94 | 82.11 | 0 |
| 49689588950 arm64 ipv6-spill | 41.9428 | 8.87 / 10.40 / 10.40 | 0 | 38.84 | 52.21 | 0 |
| 49689588950 arm64 ipv4-spill | 41.9371 | 10.46 / 11.96 / 11.96 | 0 | 38.97 | 58.13 | 0 |
| 49689588950 arm64 ipv4-read8 | 41.9422 | 12.50 / 15.54 / 15.54 | 0 | 39.22 | 92.89 | 0 |
| 49689588950 x86_64 ipv6-read8 | 41.9437 | 37.82 / 58.26 / 58.26 | 1 | 29.43 | 63.55 | 0 |
| 49689588950 x86_64 ipv6-spill | 41.9402 | 31.73 / 43.48 / 43.48 | 0 | 28.80 | 108.50 | 0 |
| 49689588950 x86_64 ipv4-spill | 41.9418 | 31.65 / 42.86 / 42.86 | 0 | 28.93 | 40.81 | 0 |
| 49689588950 x86_64 ipv4-read8 | 41.9429 | 32.79 / 48.15 / 48.15 | 0 | 31.23 | 71.63 | 0 |
| 49692446568 arm64 ipv6-read8/pressure64 | 41.9440 | 11.89 / 14.07 / 14.07 | 0 | 38.61 | 86.89 | 0 |
| 49692446568 arm64 ipv6-spill/pressure64 | 41.9417 | 9.74 / 11.58 / 11.58 | 0 | 38.70 | 75.95 | 0 |
| 49692446568 arm64 ipv4-spill/pressure64 | 41.9413 | 9.42 / 10.89 / 10.89 | 0 | 38.73 | 57.62 | 0 |
| 49692446568 arm64 ipv4-read8/pressure64 | 41.6762 | 13.39 / 16.23 / 23.55 | 0 | 38.53 | 784.70 | 0 |
| 49692446568 x86_64 ipv6-read8/pressure64 | 41.9428 | 35.30 / 46.25 / 46.25 | 0 | 29.97 | 93.38 | 0 |
| 49692446568 x86_64 ipv6-spill/pressure64 | 41.9409 | 25.12 / 32.67 / 32.67 | 0 | 28.75 | 26.86 | 0 |
| 49692446568 x86_64 ipv4-spill/pressure64 | 40.5689 | 37.56 / 54.74 / 54.74 | 1 | 31.37 | 89.99 | 126 |
| 49692446568 x86_64 ipv4-read8/pressure64 | 40.5701 | 42.20 / 58.74 / 58.74 | 4 | 34.00 | 77.27 | 8 |

| 64-slot candidate | Started / resumed | Native sent / seen | Peak pending | Final pending |
| --- | ---: | ---: | ---: | ---: |
| Apple Silicon IPv6 | 59 / 59 | 2,987 / 2,987 | 199 | 0 |
| Apple Silicon IPv4 | 93 / 93 | 4,316 / 4,316 | 191 | 0 |
| Intel IPv6 | 9 / 9 | 609 / 609 | 107 | 0 |
| Intel IPv4 | 35 / 34 | 40,338 / 40,212 | 519 | 126 |

Intel IPv4 explains the limit of rearming. The [packet balances](evidence/sustained-2026-12-16/macos-losses.csv)
show full Xray and SOCKS volume. HEV consumed every one of the
182,011 local packets. The missing 126 datagrams were in five ranges
between IDs 210,152 and 210,433 sent around 51.339–51.376 s. The peak
native backlog was 519. The machine-wide full-buffer counter rose by
126. This is consistent with receive buffer pressure. The 126 remaining
unconfirmed datagrams prevented a false restart, correctly leaving
the queue closed. The final window used 20,456 scalar writes despite
no further loss. One cannot infer that raising the nominal admission
limit will always prevent the same downstream loss.

The [11th interval](evidence/sustained-2026-12-16/macos-dispatch.csv)
included the missing packets and 15,759 scalar sends. HEV CPU rose from
7.18% in the preceding interval to 15.19%. GC CPU was 2.62 ms across
5.002 seconds. The 89.99 ms maximum gap describes delivery during
the stream. The speed denominator includes a roughly two-second wait
after the last send for the missing packets. Intel IPv4 control lost
eight earlier in its own run. In the Apple Silicon IPv4 control, all
packets arrived but even the sender took 60.382 s. All four pressure
controls abandoned the channel. Both Actions runs failed overall.
These are short tests of a private forwarding bridge with one association
and a loopback redirect. They do not measure an installed VPN extension
or the stock library.

### Limiting the native backlog

The [reader stall reproduction](../../tool/fixtures/intel_attribution/spill_guard_test.c.in)
uses a pair of connected loopback sockets on the arm64 development host.
It confirms a 524,288-byte receive buffer with `getsockopt`, drains the
wakeup packet, holds a 64-packet prefix, and attempts 519 native writes
of 1,290 bytes each. The 519-packet burst is based on the peak outstanding
count on Intel. The local test deliberately stops the reader, so timings
and the exact number of dropped packets need not match the hosted run.

The [optional guard](../../tool/fixtures/intel_attribution/spill.c.in)
activates with `FV_MAC_SPILL_GUARD=1` on top of mode 2 and native spill.
It refuses to send the next packet immediately when the unconfirmed
count reaches 128. It releases the Go close lock while retaining writer
serialization. A condition wait releases the registry mutex until the
reader reaches 64 pending packets, the registration changes, or the
remaining budget expires. The writer checks both tokens before continuing.
There is no timer-based acknowledgement. The existing digest and packet
count still decide whether the queue can reopen.

The requested waits share 20 ms per episode. Observed time includes
the return to the registry mutex, which can run late. Expiry allows
normal counted native sends again and fails the protection check.
The guard adds 240 bytes of static storage in this test build for a
total of 471,256 bytes on each architecture. There is no larger packet
pool. The 128-packet trigger is experimental and depends on the receiver.
It cannot guarantee delivery during a longer stall.

| Local loopback case | Native writes | Read | Missing | Waits | Wait ms ASan/UBSan / TSan |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reader stopped, guard off | 519 | 391 | 128 | 0 | 0 / 0 |
| Reader drains 64 at each guard | 519 | 519 | 0 | 7 | 0.826 / 1.181 |
| Reader stopped past budget | 519 | 391 | 128 | 1 | 25.767 / 22.700 |

Both sanitizer runs used registry SHA-256
`b0070b39fb250d71b30233bd21f7eedfedbb267fc81ccd71e20960999a1549f6`.
The original reproduction, the recovery case and the prolonged stall
are all necessary. The control demonstrates that a successful send
can still lose data. The middle case requires a reader making progress.
The last case preserves a real failure. The [Go race test](../../tool/fixtures/intel_attribution/guard_bridge_test.go.in)
also covers release, budget expiry and close while the writer waits.
Use the C and Go commands above, then
`python3 -B tool/fixtures/intel_attribution/test_spill_sdk.py "$MAC_ROUTING"`
to check the startup flags and initial telemetry in fresh processes.

### Matched guard comparison

[Actions 49695860996](https://github.com/XIIIFOX/flutter_vless/actions/runs/49695860996)
ran `macos_udp_queue_relief=spill-guard`. Both sides used the same
reduced 64-slot limit, native spill, grouping, ready reads and one Go P.
For this profile the guard must actually wait, release normally without
expiry or cancellation, and keep the peak pending count at 128. These
checks are independent of final delivery, CPU and successful rearming.

| Run, host, IP and mode | Mbit/s | CPU mean / full peak / raw peak % | Full ≥50% of 12 | Peak RSS MiB | Max gap ms | Lost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 49695860996 arm64 ipv6-spill/pressure64 | 41.9413 | 8.49 / 12.05 / 33.46 | 0 | 38.95 | 46.77 | 0 |
| 49695860996 arm64 ipv6-guard/pressure64 | 41.9401 | 10.30 / 13.04 / 13.04 | 0 | 38.69 | 83.29 | 0 |
| 49695860996 arm64 ipv4-guard/pressure64 | 41.9379 | 8.70 / 10.56 / 10.56 | 0 | 38.94 | 72.44 | 0 |
| 49695860996 arm64 ipv4-spill/pressure64 | 41.9368 | 11.73 / 17.51 / 37.64 | 0 | 38.47 | 151.87 | 0 |
| 49695860996 x86_64 ipv6-spill/pressure64 | 41.9440 | 24.98 / 33.47 / 33.47 | 0 | 30.00 | 54.71 | 0 |
| 49695860996 x86_64 ipv6-guard/pressure64 | 41.9396 | 23.67 / 30.41 / 30.41 | 0 | 29.05 | 49.06 | 0 |
| 49695860996 x86_64 ipv4-guard/pressure64 | 40.5604 | 28.93 / 40.77 / 40.77 | 0 | 34.33 | 338.63 | 44 |
| 49695860996 x86_64 ipv4-spill/pressure64 | 40.5786 | 33.07 / 61.09 / 61.09 | 1 | 30.80 | 77.61 | 4 |

| Guard | Waits / resumed / expired | Longest ms | Peak pending | Native sent / seen | Restarts / episodes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon IPv6 | 7 / 6 / 1 | 26.34 | 178 | 4,472 / 4,472 | 81 / 81 |
| Apple Silicon IPv4 | 5 / 5 / 0 | 3.51 | 128 | 3,841 / 3,841 | 87 / 87 |
| Intel IPv6 | 1 / 1 / 0 | 1.17 | 128 | 503 / 503 | 8 / 8 |
| Intel IPv4 | 14 / 12 / 2 | 37.22 | 435 | 105,525 / 105,481 | 23 / 24 |

Only the Apple Silicon IPv4 and Intel IPv6 candidates passed all short
checks. Apple Silicon IPv6 verified every datagram after an expired
wait. Intel IPv4 still lost 44, compared with four in the unguarded
control. All 126,174 queued packets in the guarded case were popped.
The native send/receive deficit accounts for the complete loss, and
the host full-buffer delta also happened to be 44. In the control the
native peak was 396 and the final deficit was four.

The [sender measurements](evidence/sustained-2026-12-16/macos-sender.csv)
differ materially between these two Intel IPv4 trials. In the guarded
trial the longest burst took 674.06 ms at 32.070–32.744 s, with 550.02 ms
of independent timer lateness overlapping it. The maximum lag behind
the planned sending schedule reached 1,502 ms. The longest observed
verification gap was 338.63 ms. These three measurements describe
different events. The [missing IDs](evidence/sustained-2026-12-16/macos-losses.csv)
were sent later, at 35.942–35.961 s, during catch-up. In the control
the longest burst was 64.11 ms and the missing groups occurred around
35.284 and 39.284 s. The peak CPU difference cannot be isolated as a
library saving or the larger loss attributed to the guard alone.

This experiment fails the target. It shows a way for a stalled reader
to cause loss despite successful sends and explains why a short bounded
wait cannot guarantee delivery. Keep the guard off by default. A future
comparison needs matched reader delays, the ordinary admission limit,
counters upstream of the held writer, and tests for sustained backpressure
without moving loss to Xray or growing memory.

## Physical iPhone fixture 157

Apply the [previous five patches](udp-attribution-and-xray.md#reproducing-the-ios-tests)
and then [the flow delta](../../tool/fixtures/ios-owned-profile-157-flows-delta.patch)
in a clean, disposable source copy. Use the same four compilation conditions.
Build the test SDK with
`bash tool/fixtures/ios_owned_profile/build_udp_attribution_sdk.sh "$OUT" --channels`.
The SDK uses a private connected-peer tree and runs the Go race and native
channel tests before binding. Generate the HEV control and drain source as
in the preceding experiments, then run
`python3 -B tool/fixtures/ios_owned_profile/hev_channels.py "$DRAIN/source" "$ADAPTER"`.
Use `$OUT/channels/XRay.xcframework` and only the channel HEV archive
for the test extension. Verify both signatures and the extension link map.

| Build input | SHA-256 observed |
| --- | --- |
| Device Xray static library | `4756a3fa67739ca097cfa9c2dde7cb3e3b400d1ec51bf82158a0cb9242b177dd` |
| HEV device archive | `c94ab19d92f336c45b5a2cfa593ade4441be9f057a2ea5d0aa33c1ace50275e0` |
| Signed 157 extension executable | `2eb4c9c679b7ccbb2c4cbe82a0a0b4fc70acc6d4964964cab506a0282b2bd82c` |

The procedure uses only the dedicated local profile on an available phone,
with fresh TLS inputs and the preflight described in the earlier tests.
The UDP flag `--owned-udp-flows=1`, `4` or `8` selects distinct
utun-scoped sockets. Each must return its own random challenge and prove
a distinct loopback port. Groups of eight messages rotate among the clients.
The total rate stays at 4,096 packets per second. A minute gives 245,760,
61,440 or 30,720 data messages per client respectively. Verify each ID,
byte, client, per-client order and pause independently. The `peer` control
uses the same HEV adapter with no TX queue and still pays for its RX checks.
Use `queue` for the channel arm. Record `channels` in the private trial's
`hev.txt` and pass the numbered directories to `report_udp_cpu.py`.
Restore the ordinary Release app over the diagnostic app after testing.

### Lifetime and measurements

The [C registry](../../tool/fixtures/ios_owned_profile/udp_channels.c)
pairs loopback endpoints only after HEV's successful SOCKS authentication
and connected UDP association. Go registers inside RawConn.Control and
C owns a duplicate until the association closes. Per-generation tokens
prevent a reused descriptor number from receiving old data. The first
reply is a real UDP proof. A native packet wakes an idle receiver. Subsequent
frames can use bounded storage while a batch drains. A single synthetic
empty read ends a drain, and further readiness goes to the socket.
The shared pool allows 256 frames up to 1,536 bytes, 128 frames per pair
and 16 pairs. Storage measured 420,000 bytes including the lock on arm64.

A full queue disables the shortcut for that generation. Older data drains
first. A mismatched native head invalidates the pending data. Discards,
fallbacks, stale tokens, incorrect active counts and unbalanced enqueue
and dequeue totals all fail the queue check. Count one native proof per
flow in addition to the data. A successful software test alone gives no
device CPU or battery result.

Host checks cover 32,768 concurrent data packets, 1,024 EV_CLEAR wakeups
with 8,192 packets, ring saturation, descriptor reuse and concurrent close.
The C harness passed 25 repeated runs, ASan/UBSan and TSan. The Go bridge
passed four race-enabled repetitions with eight concurrent channels and
a connected-socket control. The Swift verification test exercised all
245,760 packet IDs for each flow count. The updated CPU reporter reproduced
the existing fields of all 30 earlier [phone rows](evidence/udp-attribution-2026-12-16/iphone-udp.csv).

### Immediate wait after the last packet

The HEV receiver used to count a partially filled batch as progress after
the queue had already become empty. It yielded once more, tried both sockets
again and only then waited. The [optional wait experiment](../../tool/fixtures/ios_owned_profile/hev_channels_wait.py)
requires a confirmed empty queue, functioning event subscriptions, a live
session and no pending upload, pressure or exhausted batch budget. The
SOCKS control connection is still checked before sleep. An incoming packet
starts with a real socket event once the lock has marked this receiver idle.

In the local test with the real scheduler and kqueue and a simulated lwIP
delivery, 1,024 separate arrivals triggered the following operation counts.

| Test build | Active yields | UDP reads | Control reads | Waits |
| --- | ---: | ---: | ---: | ---: |
| 157, channels | 1,024 | 2,049 | 2,049 | 1,024 |
| 158, channels-wait | 0 | 1,025 | 1,025 | 1,024 |

The test covers wakeups before and after the wait, simultaneous control
traffic, pressure, cancellation and rearming. The 15 scenarios passed,
including 50 repetitions. This demonstrates fewer socket operations on
the host. It cannot establish CPU savings on iOS. To reproduce, feed
`$ADAPTER/source` to `hev_channels_wait.py` with a fresh output directory.
Keep the same SDK and Swift sources. The archive used to sign 158 had
SHA-256 `641f00850f811bd17f63e5abebf1b0f948313d8f2f8951a93a442119099234a3`.
The corresponding extension executable was
`ec64b545d3450e0ab00337af96da3e9ba1a5db1ba5b8a1a096b5a945942fda2d`.
Use the external HEV label `channels-wait`.

### Partial send failures

The [optional follow-up patch](../../tool/fixtures/ios-owned-profile-159-sender-delta.patch)
applies after the 157 delta. The existing signed 157 and 158 binaries
predate this change. A failure during a group of eight used to omit the
successful prefix from the sender's 100 ms bins while counting it in the
total. This made a failed transfer impossible to reconcile. The new
sender captures the error before reading the clock, accounts for the
actual prefix once and exits without retrying.

[Host regression](../../tool/fixtures/ios_owned_profile/test_udp_sender.py)
applies the app patches in a temporary directory, compiles the Swift
sender and replaces only the send call with a deterministic stub.
A fourth-call failure formerly produced three sends and an empty bin
on all three flow counts. The revised sender passed 147 combinations
covering error returns, short writes and complete groups. No phone
or VPN is needed for this test.

An explicitly failed transfer with unsent packets and a sender error
can now retain its verified counts even if it ended before the first
full CPU sample. Unavailable CPU fields stay blank. The report still
rejects missing data, inconsistent bins, nonzero error codes and short
coverage for a successful run. Replaying all 30 earlier phone trials
and 330 CPU windows preserved every original field. There are no new
device measurements for builds 157 through 159 in this set.

### CPU cross-check on the physical phone

The generator and the WS/TLS peer run in the Example process. The
extension counts its own user and kernel CPU. It also logs total
CPU for the same provider in a second sampling path. These two records
share a process and underlying accounting. They test interval alignment
and reporting. Loopback still affects timing and competition for CPU.

The [cross-check](../../tool/fixtures/ios_owned_profile/provider_windows.py)
requires the same process, generation and ordered samples. For the 30
existing one-minute trials it paired all [330 full intervals](evidence/sustained-2026-12-16/iphone-provider.csv)
without interpolation. The largest boundary difference was 8.7343 ms.
The median absolute CPU difference was 0.00124 percentage points and the
largest was 0.14059. This cannot explain the earlier 55.01% process peak.
Both records still count the whole process when a thread disappears.
A missing thread breakdown remains a failed attribution check.

Both endpoints of all paired intervals report HEV running and ready.
The counter differences contain only downlink packets of 1,312 bytes
including framing. This cannot establish bidirectional performance or
exclude an interruption between samples. These rows are a second view
of the original 30 trials and add no new device runs.

### Immediate SOCKS response groups on Darwin

The [group installer](../../tool/fixtures/ios_owned_profile/group_sdk.py) runs on
a pinned temporary copy of Xray. On the Mac select `grouped` or
`grouped-single` in the same Actions workload as the wakeup comparison,
with `runtime_consumer_sha=f5ed9874b5de238a6a839706690e39bb0b859696`.
The SDK and probe executable are identical within each pair. The queue
mode is 2 in both arms. One uses the ordinary per-datagram callback
(`borrow`), the other enables a batch callback (`FV_MAC_GROUP=1`).
The latter consumes only the buffers already returned by one dispatcher
read. It groups up to eight adjacent nonempty IP responses with the
same destination and port. It never waits for a group to fill.

One SOCKS header serves that contiguous group. Each payload crosses
the [cgo boundary](https://pkg.go.dev/cmd/cgo#hdr-Optimizing_calls_of_C_code)
as a separate pointer to bytes. The synchronous C function copies the
bytes before returning and never calls Go. The registry checks the
active generation and the native proof before taking a prefix. A
transition from idle still sends a real socket packet. The writer
retains its serialization lock through the fallback for any unaccepted
suffix. Connection counters include every accepted SOCKS header.
The output records calls, offered, accepted and scalar counts. Only
accepted plus scalar should equal the full count including proofs.
Offered can include datagrams eventually written by the scalar path.
Neither a group nor an eligible dispatcher read implies a wakeup.

On the phone, apply the 159 sender delta after the 157 delta, build
with `--grouped` and use the 158 HEV archive for an otherwise matched
comparison. Record `channels-wait-group` in the private `hev.txt`.
With the 157 HEV archive use `channels-group`. The app and extension
of the local diagnostic build 159 passed signature verification. The
extension link map includes the selected HEV archive and `_fv_tx_group`.
This establishes linkage only. No timing is inferred from building.

| Local diagnostic 159 | SHA-256 |
| --- | --- |
| iOS Xray static library | `a94c8d61edd8ea523bbc736ece1b50a390f007d5fbeaf7f9b1e75e27fb7974c1` |
| HEV device archive | `641f00850f811bd17f63e5abebf1b0f948313d8f2f8951a93a442119099234a3` |
| Signed extension executable | `d32a0b7f8573d022b32aed17c16275108a32ba0d8fa3c94e51dfcc51e872715e` |

Host checks use only loopback sockets. For each registry, ASan/UBSan
and TSan cover four concurrent producers, 32,768 datagrams, failed head
writes and 128 close races. The Go race detector exercises both
generated bridges four times. It compares SOCKS output against the
pinned encoder for both IP families, mixed ports, proof, closed and
full channels, domain and size fallbacks and partial group acceptance.
The phone report rejects missing group telemetry, stale counters or
a grouped label on a scalar SDK. Historical measurements retain their
original values. Run these checks against the freshly generated routing trees.

```sh
cd tool/fixtures/ios_owned_profile
python3 -B test_udp_group.py
python3 -B test_udp_group.py --thread
python3 -B test_udp_group_go.py "$IOS_ROUTING"
python3 -B test_udp_group_go.py "$MAC_ROUTING" --mac
```

### Matched phone control for grouping

Control 160 uses the same Swift sender from 159, the same HEV archive
from 158 and the same policies. Only the diagnostic Xray variant and
build number differ. Link maps identify the intended Xray and HEV
archives and confirm that only 159 contains `_fv_tx_group`. Both app
and extension signatures passed verification. Building them gives no
phone measurements.

| Local diagnostic 160 | SHA-256 |
| --- | --- |
| iOS Xray static library | `4756a3fa67739ca097cfa9c2dde7cb3e3b400d1ec51bf82158a0cb9242b177dd` |
| Signed extension executable | `386c036d2165a472780bc540087b0e462f90f782e88b5fb43ec78057bb2aa1fe` |
| Shared Swift sender source | `9e978da54a0b584b9b4d0d31dc730041a01268a50d1b005c55ce5aaa37d57407` |

Compare `queue` on 160 (`channels-wait`) with `queue` on 159
(`channels-wait-group`). The `peer` switch would also remove the
queue. Use the same TLS/WebSocket peer on port 18080 with one Go P,
GOGC 10 and a 30 MiB memory limit. For a screening block start a fresh
extension each time. Run 160 with 1, 8 and 4 flows, 159 with 4, 8, 1
and 1, then 160 with 1. This gives an A–B–B–A comparison on one flow.
Reverse the order in a subsequent block for the other flow counts.
A 60 s trial with 1, 4 or 8 clients should deliver 245,760, 61,440 or
30,720 packets per client, respectively.

The [phone reporter](../../tool/fixtures/ios_owned_profile/report_udp_cpu.py)
keeps each client's delivery counts and worst gap in `iphone-flows.csv`
when the device provides them. The file uses ordinal indices and omits
addresses. Older 156 files have no per-client measurements. Group counts
are shared across clients, so they cannot prove that each client used
grouping. A single pair can hold 128 packets and the shared limit is
256. Channel builds flag incomplete worker or kernel breakdowns and
exited threads. Process CPU still includes the whole extension. An
incomplete breakdown cannot qualify a trial.

### Rejected uTLS read-ahead experiment

The [isolated receiver](../../tool/fixtures/ios_owned_profile/utls_probe/README.md)
compares the pinned uTLS reader with a 16 KiB initial ciphertext buffer.
The loopback server runs in another process. The WebSocket/TLS 1.3 reader
and verifier run on the arm64 host. No HEV, extension or phone CPU is
included. Each arm delivered 327,680 ordered payloads in eight ten-second
samples across two builds. [All 16 measurements](evidence/sustained-2026-12-16/utls-host.csv)
are retained.

| Buffer | Average TCP reads per 10 s | Reads taking ≥100 µs | CPU, first build | CPU, rebuild | CPU across both | Mbit/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 17,502 | 5,094 | 2.872% | 2.633% | 2.752% | 41.954 |
| 16 KiB | 12,557 | 5,065 | 2.763% | 3.002% | 2.882% | 41.955 |

The larger buffer reduced calls to the underlying TCP reader by 28.25%.
Calls that took at least 100 µs remained almost unchanged. The sign of
the CPU difference reversed on the second build. Keep the existing TLS
behavior. A Go Read may entail more than one kernel operation.
