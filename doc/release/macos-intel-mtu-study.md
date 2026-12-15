# Intel recovery peaks and packet size on 15 December 2026

The [follow-up on TCP grouping and concurrent UDP](macos-concurrent-udp-and-tcp.md) checks queue allocations, isolates CPU by process and separates one-way delivery from bidirectional load.

**The candidate failed the one-hour CPU and continuity requirements.** All three CPU breaches occurred during early recoveries at 86–87 Mbit/s. A separate 1.063 s interruption coincided with delayed controls outside the tunnel. Increasing the tunnel MTU reduced CPU cost per byte in a crossover. The change remains experimental.

These runs follow the [window 673 investigation](macos-intel-catchup-startup.md). They use a private macOS kernel utun, a local Vision peer, the consumer's Swift packet bridge and published r2 Xray on GitHub-hosted Intel. HEV was rebuilt in each job with a higher MTU limit and room for the larger UDP replies. The Swift bridge and Xray hashes match the published comparison. See the [artifact and input hashes](evidence/intel-mtu-2026-12-15/manifest.json) and [reproduction instructions](../../tool/fixtures/intel_attribution/README.md#intel-mtu-experiments). The installed Network Extension uses a different adapter. This experiment leaves the released framework and Example unchanged.

CPU is a percentage of one core. Each sample covers 25 MiB verified, divided by the actual elapsed time. Only the synthetic client and origin thread costs are removed. The test adapter stays in the metric. Averages use total CPU time divided by total wall time. Every window must stay below 50%, every verified progress gap below one second, and each phase within 1% of 41.94304 Mbit/s with exact delivery. All failures remain in the tables and reports.

## One hour with a burst at each end

[Actions 49495322732](https://github.com/XIIIFOX/flutter_vless/actions/runs/49495322732/job/152371775256) failed. The connection ran for 3,600.02 s with MTU 8000, MSS 7960 and five UDP receive buffers. Six pairs in each of the first and last three minutes alternate steady delivery and a recovery. Each recovery slows down, accelerates and delivers the last 25 MiB in about 2.42 s. The middle 54 minutes use uniform deadlines. The first and last rows describing recoveries below count only their fast windows.

| Segment | Mbit/s | Mean CPU | Peak CPU | ≥50% / windows | Peak sampled RSS, MiB | Largest gap, ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Six early recoveries, fast windows | 86.38 | 50.84% | 62.03% | 3 / 6 | 26.29 | 77.3 |
| Uniform middle | 41.94 | 23.26% | 38.45% | 0 / 648 | 27.20 | 1,063.0 |
| Six late recoveries, fast windows | 86.63 | 37.46% | 43.16% | 0 / 6 | 27.20 | 52.1 |
| Whole first connection | 41.94 | 23.07% | 62.03% | 3 / 720 | 27.21 | 1,063.0 |
| Separate reconnect, 10 s | 41.98 | 18.03% | 18.20% | 0 / 2 | 27.79 | 989.4 |

All 18,874,368,000 bytes and another 52,428,800 after reconnect matched. The client recorded zero retransmitted and out-of-order bytes. There were no adapter send retries or bridge backpressure waits. First-connection RSS rose from 22.88 MiB at the first window to 27.21 MiB at the last. Go live heap changed from 1.56 to 1.67 MiB across 85 GC cycles. One run cannot establish a leak or exclude one. The complete [722 windows](evidence/intel-mtu-2026-12-15/hour.csv), [summary](evidence/intel-mtu-2026-12-15/hour.json) and [incident clocks and pairs](evidence/intel-mtu-2026-12-15/incident.json) retain the separate measurements.

### What drove the percentage

| Window | Mbit/s | CPU | CPU ms per 25 MiB | Paired steady CPU ms | HEV ms | Adapter ms | CPU ms over limit | GC ms in enclosing interval |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 6 | 86.71 | 62.03% | 1,500 | 1,151 | 397 | 354 | 290.83 | 8.97 |
| 18 | 86.33 | 50.56% | 1,228 | 1,253 | 358 | 273 | 13.67 | 13.02 |
| 21 | 86.83 | 53.52% | 1,293 | 1,096 | 370 | 297 | 84.95 | 13.02 |

The early recoveries consumed 5.04% more CPU time per 25 MiB than the six paired steady windows. CPU rose from 23.45% to 50.84% because about twice as many bytes moved per second. Window 18 used less CPU time than its steady partner. The later recoveries used 4.31% less CPU time than their partners. Each GC figure covers a larger measurement interval. Windows 18 and 21 share that interval. GC alone cannot account for the largest peak.

The independent process timed local datagram operations and a 512 KiB hash. Fixed work averaged 4.05 ms in early recoveries and 2.69 ms in late ones. Over the 648 uniform windows the Spearman correlation of CPU ms per 25 MiB with simultaneous independent cost was 0.713, or 0.630 for successive differences. This supports a contribution from changing runner conditions. Fast windows contain only 9–10 control samples. In window 6 a 23.12 ms sample raised the mean to 5.26 ms. The attribution remains uncertain for individual peaks.

As a separate post-hoc check, compare each breach with the uniform windows where both independent operations had similar mean CPU times (larger/smaller ≤1.10 for each). Delivery rates deliberately differ. Windows 6, 18 and 21 used +0.51%, −3.69% and +6.58% CPU time per 25 MiB relative to the medians of 9, 39 and 69 matching windows. This leaves some unexplained cost, especially at window 21. At window 6 the measured 2.418 s deadline allowed about 1,209 ms of CPU. Meeting it at the same speed would require another 19.4% reduction from 1,500 ms.

The whole process peaked at 88.59% with both synthetic endpoints. In window 6 the adapter alone used 14.63 percentage points. Removing its measured time would give a peak of 47.39%. That subtraction is diagnostic only. It cannot predict CPU for a signed extension.

### What stalled in window 366

Block 146085 began at byte 9,573,826,560. The test adapter bracketed one call to `sendFrame` between guest uptimes 2613.719929568 and 2614.762404623. The 7,960-byte segment ended at byte offset 21,872 within the block. The client already had exactly that prefix when it began the next receive at 2613.720597430, within **0.668 ms** of the first marker. It then waited 1,048.27 ms for subsequent data. The 1,042.48 ms interval around the write includes any delay in returning or recording the trailing marker.

During that write interval the separate timer accumulated 1,012.48 ms of late time and a separate TCP flow accumulated 1,008.09 ms. Both totals count the union of overdue intervals for that control and overlap each other. These observations support a broad runner slowdown. The available clocks cannot distinguish suspension of the sending thread from time inside the system call. No tunnel restart or missing bytes were observed.

The reconnect had a separate timeline. Its first verified block took 1,298.33 ms from phase start, including 171.06 ms connecting. The progress clock began after connect and measured 989.43 ms. The origin accepted at +784.63 ms and took another 66.35 ms to read the nonce. Setup took 1.31 ms. A concurrent loopback handshake started 152.08 ms late and took 0.74 ms once started. The precise source of delay before accept remains unresolved.

## Comparing packet sizes on one guest

[Actions 49492280601](https://github.com/XIIIFOX/flutter_vless/actions/runs/49492280601/job/152361627092) failed two baseline windows. All four 180 s legs used one experimental HEV archive with ten buffers, in MTU order 4000, 8000, 8000, 4000. Each had a separate 10 s reconnect. The observed IPv4 MSS changed from 3960 to 7960. All 3,984,588,800 bytes matched across the four legs and reconnects. See [all 152 windows](evidence/intel-mtu-2026-12-15/comparison.csv) and [matched pairs](evidence/intel-mtu-2026-12-15/comparison.json).

| MTU | Segment | Mbit/s | Mean CPU | Peak CPU | ≥50% / windows | CPU ms per 25 MiB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 4000 | Both first connections | 41.936 | 19.29% | 55.03% | 2 / 72 | 965 |
| 8000 | Both first connections | 41.939 | 12.73% | 27.23% | 0 / 72 | 637 |
| 4000 | Fast recoveries | 86.76 | 40.07% | 55.03% | 2 / 12 | 968 |
| 8000 | Fast recoveries | 86.53 | 26.01% | 27.23% | 0 / 12 | 630 |
| 4000 | Reconnects | 41.95 | 19.25% | 24.98% | 0 / 4 | 962 |
| 8000 | Reconnects | 41.86 | 12.59% | 13.27% | 0 / 4 | 631 |

First-connection packet count across both directions fell from 778,446 to 431,111. CPU per 25 MiB fell 34.0%. The independent work also ran about 12.5% faster during the larger MTU legs. To check sensitivity, pair identical positions in adjacent AB and BA legs and require ratios within 1.10 for each independent operation and 1.05 for speed. Only 16 of 72 pairs met these post-hoc criteria. Each favored MTU 8000. Mean CPU time fell from 864 to 627 ms per 25 MiB (27.5%), or from 657 to 488 ms (25.8%) outside the measured adapter. Both baseline breaches were outside that subset. This supports reducing packet work, with no guarantee on worst-case CPU.

## UDP and rollout constraints

[Actions 49495863484](https://github.com/XIIIFOX/flutter_vless/actions/runs/49495863484/job/152373594382) passed [all 16 combinations](evidence/intel-mtu-2026-12-15/udp-trains.csv) of MTU, buffer count, IPv4, IPv6 and FakeDNS A/AAAA. Each case checked the largest request and reply, rejection of MTU + 1 in the Swift codec and 64 bursts of 12 datagrams with unique IDs. At MTU 8000 the IPv4 and IPv6 payload limits were 7,972 and 7,952 bytes. The bursts delivered 12,288 datagrams and 15,667,200 bytes each way with no mismatch. The slowest burst took 13.15 ms with ten buffers and 27.54 ms with five. Separate boundary checks also ran with the [crossover](evidence/intel-mtu-2026-12-15/comparison-udp.json) and [hour](evidence/intel-mtu-2026-12-15/hour-udp.json).

The larger HEV receive slot includes the maximum SOCKS5 address overhead. Ten such slots raise the task stack floor from 86,016 to 102,820 bytes. Five restore the original floor and reserve 41,170 bytes of receive payload space per session versus 42,340 in the released configuration. Queued packets have separate allocations sized by MTU. A congested queue could still retain roughly twice as much memory per session.

Keep this candidate out of the release until the consumer capability check, sustained concurrent UDP queue pressure and a signed extension have been tested. Current consumers require HEV to report exactly 4000. A useful next measurement is per-thread CPU and scheduling around an occasional slow adapter write, with the original CPU and continuity limits intact.
