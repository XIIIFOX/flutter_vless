# Tunnel performance acceptance — 16 December 2026

This supersedes the requirement that every Actions sample be below
50% of a logical core. Keep the original raw verdicts and traces for
historical comparisons. A passing pilot does not qualify a release.

* Aim for mean tunnel CPU below 35% and require p99 below 50% at the
  41.93 Mbit/s workload. Use the nearest rank for complete intervals
  and report each sampling cadence separately. Record the mean, p99,
  maximum, width of the maximum, any incomplete samples and how many
  intervals crossed 50%. Never average a peak away by changing cadence.
* Investigate isolated peaks alongside an independent fixed CPU task
  on the same host. Do not divide CPU by that task's slowdown. Retain
  tail fragments and inspect sustained changes, especially after reader
  stalls. A return to 300%, persistent degradation or incomplete timing
  data prevents acceptance. A noisy peak alone is insufficient reason
  to optimize or reject a build.
* Require complete ordered payload verification, zero lost, corrupted,
  duplicated or unsent packets, no reconnect timeout and no delivery
  interruption of one second or more under continuous load. Check
  useful throughput, short dips, TCP completion, memory after warm-up,
  Go heap, GC and live sessions independently of the CPU decision.
* Repeat the hour with the same routing, protocol, packet sizes, speed,
  reader pauses and short TCP waves where supported. Compare candidates
  on the same machine in alternating order. Record diagnostic, emulator,
  on-device and ordinary release coverage separately. No third-party
  client baseline is implied.

The [published Intel TCP hour](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release/macos-intel-published-hour.md) had one
high sample in 720 five-second intervals. The independent job used
3.19 times its typical CPU time in that interval. In the
[diagnostic UDP hour](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release/udp-transfer-and-close.md#an-hour-on-the-guarded-forwarding-path)
the reader lost packets and the bridge stayed on its socket path.
That failure remains actionable regardless of runner variability.
The [cross-platform recovery report](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release/udp-queue-recovery.md) checks
whether forwarding actually resumed, independently of the CPU result.

## How to judge CPU spikes

At 41.93 Mbit/s, report percentages of one logical CPU. Sum the CPU-time
deltas for the tunnel workers in the **same elapsed interval**. Include
the provider or manager separately where available. Always name the scope,
duration and platform. Report both the original and the new verdict if
replaying an old measurement.

| Decision | Signal | Action |
| --- | --- | --- |
| Within target | Loaded mean below 35%, p99 below 50% at each measured cadence, verified progress | Retain the timing and memory series. |
| Isolated observation | A brief peak up to 100% coincides with a measured traffic burst and normal recovery. The loaded mean and p99 still qualify. | Keep the event. A peak by itself does not block release. |
| Investigate | Mean from 35% to below 50%, an unexplained or repeated peak, a peak above 100%, five-second rolling CPU at least 50%, or consecutive high intervals lasting over five seconds | Check the exact worker, throughput, GC, sample width, timer drift and any independent control before accepting. A late scheduled batch needs inspection for a real delivery gap. |
| Block acceptance | Loaded mean or loaded p99 at least 50%, a return to 300%, incomplete measurement, persistent degradation, a confirmed continuous-load outage of at least one second, failed reconnect, missing or corrupt payload | Reproduce and correct the defect or qualify a fresh complete run. Preserve failed receipts. |

A platform's own load and idle phases must stay separate. A missing
counter cannot justify attributing a peak to background activity. A
short run cannot waive an hourly failure. A documented stress test
that deliberately exhausts a queue must demonstrate recovery and record
the dropped packets separately from normal loss-free acceptance.

The [Windows regression and measurement notes](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release/windows-cpu-peaks.md)
describe the 79.31% event and the automated subset of these criteria.
The [four-platform release review](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release/release-review-2026-12-16.md)
lists unresolved coverage and packaging issues.
