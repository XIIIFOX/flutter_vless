# UDP queue recovery, 16 December 2026

The [performance criteria](performance-acceptance.md) keep every raw peak,
both CPU clocks and all original failures. Mean CPU below 35% of a logical
core is the target. For new Mac FIFO trials, p99 must be below 50% on
each clock. A burst of CPU on a busy runner is different from remaining
on a more expensive path indefinitely. A lost datagram, even one that
never reached Xray, still fails the end-to-end test.

This report covers opt-in test builds in `fr/macos-connected-progress-cpu`.
The ordinary Example, released libraries and version pins are unchanged.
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
consumption counter. The peak extra reservation is 2,048 fixed slots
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
ran 39 cases under ASan/UBSan and again under TSan. The
[Go bridge](../../tool/fixtures/intel_attribution/fifo_bridge_test.go.in)
ran four cases three times with the race detector. Both Mac architectures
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

| Trial | Overflow episodes / resumed | Extra frames queued / read | Peak extra slots | Left / rejected / disposed | HEV dropped | Fully drained |
|---|---:|---:|---:|---:|---:|---|
| [Intel IPv4 A](https://github.com/XIIIFOX/flutter_vless/actions/runs/49781262748) | 5 / 5 | 1388 / 1388 | 582 | 0 / 0 / 0 | 0 | True |
| [Arm IPv6](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782137368) | 3 / 3 | 616 / 616 | 256 | 0 / 0 / 0 | 0 | True |
| [Intel IPv6](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782137368) | 3 / 3 | 1664 / 1664 | 808 | 0 / 0 / 0 | 0 | True |
| [Arm IPv4 B](https://github.com/XIIIFOX/flutter_vless/actions/runs/49784610038) | 3 / 3 | 1264 / 1264 | 600 | 0 / 0 / 0 | 0 | True |
| [Intel IPv4 B](https://github.com/XIIIFOX/flutter_vless/actions/runs/49784610038) | 2 / 2 | 978 / 978 | 696 | 0 / 0 / 0 | 0 | True |
| [Arm IPv4 hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/49782079412) | 9 / 9 | 1931 / 1931 | 504 | 0 / 0 / 0 | 0 | True |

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
