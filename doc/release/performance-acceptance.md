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

The [published Intel TCP hour](macos-intel-published-hour.md) had one
high sample in 720 five-second intervals. The independent job used
3.19 times its typical CPU time in that interval. In the
[diagnostic UDP hour](udp-transfer-and-close.md#an-hour-on-the-guarded-forwarding-path)
the reader lost packets and the bridge stayed on its socket path.
That failure remains actionable regardless of runner variability.
The [cross-platform recovery report](udp-queue-recovery.md) checks
whether forwarding actually resumed, independently of the CPU result.
