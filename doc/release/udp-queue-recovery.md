# UDP queue recovery, 16 December 2026

The [performance criteria](performance-acceptance.md) keep every raw peak,
both CPU clocks and all original failures. Mean CPU below 35% of a logical
core is the target. For new Mac FIFO trials, p99 must be below 50% on
each clock. A burst of CPU on a busy runner is different from remaining
on a more expensive path indefinitely. A lost datagram, even one that
never reached Xray, still fails the end-to-end test.

This report covers opt-in test builds through `690c0941`. The later
[ordinary Apple HEV fix](apple-ordinary-udp.md) changes the default
SwiftPM dependencies on the test branch. It does not enable this FIFO.
No installed Mac VPN was operated. Actions used the real HEV and Xray
code on a controlled loopback path outside the signed extension. The
[mobile](mobile-udp-queue-recovery.md) and
[Windows](windows-linux-udp-queue-recovery.md) reports identify the
implementations tested and what each measurement excludes.

## What kept the Mac bridge on the socket path

The [previous hour](udp-transfer-and-close.md#an-hour-on-the-guarded-forwarding-path)
lost 593 packets between Xray and HEV on Intel and 488 on Apple Silicon.
After saturation the diagnostic registry sent the tail to a UDP socket.
Successful writes could exceed the number of frames actually read.
The bridge waited for a matching count and digest before resuming
grouped delivery. A single missing frame made that impossible on the
same association. Intel CPU rose from 24.36% to 43.74% after the switch,
Apple Silicon from 9.90% to 18.00%. Other losses occurred outside that
bridge. The evidence does not establish a cause for any incident on
the ordinary installed extension.

The [new FIFO](../../tool/fixtures/intel_attribution/spill_fifo.c.in)
keeps the excess packets local and ordered. HEV reads the ordinary
queue first, then that tail. Only a successful copy advances the
consumption counter. The initial FIFO uses 2,048 fixed slots
across the registry, at most 1,024 per pair and less than 3,100 KiB
of address space. Pages are touched on demand. A full queue gets one
750 ms wait per uninterrupted blockage. Closing either endpoint cancels
the wait. On expiry the caller receives an explicit refusal. Disposal
and rejection stay visible even when capacity is available again.

The startup follow-up at `666276f5` also limits unconfirmed native
sends to one. The receiver verifies that first datagram before releasing
the queued suffix. A mismatch discards it. A frame that cannot fit a
normal slot takes the existing fallback before waiting. A fully drained
receiver is rearmed with a real socket head on the next batch.

## Reproduction without an installed VPN

| Local case | Observed result |
|---|---|
| Frozen reader, 512 KiB socket, 64-frame prefix, 519 additional frames | Native control read 391/519, FIFO read 519/519 and resumed |
| Repeated bursts on the same pair | 256/256 drains and returns to grouped delivery, no slot accumulation |
| First packet withheld, 4 KiB socket | One head and 1,024 ordered frames held, next offer resumed after the first free slot |
| Shutdown, mismatch, oversized frame, timeout, competing associations | No acknowledgement on disposal, no transfer to a recycled endpoint, two refusals after one bounded wait |

The [C tests](../../tool/fixtures/intel_attribution/spill_fifo_test.c.in)
ran 41 cases under ASan/UBSan and again under TSan. The
[Go bridge](../../tool/fixtures/intel_attribution/fifo_bridge_test.go.in)
ran four cases three times per capacity with the race detector. Both Mac architectures
compiled. The bridge tests ran locally on Apple Silicon.

```sh
D=tool/fixtures/intel_attribution
python3 -B "$D/test_spill_registry.py"
python3 -B "$D/test_spill_registry.py" --thread
python3 -B "$D/test_fifo_bridge.py" "$PRIVATE_ROUTING"
```

## Actions measurements

Each run targeted 4,096 numbered 1,280-byte payloads per second with
three deliberate HEV delays. A 180 s pilot requires 737,280 payloads.
A full hour requires 14,745,600. The extra initial control packet
appears in Xray and HEV totals only. The new `fifo_drained` field
in the [replayed counters](evidence/udp-progress-2026-12-16/macos-soaks.csv)
requires all bridge writes to match HEV reads, queued frames to match
pops, and every overflow episode to finish with zero outstanding
frames, rejections, disposals or expired waits. A clean drain can
coexist with a loss on another segment. Keep the end-to-end verdict
separate. The [intervals](evidence/udp-progress-2026-12-16/macos-soak-intervals.csv)
retain the one- and five-second samples.

| Trial | CPU mean % | p99 at 1 / 5 s % | Raw peak 1 / 5 s % | Full 1 s ≥50% | Peak RSS MiB | Mbit/s | Lost | Max gap ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| [Intel IPv4 A](https://github.com/XIIIFOX/flutter_vless/actions/runs/49781262748) | 30.88 | 71.94 / 48.37 | 80.12 / 48.37 | 11/180 | 30.76 | 41.94321 | 0 | 204.43 |
| [Arm IPv6](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782137368) | 10.20 | 13.75 / 12.07 | 13.97 / 12.07 | 0/180 | 37.52 | 41.94311 | 0 | 118.73 |
| [Intel IPv6](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782137368) | 25.00 | 45.56 / 41.97 | 71.35 / 41.97 | 1/180 | 29.98 | 41.94326 | 0 | 1005.70 |
| [Arm IPv4 B](https://github.com/XIIIFOX/flutter_vless/actions/runs/49784610038) | 9.49 | 13.84 / 12.67 | 29.13 / 12.67 | 0/180 | 38.36 | 41.94149 | 0 | 191.46 |
| [Intel IPv4 B](https://github.com/XIIIFOX/flutter_vless/actions/runs/49784610038) | 33.66 | 71.85 / 61.51 | 94.70 / 94.70 | 13/180 | 29.15 | 41.91495 | 0 | 237.73 |
| [Arm IPv4 hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782079412) | 12.56 | 19.06 / 17.24 | 34.95 / 19.99 | 0/3600 | 40.14 | 41.94305 | 0 | 653.67 |
| [Intel IPv4 repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49795448272) | 23.27 | 63.83 / 53.72 | 89.91 / 68.06 | 126/3600 | 42.94 | 41.91275 | 2238 | 1307.73 |
| [Intel IPv4 reserve](https://github.com/XIIIFOX/flutter_vless/actions/runs/49810486289) | 21.83 | 55.13 / 45.50 | 75.53 / 58.55 | 74/3598 | 36.38 | 41.94303 | 0 | 2089.92 |
| [Arm IPv4 reserve](https://github.com/XIIIFOX/flutter_vless/actions/runs/49814002803) | 11.89 | 17.50 / 13.98 | 59.56 / 15.33 | 0/3599 | 40.92 | 41.94299 | 0 | 641.17 |

| Trial | Overflow episodes / resumed | Extra frames queued / read | Peak extra slots | Left / rejected / disposed | HEV dropped | Fully drained |
|---|---:|---:|---:|---:|---:|---|
| [Intel IPv4 A](https://github.com/XIIIFOX/flutter_vless/actions/runs/49781262748) | 5 / 5 | 1388 / 1388 | 582 | 0 / 0 / 0 | 0 | True |
| [Arm IPv6](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782137368) | 3 / 3 | 616 / 616 | 256 | 0 / 0 / 0 | 0 | True |
| [Intel IPv6](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782137368) | 3 / 3 | 1664 / 1664 | 808 | 0 / 0 / 0 | 0 | True |
| [Arm IPv4 B](https://github.com/XIIIFOX/flutter_vless/actions/runs/49784610038) | 3 / 3 | 1264 / 1264 | 600 | 0 / 0 / 0 | 0 | True |
| [Intel IPv4 B](https://github.com/XIIIFOX/flutter_vless/actions/runs/49784610038) | 2 / 2 | 978 / 978 | 696 | 0 / 0 / 0 | 0 | True |
| [Arm IPv4 hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782079412) | 9 / 9 | 1931 / 1931 | 504 | 0 / 0 / 0 | 0 | True |
| [Intel IPv4 repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49795448272) | 43 / 43 | 11506 / 11506 | 1024 | 0 / 0 / 0 | 0 | True |
| [Intel IPv4 reserve](https://github.com/XIIIFOX/flutter_vless/actions/runs/49810486289) | 30 / 30 | 5700 / 5700 | 368 | 0 / 0 / 0 | 0 | True |
| [Arm IPv4 reserve](https://github.com/XIIIFOX/flutter_vless/actions/runs/49814002803) | 8 / 8 | 2304 / 2304 | 658 | 0 / 0 / 0 | 0 | True |

On the [first Intel IPv4 pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/49781262748)
11 of 180 one-second intervals reached 50%. The worst one measured
80.12% at 10.008 s. Independent fixed hash work took 3,779 µs in that
interval against a median of 1,646 µs. Socket work took 1,630 µs against
664 µs. The sample contained no FIFO entries and no measured GC pause.
This is evidence of concurrent host slowdown. It does not explain every
peak. The run failed the one-second p99 limit. Its Apple Silicon job
was cancelled before producing a measurement.

The [IPv6 pilot](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782137368)
delivered every byte on both architectures. Intel had a maximum
verification gap of 1,005.70 ms and a maximum sender gap of 1,005.17 ms.
The similarity is consistent with the sender contributing to the delay.
It does not prove that the two intervals were identical. The latency
gate failed on Intel. The Apple Silicon pilot passed.

The [startup follow-up](https://github.com/XIIIFOX/flutter_vless/actions/runs/49784610038)
used `666276f5` for both architectures. Apple Silicon passed. On Intel
the two one-second windows that took FIFO traffic measured 26.52%
and 35.41%. All 13 full seconds at or above 50% recorded zero additional
FIFO writes. The largest full second reached 78.07% with 47.85 ms of
GC time. The raw maximum of 94.70% was a 110.78 ms final fragment.
The run took 180.121 s and missed both CPU percentiles and the rate
target. The bridge recovered, but this run cannot establish CPU or
speed compliance. These pilots used different runners and are not a
controlled CPU comparison.

## Hour checks

The [Apple Silicon hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782079412)
at `16567e57` covered the steady-state FIFO before the additional startup
change. All 14,745,600 packets were verified, with no corruption,
duplicates, reordering or unsent frames. All nine overflow episodes
ended with matching reads and no timeouts. The last extra admission
was at about 414 seconds. No minute fell below 41.93 Mbit/s. This was
an uninterrupted UDP workload, without concurrent TCP waves.

From the first to last [ten-minute block](evidence/udp-progress-2026-12-16/udp-trends.csv)
the median of minute CPU means went from 11.45% to 11.96%, with a
maximum block median of 13.83%. Median RSS grew from 34.71 to
36.84 MiB, while median live Go heap stayed within 1.790–1.795 MiB
and the recorded cycle counter reached 858. The highest one-second
CPU sample occurred near second 2,028 without a GC cycle or new FIFO
traffic. RSS growth alone cannot establish a leak or identify an owner.

The paired [Intel attempt](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782079412/job/153367616384)
failed delivery and clock checks around second 965 and at the end.
After five upload timeouts only the [job summary](evidence/udp-progress-2026-12-16/macos-incomplete-49782079412.json)
was recoverable. It records a mean of 18.43%, peak 74.70%, peak RSS
37.06 MiB and 765 GC cycles. The clock is incomplete. Loss count, rate,
p99 and bridge reconciliation are unknown and this job is excluded
from the replayable tables. A new log fallback preserves numeric
boundary and CPU counters even when the artifact service is unavailable.

The [Intel repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49795448272)
at `01b8748e` produced a complete archive. Its clock had irregular
intervals near seconds 838 and 2,583. The CPU percentiles are reported
as observed. This run failed clock, delivery, rate, delay and CPU checks.
The [reconciled boundaries](evidence/udp-progress-2026-12-16/fifo-49795448272.json)
count 14,743,362 payloads at the first Xray read, relay, HEV and end
receiver. The deficit of 2,238 is entirely before the first read.
The host-wide full-buffer counter rose by the same amount. It cannot
identify a particular socket. The following two observations narrow
the cause.

* Around 374 s the cumulative deficit rose to approximately 413 packets
  with no FIFO capacity wait. Additional queue space cannot explain
  or prevent every input drop. The independent timer was up to 107 ms
  late in the surrounding five seconds.
* Around 2,903 s a further 1,825 datagrams were lost. The independent
  timer was about 997 ms late. The receiver paused for 1,004.56 ms
  while the sender gap in that window never exceeded 17.90 ms. The
  1,024-slot FIFO filled. The 130 waits totalled 706.03 ms with a
  maximum of 695.45 ms. At the end of the wait the tunnel measured
  10.82% CPU over the interval with 3.49 ms of GC CPU time. This
  pattern is consistent with backpressure on Xray while the reader
  was stalled. It offers no evidence for a one-second GC pause.

The maximum verification gap of 1,307.73 ms was elsewhere, around
second 839. The independent timer ran 1,262.79 ms late and the sender
gap reached 1,259.37 ms. The highest CPU interval at second 223 had
zero new FIFO writes and no GC cycle. All 43 overflow episodes
ended. Median minute CPU fell from 34.75% in the first ten minutes to
16.88% in the last ten. Median RSS rose from 35.13 to 42.93 MiB and
median live Go heap fell from 2.66 to 2.11 MiB. There was no persistent
unread suffix. Instantaneous sample differences include frames in flight.

## Bounded reserve

The separate `fifo-reserve` profile at `eb170004` lets one association
use 4,096 slots, one second at the test packet rate. The absolute limit
across all associations is also 4,096. With multiple active associations
the per-pair limit returns to 1,024 and all existing frames remain
readable. Only slot 2,049 triggers the extra allocation. On the final
pop or discard the extra 2,048 slots are freed, including their free-list
references. Maximum frame storage is 6.02 MiB plus small bookkeeping
overhead. This bound is per registry. Releasing memory to the allocator
does not guarantee an immediate RSS reduction.

The [regression](../../tool/fixtures/intel_attribution/spill_fifo_test.c.in)
offers a conservative 4,046-frame tail while the consumer makes no
progress. This adds 958 already pending, 1,263 additional writes and
1,825 missing inputs from the incident. It is a synthetic capacity
test. It checks the hard cap, adding and retiring a second association,
ordered drain, repeated allocation, disposal and return to grouping.
The original 1,024-slot profile remains available as a control.

Replay the incident and its independent timer in an unpacked run directory.

```sh
python3 -B tool/fixtures/intel_attribution/spill_stall.py --fifo "$RUN_DIRECTORY"
```

The [Intel reserve hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/49810486289)
verified all 14,745,600 packets at 41.94303 Mbit/s. All 30 overflow
episodes drained without waiting or rejection. Peak occupancy reached
368 frames. It never needed the previous 1,024 limit or the transient
allocation. Therefore the loss-free result cannot establish an effect
of the larger capacity. The 4,046-frame control exercises that difference.

The [timer and delivery trace](evidence/udp-progress-2026-12-16/fifo-49810486289.json)
shows a 2,089.92 ms gap near second 415. The sender paused for
1,880.93 ms and an independent timer was 1,753.50 ms late. The interval
ending at 415.475 s spanned 2.474 s with no new FIFO traffic and no
GC cycle. The next two short intervals queued then drained 409 frames.
No writer waited for space. The evidence supports a scheduling delay
affecting several tasks, without attributing the entire gap to the host.

This run failed the latency and timing gates. Of 3,598 complete short
samples 74 reached 50% CPU and p99 was 55.13%. The five-second clock
had 720 full samples, five at or above 50%, p99 45.50%. The 75.53%
peak had no GC cycle or new FIFO traffic. The concurrent hash and socket
controls took 3,729 and 2,036 µs against medians of 1,403 and 677 µs.
Median minute CPU fell from 32.55% to 19.60% across the first and
last ten minutes. Median RSS moved from 32.84 to 36.38 MiB while
median live Go heap moved from 2.32 to 2.16 MiB.

The Apple Silicon leg of that dispatch was cancelled before it was
assigned a runner. Its [separate reserve hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/49814002803)
used the same forwarding code. All 14,745,600 packets were verified,
with no losses, corruption, reordering or duplicates. All eight overflow
episodes drained. Peak occupancy reached 658, also below the previous
cap. The [worst independent timer delay](evidence/udp-progress-2026-12-16/fifo-49814002803.json)
was 719.88 ms around second 299. The longest verification gap was
641.17 ms. Timing of the first packet of each eight-packet group,
from the sender start to full verification, had p99 of 3.9 ms but a
maximum of 1,561.82 ms. The two metrics measure different intervals.

The one-second measurement around that event spanned 1.590 s followed
by 0.403 s, leaving the short clock incomplete. The highest full
short sample reached 22.55%. The raw 59.56% maximum was a 1.69 ms
final fragment. CPU p99 was under 50% on both clocks. The combined
verdict remains failed for timing and group latency. Median minute CPU
went from 11.97% to 11.39%, median RSS from 37.93 to 37.95 MiB, and
median live Go heap from 1.81 to 1.79 MiB.

Both reserve hours used the original sender and socket policy. Neither
reproduced the 1,024-frame saturation. The repeated successful drains
address the persistent fallback. The remaining scheduling gaps, Intel
short-window CPU and the potential for independent input loss prevent
a general release qualification.

## Other platforms

* [iOS and Android](mobile-udp-queue-recovery.md) cover the separate
  grouping bug in the private iOS SDK, the initial handshake and an
  Android emulator with Xray. A stalled Android peer could lose
  packets while the worker still recovered. The paced 256 KiB controls
  and a two-minute TCP plus UDP trial met their delivery deadlines.
  The new iOS candidate has no physical-device measurement.
* [Windows and Linux](windows-linux-udp-queue-recovery.md) cover
  driver ownership, queue disposal and Linux source applicability.
  Windows recovered after every refusal. The 2 MiB test receiver still
  lost frames. All three 8 MiB pilots restored delivery. The first
  Windows 2022 attempt lacked process observations, so the complete
  repeat is retained alongside it.
* [Actions metadata](evidence/udp-progress-2026-12-16/actions.json)
  ties archived traces to commits and original zip checksums. The
  [combined table](evidence/udp-progress-2026-12-16/udp-trials.csv)
  retains raw gate failures. The new Android emulator controls have
  [separate records](evidence/udp-progress-2026-12-16/android-recovery/)
  to keep short pressure injections distinct from hour trials.
