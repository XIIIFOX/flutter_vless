# Why RSS rose with a stable Go heap on macOS

The [Intel follow-up](macos-intel-catchup-startup.md) isolates the sampler delay, reproduces the high-speed catch-up, and reports the repeated hour on the same published libraries.

On 14 December 2026 two hosted Macs reproduced the growth in the test client's five-second reports. The [original Intel hour](macos-intel-published-hour.md) had risen from 27.97 to 32.87 MiB of sampled peak RSS between the first and fourth quarters. Two JSON reports alone reproduced about 4.66 MiB of that 4.90 MiB increase without a tunnel. Temporary Foundation allocations were released when the enclosing autorelease pool drained. This explains most of the observation. No growing live allocation in Xray or HEV was identified by these tests.

The [normal test client](../../tool/fixtures/macos_native_tcp_utun_probe.swift) now drains an autorelease pool around the two periodic report paths and the minute-level runtime measurement. It keeps all counters and the 60 Go observations. The change is limited to the testing tools. The signed VPN extension does not run this reporting loop.

## One hour under load on each architecture

The [Intel job](https://github.com/XIIIFOX/flutter_vless/actions/runs/49358910573/job/151900259859) and [Apple Silicon job](https://github.com/XIIIFOX/flutter_vless/actions/runs/49362397003/job/151912795362) ran the same instrumented client against unchanged published Xray and HEV r2 libraries and the same consumer bridge. The initial Apple Silicon job never acquired a runner. The retry selected only macOS 26 ARM64. The [manifest](evidence/macos-memory-2026-12-14/manifest.json) records identical hashes of the two universal archives, libraries, bridge and generated Swift test source. Both guests ran macOS 26.7.3. See the [reproduction instructions](../../tool/fixtures/intel_attribution/README.md#memory-attribution-on-intel-and-apple-silicon).

Within each hour a single connection carried 80 blocks of 64 KiB per second. No core restart, forced GC or allocator purge occurred between quarters. In quarters 1 and 3 the reporting thread kept its autoreleased objects for 180 reports. In quarters 2 and 4 it drained them after each report. Every quarter also had an outer pool to measure the immediate change on release. The diagnostic sampler used its own pool.

| Minutes | Report lifetime | Intel in-use growth MiB | Intel freed at boundary MiB | ARM64 in-use growth MiB | ARM64 freed at boundary MiB |
| --- | --- | ---: | ---: | ---: | ---: |
| 0–15 | Quarter | 1.610 | 1.566 | 1.594 | 1.548 |
| 15–30 | One window | 0.046 | 0.003 | 0.040 | 0.000 |
| 30–45 | Quarter | 1.597 | 1.548 | 1.587 | 1.548 |
| 45–60 | One window | 0.047 | 0.004 | 0.035 | 0.000 |

Growth measures the change in malloc bytes in use from the start to just before draining the outer pool. Freed bytes measure the immediate drop across that drain. The mean 15-minute growth decreased by **97.1% on Intel** and **97.6% on ARM64**. Those percentages describe the change in active allocations in this experiment. They do not measure total RSS savings. The quarters are sequential, and both runs deliberately retained the original behavior for half the hour.

| Architecture | Peak RSS by quarter, MiB | Go live heap at quarter ends, MiB | Malloc in use 15 s after stop / after reconnect stop, MiB |
| --- | --- | --- | ---: |
| [Intel samples](evidence/macos-memory-2026-12-14/intel-memory.csv) | 28.27 / 28.32 / 28.50 / 28.60 | 1.665 / 1.665 / 1.665 / 1.664 | 0.316 / 0.310 |
| [ARM64 samples](evidence/macos-memory-2026-12-14/arm64-memory.csv) | 37.53 / 37.88 / 37.98 / 38.03 | 1.625 / 1.627 / 1.632 / 1.632 | 0.283 / 0.281 |

RSS measures resident pages and can stay high while freed space is reused. For example, on Intel at minute 45 malloc use dropped from 2.241 to 0.693 MiB, while RSS moved from 28.50 to 28.44 MiB. On ARM64 the corresponding RSS remained 37.98 MiB. After the reconnect and 15 s idle, RSS was 28.74 MiB on Intel and 40.30 MiB on ARM64. The two idle observations do not test repeated reconnects over many hours. The raw Intel malloc block counter grew to more than six million with less than 1 MiB in use. It was inconsistent with the byte measurements and was excluded from attribution.

## Isolating report serialization

Each guest separately replayed the same 720 pairs of adapter and performance reports from its own log, with no traffic or tunnel libraries. Each combination ran in a fresh process. The table compares the samples at reports 180 and 720, before the final pool drained.

| Guest | RSS growth without per-report pool | RSS growth with pool | In-use growth without / with pool |
| --- | ---: | ---: | ---: |
| [Intel controls](evidence/macos-memory-2026-12-14/intel-memory.json) | 4.660 MiB | 0.000 MiB | 4.630 / <0.001 MiB |
| [ARM64 controls](evidence/macos-memory-2026-12-14/arm64-memory.json) | 4.656 MiB | 0.016 MiB | 4.646 / 0.016 MiB |

Each report on its own accounted for roughly half the allocations. In the Intel two-report replay, the final drain brought active allocations from 8.846 MiB back to the initial 2.675 MiB within 48 bytes. RSS remained at 13.555 MiB. The distinction between live bytes and resident pages is visible even in the absence of Go.

An additional [local serialization-only replay of the original Intel log](evidence/macos-memory-2026-12-14/original-log-replay.json) included its saved Go metrics. Growth in active allocations was 4.765 MiB before the fix and 0.114 MiB with the per-report pool. Keeping the decoded runtime history accounts for a small residual. This control used the existing JSON records and never started a tunnel. Neither the tests nor a flat Go heap alone can rule out every possible leak in an installed extension.

## Transfer checks

Each hour verified exactly 18,874,368,000 bytes. Each reconnect verified another 52,428,800. Both sessions on both platforms reported zero client TCP retransmitted bytes and zero send retries. CPU below is the original residual on one core, including the test adapter and excluding the source and client threads.

| Architecture and phase | Mbit/s | Mean / peak CPU | Windows ≥50% | Longest verification gap ms |
| --- | ---: | ---: | ---: | ---: |
| [Intel hour](evidence/macos-memory-2026-12-14/intel-transfer.csv) | 41.94295 | 25.27% / 53.15% | 1 / 720 | 927.51 |
| Intel reconnect | 41.91104 | 24.08% / 25.33% | 0 / 2 | 1,020.11 |
| [ARM64 hour](evidence/macos-memory-2026-12-14/arm64-transfer.csv) | 41.94276 | 12.24% / 16.67% | 0 / 720 | 311.43 |
| ARM64 reconnect | 41.67859 | 10.22% / 10.33% | 0 / 2 | 115.10 |

Apple Silicon passed. Intel failed continuity on block zero after reconnect. The gap includes setup. Bulk verification of that block took 31.11 ms from the bulk clock origin. An independent check of the saved CPU counters found window 673 at 53.15% while catching up at 86.73 Mbit/s. Its 25 MiB took 2.418 seconds. The cost of the same volume was 0.98 times the median. No sample was removed or adjusted.

The memory sampler ran synchronously and contributed to elapsed times. On Intel it took a median 30 ms per observation and up to 719 ms during initial setup. These memory runs cannot establish the latency of the production extension. The [Intel](evidence/macos-memory-2026-12-14/intel-transfer.json) and [ARM64](evidence/macos-memory-2026-12-14/arm64-transfer.json) summaries retain the separate delivery and performance checks.
