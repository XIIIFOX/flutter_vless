# Published macOS Intel hour, 14 December 2026

The [memory follow-up on Intel and Apple Silicon](macos-memory-attribution.md) reproduced most of the RSS growth by replaying the two JSON reports without a tunnel. Ordinary probe runs now drain temporary Foundation objects after every reporting window.

[Actions run 49164025110](https://github.com/XIIIFOX/flutter_vless/actions/runs/49164025110/job/151239273024) completed the full transfer and reconnect. **Both the CPU and continuity limits were exceeded.** All bytes were verified in order. The CPU peak and the only second-long gap were separate events. The continuity failure stopped the CI checks before the final CPU script. The offline check independently reconstructed all 722 CPU windows from the saved counters.

| Phase | Verified bytes | Mbit/s | CPU mean / peak | Windows ≥50% | Peak RSS MiB | Max verification gap ms | Max interior wait ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 3,600.047 s | 18,874,368,000 | 41.9425 | 26.41% / 60.47% | 1 / 720 | 32.87 | 1,069.33 | 1,068.93 |
| 10.002 s reconnect | 52,428,800 | 41.9350 | 32.09% / 32.45% | 0 / 2 | 33.39 | 271.68 | 3.40 |

Both sessions had zero send retries, zero backpressure waits and zero client-reported retransmitted or out-of-order bytes. These are application integrity and socket observations. They do not measure raw packet loss across the internet. The first verification after reconnect includes connection setup. The reconnect's first bulk block was verified 6.24 ms after the bulk clock started.

## Inputs and scope

The [manifest](evidence/intel-published-hour-2026-12-14/manifest.json) records the exact artifact digest, archive hashes, binary hashes, control observations and quarter-hour measurements. macOS 26.7.3 on the hosted x86_64 guest ran a kernel utun, local Vision peer, consumer bridge from `f5ed9874`, [Xray 26.11.9 r2](https://github.com/XIIIFOX/flutter_vless/releases/tag/xray-macos-v26.11.9-r2) and [HEV 2.15.0 r2](https://github.com/XIIIFOX/flutter_vless/releases/tag/hev-macos-v2.15.0-r2). Both release archives, their two linked libraries and the bridge have the same hashes as the [short replay](macos-intel-cpu-peaks.md#same-guest-rate-replay). There were no patches to these inputs. The fixture uses the desktop memory policy and MTU 4000. The original fixture calls this metrics-capable configuration `prepared`. Only the test adapter, source and client were instrumented. The job did not install a signed Network Extension.

The workload was 80 blocks of 65,536 bytes per second, or 41.94304 Mbit/s, the established rate for the 41.93 Mbit/s scenario. There was no deliberate catch-up phase. The client compared each byte with the expected payload. The original CPU limit of less than 50% of one core and verification deadline of less than one second were applied. See the [722 windows](evidence/intel-published-hour-2026-12-14/intel.csv), [analysis](evidence/intel-published-hour-2026-12-14/intel.json) and [offline reproduction](../../tool/fixtures/intel_attribution/README.md#published-intel-hour).

## CPU at 15–20 seconds

The established CPU measure subtracts the synthetic origin and client threads from the fixture process. It includes the test utun adapter, Xray, HEV and the Swift bridge. For comparison the entire process averaged 32.13% and reached 83.49%, with 16 of 720 windows at or above 50%. The independent control process and peer are separate.

Window 4 reached 60.47% over 5.002 seconds at 41.929 Mbit/s. There was no rate surge. Its longest gap was 156.00 ms. The next highest residual was 48.43% in window 707. The 95th and 99th percentiles by nearest rank were 33.52% and 42.14%.

| Work | Hour median | Window 4 | Ratio |
| --- | ---: | ---: | ---: |
| Residual CPU ms per 25 MiB | 1,363.65 | 3,024.67 | 2.22× |
| HEV CPU ms per 25 MiB | 368.10 | 720.64 | 1.96× |
| Test utun adapter CPU ms per 25 MiB | 341.42 | 790.01 | 2.31× |
| Client CPU ms per 25 MiB | 198.91 | 697.48 | 3.51× |
| Origin CPU ms per 25 MiB | 77.26 | 453.87 | 5.88× |
| Separate control CPU ms per fixed operation | 3.19 | 10.17 | 3.19× |

The adapter accounted for 15.79 percentage points in the peak window. The remainder was 44.68 points. Adapter work is attributed on batch completion, which can straddle window boundaries. Neither value estimates a signed extension. The full 60.47% stays in the check. The additional CPU time above the threshold was 523.84 ms. Even the entire enclosing interval of Go GC accounted for just 7.11 ms of CPU.

Window 4 also had the highest mean independent thread cost in the hour. This remained true after dropping the two costliest control samples from every window. The control repeatedly performed 256 local datagram exchanges and a SHA-256 computation on 512 KiB. Both packet counts in the transfer were below their hourly medians. The independent timing and elevated cost of several threads are consistent with a guest-wide slowdown. They cannot identify the exact underlying cause or quantify a contribution from the library.

## Delay at 10 min 19 s

Window 124 measured 24.44% residual CPU. The client had read 65,520 of 65,536 bytes from block 49463 and waited 1,068.93 ms for the last 16 bytes. The origin had returned from sending the block 7.53 ms before that wait. The interval between consecutive completed verifications was 1,069.33 ms.

The control process ran plain TCP without Xray, HEV or utun. It paused for 1,059.71 ms starting 6.51 ms before the interior wait. The intervals overlapped for 1,053.21 ms. The independent timer also woke 860.54 ms late. This strongly supports a simultaneous runner delay. The clocks do not establish that the entire VM stopped.

The hour contained 15 verification gaps of at least 250 ms, including one at least one second long. The longest interior receive reached 100 ms in 36 blocks, 250 ms in ten blocks and one second in one block. These are overlapping counts. The eight longest saved verification events all overlapped a late timer and direct TCP progress delay.

## Development over time

Each quarter consists of exactly 180 windows of 25 MiB. RSS is the sampled resident memory of the entire probe. The live Go heap was 1.67 MiB at all four quarter boundaries. The RSS increase alone does not establish a Go leak.

| Approximate minutes | Mean CPU | Peak CPU | Peak RSS MiB | Max verification gap ms |
| --- | ---: | ---: | ---: | ---: |
| 0–15 | 26.90% | 60.47% | 27.97 | 1,069.33 |
| 15–30 | 23.64% | 48.22% | 29.62 | 628.24 |
| 30–45 | 26.06% | 31.25% | 31.23 | 129.37 |
| 45–60 | 29.04% | 48.43% | 32.87 | 360.83 |
