# Intel catch-up and time to the first block

The [15 December MTU study](macos-intel-mtu-study.md) follows up on the same recovery with a packet-size comparison, a full hour and separate UDP checks.

The [14 December Intel memory run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49358910573/job/151900259859) failed two checks. Both measurements are real. Replaying the delivery rate reproduced the CPU peak. The test client's memory scans delayed verification of the first block. The published libraries and the consumer bridge remain unchanged.

## Why window 673 crossed 50%

The [original data](evidence/macos-memory-2026-12-14/intel-transfer.csv) and [incident timeline](evidence/intel-catchup-2026-12-14/incident.json) use guest uptime. Every window contains 400 verified blocks of 64 KiB. CPU is the percentage of one core used by the process excluding only the synthetic sender and client threads. The test adapter is included. Each CPU percentage uses actual elapsed time.

| Window | Seconds | Mbit/s | CPU | CPU ms per 25 MiB | Longest separate TCP gap, ms | Longest timer interval, ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 671 | 9.165 | 22.88 | 19.03% | 1,744 | 840 | 475 |
| 672 | 3.479 | 60.28 | 34.27% | 1,192 | 490 | 268 |
| 673 | 2.418 | 86.73 | 53.15% | 1,285 | 113 | 93 |

A separate process delivering data over loopback stalled for 717 ms of the 777 ms verification gap at block 268378. The next window included 490 ms of overlap with a 751 ms gap. The timer also missed its deadlines. These observations support a shared runner slowdown. They cannot distinguish host scheduling from other contention in the guest. The 278 ms memory sample started 8 ms **after** window 673 began. The outstanding delay had already reached 2.65 s.

The absolute sender schedule allows a surge after a delay. The three windows together delivered 75 MiB in 15.062 seconds at 41.77 Mbit/s with 28.03% CPU. Window 673 used 2.2% less CPU time than the hourly median of 1,314 ms for 25 MiB. The HEV thread took 334 ms. The fixture's adapter accounted for 484 ms, about 20.0 percentage points of the total. The enclosing Go sampling interval recorded 10.5 ms of GC CPU, compared with 76.1 ms above the threshold. Neither a GC spike nor a new per-byte processing cost explains this peak.

## Matching the delivery rate on a separate Intel runner

[Actions 49380341677](https://github.com/XIIIFOX/flutter_vless/actions/runs/49380341677/job/151977003519) alternated the order of six 75 MiB pairs. Each arm ran for 15 s at the same mean offered rate. The recovery arm delivered the final two 25 MiB at the observed rates. To keep the volume and time equal, its slow leg was 62 ms shorter than window 671. The sender did not insert the original stalls. The [full CSV](evidence/intel-catchup-2026-12-14/replay.csv) and [paired results](evidence/intel-catchup-2026-12-14/replay.json) include every window.

| Pair | Steady / recovery windows | Mbit/s | CPU | CPU ms per 25 MiB |
| --- | --- | ---: | ---: | ---: |
| 1 | 3 / 6 | 41.64 / 90.68 | 30.78 / 55.99% | 1,550 / 1,295 |
| 2 | 12 / 9 | 42.00 / 85.32 | 29.20 / 64.39% | 1,458 / 1,583 |
| 3 | 15 / 18 | 41.95 / 87.02 | 29.77 / 57.63% | 1,488 / 1,389 |
| 4 | 24 / 21 | 41.90 / 85.79 | 39.00 / 61.17% | 1,952 / 1,495 |
| 5 | 27 / 30 | 41.93 / 86.93 | 26.69 / 58.15% | 1,335 / 1,403 |
| 6 | 36 / 33 | 41.73 / 86.20 | 30.32 / 57.37% | 1,524 / 1,396 |

All six fast windows crossed 50%, plus two intermediate windows near 60 Mbit/s. All 18 uniform windows stayed below 50%. The median recovery/steady ratio was 2.070 for throughput, 1.914 for CPU percentage and 0.925 for CPU time per 25 MiB. Window 9 peaked at 64.39% with only 64 ms between verifications at worst. High throughput alone was enough to reproduce the symptom. Across 180 s the rate was 41.938 Mbit/s, mean CPU 31.33%, peak RSS 25.97 MiB and the longest gap 816 ms. All 943,718,400 bytes plus 52,428,800 after reconnect matched. The peak check failed as designed.

## The 1,020 ms reconnect

The original progress clock began just after TCP connect. The full phase including initialization and the 345 ms connect took 1,492 ms to verify its first block.

| Sequential client span | Original reconnect, ms |
| --- | ---: |
| Nonce start to entry into the ready sample | 936.484 |
| Ready sample through initial CPU reading | 52.522 |
| Initial CPU reading to entry into first read | 30.876 |
| Read through verification | 0.232 |

The two synchronous memory samples occupied 51.876 and 30.203 ms of these spans. The first blocked the signal allowing the sender to run. The second delayed the client while the sender could already write. The first sample alone lasted longer than the 20.115 ms excess. Without intermediate timestamps in that run, the preceding 936 ms cannot be allocated conclusively. The independent timer and TCP flow both slowed, but similar delays occurred elsewhere. The Go cycle count stayed at 91 across the handshake. No recorded evidence identifies a GC pause as the cause.

The hourly test now retains the original start time, all 77 memory observations, and the same byte, CPU and continuity checks. It takes task and allocator counters during transfer, walks virtual memory mappings after shutdown, and encodes the two startup samples after the first reporting interval. The test records the sender and client clocks separately. A separate process opens its own local TCP connection once a second in addition to the direct data stream, timer and fixed amount of work.

## Intel recheck on the published cores

[Actions 49380060210](https://github.com/XIIIFOX/flutter_vless/actions/runs/49380060210/job/151975990223) passed all 722 windows. The [manifest](evidence/intel-catchup-2026-12-14/manifest.json) records the artifact IDs and SHA-256 digests. Both runs and the original incident used identical Xray and HEV r2 libraries and the same consumer bridge. Measurements cover macOS 26.7.3 x86_64, native TCP, an owned utun interface and a local Vision peer. The signed Network Extension uses Apple's packet flow in place of the test adapter. Its CPU usage cannot be read from these tests.

| Interval | Mbit/s | Mean / peak CPU | Peak RSS MiB | Max verification gap ms |
| --- | ---: | ---: | ---: | ---: |
| 0–15 min | 41.942 | 27.01% / 45.05% | 28.06 | 739.86 |
| 15–30 min | 41.944 | 25.18% / 40.04% | 28.14 | 352.96 |
| 30–45 min | 41.942 | 25.18% / 38.11% | 28.84 | 851.44 |
| 45–60 min | 41.942 | 25.72% / 33.65% | 28.92 | 683.59 |
| Full hour | 41.943 | 25.77% / 45.05% | 28.92 | 851.44 |
| Reconnect, 10 s | 41.885 | 26.87% / 26.95% | 29.21 | 166.63 |

All 18,874,368,000 bytes in the hour and 52,428,800 after reconnect matched. The client TCP counters showed no retransmissions or out-of-order bytes. No sends needed a retry. The worker stopped cleanly, and the runner restored the original route. See [all transfer windows](evidence/intel-catchup-2026-12-14/recheck-transfer.csv), [transfer checks and gaps](evidence/intel-catchup-2026-12-14/recheck-transfer.json) and [memory samples](evidence/intel-catchup-2026-12-14/recheck-memory.csv).

The fastest window in the hour was 53.48 Mbit/s. This hour did not exercise the 86.73 Mbit/s condition. Peak residual CPU occurred at window 108 with 42.17 Mbit/s. The independent fixed-work control cost 7.49 ms versus its 3.25 ms hourly median. The **whole process** peaked separately at 81.77% in window 692. That window comprised 40.43% client, 7.71% sender and 33.63% remaining CPU. The same residual definition was used for every pass and failure.

The 851 ms gap at block 164610 overlapped 636 ms of lateness in the direct stream and 370 ms of timer lateness. Those intervals overlap each other. The longest wait within a partly read block was 618 ms. No verification gap reached one second. There were still 25 gaps of at least 250 ms.

After the hour, verification took **166.63 ms** from the nonce and 336.86 ms from the start of the reconnect phase. TCP connect itself took 64.28 ms. The origin accepted the new connection 160.25 ms after the nonce started. Waiting for the origin accounted for 162.08 ms. Setup and preparation for reading took 0.41 ms, including 0.076 ms of memory sampling. The independent timer was late for a cumulative 82 ms during this interval. The nearest independent handshake was about 492 ms later, outside the interval. These observations locate most of the new delay before acceptance at the test origin. They do not isolate an individual hop in the older 936 ms interval.

### Paired startup comparison

On the same runner after cooldown, six pairs of fresh processes alternated which sampler ran first. Each process carried two ten-second phases. Here are the medians in milliseconds. The [26 startup records](evidence/intel-catchup-2026-12-14/startup.csv) include both connections of the separate hour as pair 0. The comparison below uses pairs 1 through 6 only.

| Phase | Nonce to verified block with VM walks | With light sampler | Setup plus pre-read with walks | With light sampler |
| --- | ---: | ---: | ---: | ---: |
| First connection | 75.69 | 12.80 | 66.99 | 0.59 |
| Reconnect | 70.18 | 12.12 | 60.42 | 0.37 |

The light sampler was faster for both phases in all six pairs. This confirms a measurement cost on the critical path. The short trials cannot establish how every reconnect will behave after an hour. No production code, clock origin, bandwidth cap or acceptance threshold changed. The 50% target is still exceeded in fast recoveries. See [test parameters and offline analysis](../../tool/fixtures/intel_attribution/README.md).
