# Android UDP receive pressure and TCP reuse

These are local measurements in an isolated ARM64 API 35 emulator with a
fresh data directory and no snapshots. The [fixture](../../../../tool/fixtures/tcp_tuple_reuse/android_udp/README.md)
starts Android VpnService for one test package and a single synthetic route.
Downlink traverses an authenticated SOCKS UDP peer, a local Xray VLESS/WS
server, a local Xray client, tun2socks and TUN. There is one association, no
TLS and no internet peer. This measures the native workers in the guest.
It does not measure a physical phone, the Flutter UI or the host.

## What the controls established

The six one-minute controls each offered 245,760 packets. The three
stock runs delivered every packet. The TCP-patched runs lost 437, 441
and zero. The first run with losses predated the per-socket observations.
It cannot establish which process dropped those 437 packets. For the second,
the guest's UDP InErrors and RcvbufErrors rose by 441 between the first live
sample and shutdown. The five owned sockets accounted for all 441.

| Receiver | Drops in p2 |
| --- | ---: |
| Loopback origin | 0 |
| Test Xray server | 299 |
| Xray client | 0 |
| tun2socks | 91 |
| Java receiver | 51 |

This identifies three receive queues under pressure. It does not establish
that TCP port reuse, Go GC or a specific scheduling event caused the stalls.
Only the tun2socks socket is changed by the candidate.

## Controlled delay

One instrumented executable delayed its own tun2socks reader once after the
challenge and 8,192 downlink datagrams. The sender kept the same schedule,
4,096 × 1,280 bytes per second in groups of eight. Each trial sent 40,960
packets. The first missing ID was 8,292 in both controls. All losses appeared
on the tun2socks socket, and each guest-wide error counter grew by the same
amount. The other four receivers reported zero drops.

| Trial | Actual delay, ms | Effective SO_RCVBUF, bytes | Missing | CPU mean | Peak 1 s | Peak 5 s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| a1 | 41.059 | 229,376 | 68 | 10.90% | 15.00% | 10.99% |
| b1 | 40.532 | 524,288 | 0 | 11.30% | 13.00% | 12.00% |
| b2 | 40.265 | 524,288 | 0 | 9.20% | 12.00% | 9.60% |
| a2 | 40.643 | 229,376 | 68 | 10.60% | 13.99% | 10.60% |

The enlarged socket absorbed this specific interruption in both trials.
Linux [reports an effective capacity](https://man7.org/linux/man-pages/man7/socket.7.html)
that includes accounting overhead. The requested value was 262,144 bytes.
No global buffer limit changed.

## First loss under continuous load

The one-hour instrumented run used no artificial pause. Its first persistent
packet deficit appeared during second 434. The longest sending interval
grew from 18.60 to 46.43 ms, and the longest gap in verified deliveries
grew from 16.58 to 62.27 ms. That second saw 4,104 sends and 3,578 verified
receives. A transient difference of eight packets cleared by second 436.
The deficit settled at 518. The CPU sample covered 1,000.371 ms and recorded
15 tun2socks ticks plus 19 Xray client ticks, or 33.99% combined.

The last complete progress snapshot before the event covered 425 seconds.
The next covered 486 seconds. Between those two checks each kernel error
counter rose by 518. The server accounted for 432 losses and the Java
receiver for 86. Neither VPN worker showed a socket drop in that interval.
The endpoint pauses and catch-up traffic are possible contributors. The
counters alone cannot explain why the processes paused.

## Hourly result with the instrumented client

The full run **failed zero-loss delivery**. It verified 14,744,608 of
14,745,600 sent datagrams, or 18,873,098,240 bytes at 41.940218 Mbit/s.
Exactly 992 datagrams were lost (0.00673%). There were no unsent, corrupted,
duplicate or reordered packets. InErrors and RcvbufErrors each increased
from 1,014 to 2,006. The final live socket snapshot accounted for all 992
losses, 844 at the test server and 148 at the Java sink. The origin,
tun2socks and the client Xray reported zero socket drops. The largest
observed gap in sends was 138.115 ms and in delivery 132.286 ms.

The tun2socks and client Xray means were 6.608% and 6.414%. Their combined
mean was 13.022%. The peaks were 33.987% across 3,600 one-second windows
and 16.400% across 720 five-second windows. RSS grew from 49.875 MiB to
59.500 MiB and levelled off. The test server's mean CPU was 6.191%. The
standalone instrumented worker observed the same 229,376 to 524,288 byte
capacity change as the controlled test and recorded no injected delay.

| Minutes | tun2socks | Client Xray | Combined | Peak 1 s | End RSS, MiB | Test server |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0–5 | 5.93% | 5.79% | 11.72% | 17.00% | 58.875 | 5.52% |
| 5–10 | 5.53% | 5.36% | 10.90% | 33.99% | 59.125 | 5.20% |
| 10–15 | 6.15% | 5.96% | 12.11% | 16.00% | 59.250 | 5.72% |
| 15–20 | 5.45% | 5.30% | 10.75% | 27.03% | 59.375 | 5.24% |
| 20–25 | 6.01% | 5.86% | 11.87% | 18.00% | 59.500 | 5.66% |
| 25–30 | 7.51% | 7.27% | 14.77% | 18.00% | 59.500 | 7.02% |
| 30–35 | 7.68% | 7.44% | 15.11% | 18.01% | 59.500 | 7.17% |
| 35–40 | 7.17% | 6.98% | 14.15% | 17.01% | 59.500 | 6.71% |
| 40–45 | 6.85% | 6.66% | 13.51% | 18.01% | 59.500 | 6.43% |
| 45–50 | 6.60% | 6.33% | 12.93% | 18.00% | 59.500 | 6.13% |
| 50–55 | 7.49% | 7.29% | 14.78% | 18.00% | 59.500 | 7.00% |
| 55–60 | 6.93% | 6.72% | 13.65% | 17.00% | 59.500 | 6.49% |

## Clean candidate

The Android overlay was rebuilt independently using the pinned TCP reuse
checkout. The resulting ARM64 executable matched the supplied candidate
byte for byte. Its SHA-256 is
`3c35c7e40230a1ae6beb63a36258d0f597d8c75b3917434f00d071f7294187bc`.
The original Xray library came from the verified 26.11.9-protect2 AAR.
The clean worker contains no artificial reader delay or control file.
Both unmodified 60 s UDP workloads delivered all 245,760 packets with
no bad, duplicate or reordered payloads. The kernel counters were unchanged.

| Trial | Mbit/s | tun2socks | Client Xray | Combined | Peak 1 s | Peak 5 s | Peak RSS, MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| c1 | 41.942894 | 6.550% | 6.316% | 12.866% | 17.001% | 15.000% | 58.250 |
| c2 | 41.943040 | 6.883% | 6.600% | 13.483% | 17.002% | 15.800% | 59.625 |

The final verified packet in c1 arrived 0.208 ms past the one-minute
mark. Its throughput uses the full elapsed duration. The c2 receipt
completed within one minute. These two trials cover the clean worker
for two minutes in total. The hour above used the instrumented build.

The same native candidate also completed six TCP reuse waves over
VLESS/WebSocket. All 1,080 fresh connections and all 120 repeated tuples
returned the expected payload. There were no connect timeouts or exchange
errors. The native client averaged 1.897% CPU, peaked at 4.022% over full
seconds and reached 65.750 MiB combined RSS. These are short connection
exchanges at ten per second, a different workload from sustained UDP.
The [TCP summary](android-tcp-candidate-trials.csv),
[waves](android-tcp-candidate-waves.csv) and
[sample intervals](android-tcp-candidate-windows.csv) retain the measurements.

## Sender stalls with the same clean candidate

The separate pressure fixture paused only the Java sender before datagram
8,192. Each short trial offered 40,960 packets in ten seconds at the same
group size of eight. Each trial kept the original absolute end time. The
four variants ran in forward and reverse order for each delay. The 45 ms
pause produced no loss in any of the eight trials. The 136 ms pause
reproduced losses twice at the test server with the original catch-up.
The shorter source pause by itself did not reproduce the first failure.

| 136 ms trials | Peak sent in 10 ms | Peak sent in 100 ms | Peak verified in 10 ms | Losses | Mbit/s |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | 256 / 256 | 968 / 934 | 256 / 247 | 109 / 10 | 41.831424 / 41.932800 |
| Server request only | 256 / 256 | 976 / 976 | 256 / 256 | 0 / 0 | 41.943040 / 41.943040 |
| Sender spacing only | 72 / 72 | 632 / 656 | 72 / 88 | 0 / 0 | 41.943040 / 41.943040 |
| Both | 72 / 72 | 632 / 656 | 75 / 83 | 0 / 0 | 41.943040 / 41.943040 |

The server variant requests SO_RCVBUF of 262,144 bytes on the server's
local SOCKS UDP outbound only. A separate local socket reported 229,376
before and 524,288 bytes after the same request. The guest denied access
to the extended `ss` socket memory view. No OS policy was changed.
There is no direct readback from Xray's socket. The Java sink had already
requested 2 MiB throughout these trials and the first hour. Its readback
was 524,288 bytes. The spacing variant limits consecutive source groups
to at least 976,563 ns apart while keeping the original rate and count.
The trigger and both remedies are in the test fixture. A successful
trial does not demonstrate control over arbitrary servers on the internet.

The [pressure results](android-udp-pressure-trials.csv),
[pressure windows](android-udp-pressure-windows.csv) and
[pressure counters](android-udp-pressure-drops.csv) are separate from the
ordinary UDP runs. Repeated values in each row above follow trial order.

As a negative control the same server setting requested 8,192 bytes.
The 45 ms and 136 ms trials then lost 133 and 585 packets respectively,
all on the server socket. This supports an effect on the intended
endpoint without proving the exact capacity of Xray's socket.

The steady 60 s trial with both fixture changes and no injected pause
delivered all 245,760 packets at 41.943040 Mbit/s. A natural 84.122 ms
sending gap occurred. Mean CPU was 11.733%, peak 1 s CPU 18.005%, peak
5 s CPU 14.200%, and peak RSS 59.000 MiB.

## Second hour with the clean client and adjusted fixture

The separate `steady-hour` trial **passed all gates**. It sent and verified
14,745,600 datagrams, or 18,874,368,000 bytes at 41.943040 Mbit/s. The last
verified payload arrived after 3,599.999702 seconds. Ten of 720 aligned
five-second intervals fell below 41.93 Mbit/s. The minimum was 41.912754 Mbit/s.
The throughput gate uses the whole transfer. No packets were missing,
unsent, damaged, duplicated or reordered. Both guest-wide UDP counters
remained at 2,843 and all five socket drop counts stayed at zero across
61 live observations.

The longest sending gap of 92.142 ms occurred during second 3,544. The
longest gap between verified receives reached 93.611 ms. The sender
peaked at 80 and 672 packets in rolling 10 ms and 100 ms windows. The
receiver's corresponding maxima were 115 and 672. No pause was injected.

Client CPU averaged 14.109%, including 7.178% tun2socks and 6.931% Xray.
The extra Xray server averaged 6.589%. None of the 3,600 one-second or
720 five-second samples reached 50%. Peak CPU was 18.004% for one second
and 15.800% for five seconds. RSS rose from 50.750 to 60.750 MiB.

| Minutes | tun2socks | Client Xray | Combined | Peak 1 s | End RSS, MiB | Test server |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0–5 | 6.34% | 6.07% | 12.41% | 17.00% | 60.250 | 5.76% |
| 5–10 | 6.74% | 6.50% | 13.25% | 17.01% | 60.375 | 6.17% |
| 10–15 | 7.54% | 7.25% | 14.79% | 17.01% | 60.500 | 6.93% |
| 15–20 | 7.06% | 6.85% | 13.90% | 17.00% | 60.625 | 6.51% |
| 20–25 | 6.54% | 6.58% | 13.12% | 17.00% | 60.625 | 6.04% |
| 25–30 | 7.68% | 7.40% | 15.09% | 17.00% | 60.625 | 7.10% |
| 30–35 | 7.48% | 7.23% | 14.71% | 17.01% | 60.625 | 6.88% |
| 35–40 | 7.64% | 7.40% | 15.04% | 17.00% | 60.625 | 7.04% |
| 40–45 | 6.83% | 6.62% | 13.45% | 17.01% | 60.625 | 6.32% |
| 45–50 | 6.98% | 6.75% | 13.73% | 18.00% | 60.625 | 6.43% |
| 50–55 | 7.71% | 7.23% | 14.94% | 17.01% | 60.750 | 6.91% |
| 55–60 | 7.58% | 7.29% | 14.87% | 18.00% | 60.750 | 6.98% |

Both hours used the same target, group size, payload validation and
published Xray. The second used the clean client plus the server request
and paced source. Its longest natural pause was also shorter. These
differences preclude attributing the result to one change. The short,
controlled trials above isolate the two fixture changes. A full hour
with the clean worker and original fixture settings remains unmeasured.

## Measurement files

- [UDP trial summaries](android-udp-trials.csv) include failed controls,
  throughput, gaps, byte coverage, peak CPU, RSS, packet counts and SHA-256s.
- [UDP windows](android-udp-windows.csv) include raw per-process tick deltas
  and elapsed nanoseconds for aligned 1 s and 5 s intervals.
- [UDP counter samples](android-udp-drops.csv) keep only guest-wide errors
  and drops attributed to the test package by UID and socket inode. Blank
  fields mean missing evidence. The first live observation in p2 was
  approximately three seconds after launch.

100% represents one logical CPU. The VPN total is the sum of tun2socks and
the Xray client. The extra Xray server is measured separately. Peak RSS is
the largest simultaneous sum, which can count shared pages twice. CPU
includes user and kernel ticks with 100 ticks per second. Peaks cover
aligned intervals, leaving subsecond spikes unresolved. An additional
check charges the final drain ticks to the last full second.
