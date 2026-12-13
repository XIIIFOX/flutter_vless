# Intel progress gaps and CPU peaks on macOS, 13 December 2026

## Scope and checks

GitHub-hosted x86_64, macOS 26.7.3, four logical CPUs. The Vision fixture uses a kernel utun, loopback peer, Xray r2, the HEV UDP candidate and the Swift bridge from consumer `f5ed9874`. The grouped variant changes the internal transport and stays experimental. The probes run outside the signed Network Extension. None of the results measure an installed VPN or internet throughput.

For each phase require exactly 5,242,880 bytes per scheduled second, verified in order, a rate within 1% of 41.94304 Mbit/s, a verified progress gap below one second and every residual CPU window below 50% of one core. The residual subtracts only the synthetic client and origin threads from the fixture process. The separate peer and independent control have their own processes. RSS is the peak sampled for the fixture process. No windows are censored or corrected for estimated host cost.

The [analysis protocol](../../tool/fixtures/intel_attribution/README.md) describes the controls. The additional direct stream starts a minute before Vision and continues a minute after reconnect. It adds load, so different guests cannot give a clean speed comparison between the bridges. Timestamps are local to each guest. The client checks one 64 KiB block at a time. A gap is the time between verifications, including source delays and any time spent waiting for a data block. CPU checks use consecutive windows of approximately five seconds.

## Original 52.36% peak

In [comparison B](https://github.com/XIIIFOX/flutter_vless/actions/runs/49023783602) the last full window of the 180 s ordinary arm failed. The maximum gap in this window was 143.57 ms. The CPU peak and the second-long stalls occurred in different transfers.

| Measured quantity | Previous 35 windows, median | Last window |
| --- | ---: | ---: |
| Residual CPU | 27.59% | 52.36% |
| Process system CPU | 25.55% | 48.53% |
| HEV thread | 7.46% | 12.82% |
| Client thread | 3.99% | 9.43% |
| Generator thread | 1.66% | 3.99% |
| Downlink packets/s | 1,411 | 1,434 |
| Independent fixed socket task, median CPU | 1.738 ms | 6.336 ms |

The external socket task had its most expensive window in the 248-window comparison. At 1.017 s after the last verified block, before reconnect, external socket and SHA work still took 9.066 and 8.093 ms, both above their 97th percentiles. At +1.887 s both were under 1.5 ms. Teardown could still be active. The small change in packet volume and 3.54 ms of GC CPU in the last minute cannot account for a 24.77 percentage point increase. System time and thread CPU overlap. See the [joined historical timestamps and source digests](evidence/intel-attribution-2026-12-13/history.json).

## Independent TCP

The [standalone hour](https://github.com/XIIIFOX/flutter_vless/actions/runs/49085586070/job/150990172902) used ordinary TCP on localhost with no library, HEV, Xray or utun. All 18,874,892,288 bytes matched over 3,600.25 s, 41.9413 Mbit/s at 4.19% CPU for the entire control process. Block 131932 was already generated before previous verification. The next verification took **1,247.09 ms**. The independent timer's longest interval was 1,291.19 ms. The job failed the continuity check. Artifact creation also timed out. The [log receipt](evidence/intel-attribution-2026-12-13/direct-log.json) cannot establish whether the two maxima coincided. This reproduces a second-long stall without the packet path.

## First paired hours

[Actions run 49085812501](https://github.com/XIIIFOX/flutter_vless/actions/runs/49085812501) at `458a4d87` used relative sleep in both senders. All 18,874,368,000 bytes per hour and 52,428,800 per reconnect matched. Both jobs failed CPU. The grouped hour also failed continuity.

| Bridge | Phase | Mbit/s | Residual mean / peak | Windows ≥50% | Whole process peak | Peak RSS MiB | Max gap ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Ordinary](evidence/intel-attribution-2026-12-13/paired-control.csv) | 60 min | 41.9430 | 23.75% / 57.36% | 4/720 | 76.38% | 30.59 | 469.85 |
| Ordinary | Reconnect 10 s | 41.9670 | 21.62% / 23.88% | 0/2 | 29.54% | 31.14 | 622.16 |
| [Grouped](evidence/intel-attribution-2026-12-13/paired-batch.csv) | 60 min | 41.9428 | 26.97% / 69.59% | 1/720 | 88.25% | 30.23 | 1,003.03 |
| Grouped | Reconnect 10 s | 41.9264 | 26.15% / 26.49% | 0/2 | 31.91% | 30.63 | 108.47 |

### Locating the pause

The [grouped job](https://github.com/XIIIFOX/flutter_vless/actions/runs/49085812501/job/150990867551) reached 1,003.03 ms between verifications of blocks 43726 and 43727. The sender requested 11.32 ms of relative sleep. The next sample came 1,004.24 ms later. The sender missed its deadline by 992.92 ms. HEV had acknowledged all preceding bytes and its last read found no data. The direct stream and wake thread continued to advance. They show no simultaneous one-second freeze of the whole VM.

| Block 43727 event | ms from previous verification |
| --- | ---: |
| Test source entered pacing | −6.24 |
| Block due | 5.08 |
| Payload preparation began | 998.00 |
| Origin send returned | 998.43 |
| HEV began reading the first byte | 999.18 |
| First corresponding utun write completed | 999.72 |
| Client verified the complete block | 1,003.03 |

The origin consumed most of this interval before sending data. The remaining time after send was 4.60 ms. The production packet path cannot forward an ungenerated block. The observations cannot distinguish a delayed wake from descheduling around the sleep call. The [ordinary job](https://github.com/XIIIFOX/flutter_vless/actions/runs/49085812501/job/150990867235) reached 469.85 ms during its hour, overlapping a 428 ms direct gap. Its reconnect gap included 610.66 ms before payload preparation. Both bridges had zero backpressure waits, send retries and client TCP retransmit bytes. The byte ledgers agreed at the end of all phases. Exact application delivery does not measure raw network packet loss.

Some shorter gaps include time between the sender and HEV. For example, during the grouped 553.70 ms event, 462.90 ms passed from send return to HEV read start as independent work also fell behind. No receipt inside that interval separates peer, Xray and scheduling. The older 1,133 ms case included 695 ms before utun resumed after send. The older 1,941 ms reconnect stalled after 23,736 bytes had reached utun. The evidence for the late sender cannot be extended to those cases. See the [previous analysis](macos-intel-udp-diagnostics.md).

### CPU alignment

A separate process repeated 256 local datagram exchanges and SHA-256 over 512 KiB about four times per second. The table uses mean thread CPU per repetition within each window. The median of those means was 2.711 ms on the ordinary guest and 3.392 ms on the grouped guest. All five threshold failures clustered into three episodes. The per-window median comparison and the supplementary arithmetic means are both retained in the CSV.

| Bridge | End s | Residual | Control CPU ms | Within-hour percentile | GC CPU in enclosing minute ms | Max gap ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Ordinary | 1345 | 52.80% | 7.971 | 99.86 | 47.95 | 135.93 |
| Ordinary | 1350 | 52.19% | 6.858 | 99.17 | 47.95 | 115.64 |
| Ordinary | 1355 | 57.36% | 7.027 | 99.31 | 47.95 | 116.53 |
| Ordinary | 3365 | 54.19% | 8.019 | 100 | 6.68 | 139.08 |
| Grouped | 490 | 69.59% | 9.902 | 100 | 46.45 | 246.72 |

For these two guests, only zero shift among 720 cyclic alignments of fixed work with the failing windows gave the highest mean. This descriptive check preserves the three consecutive failures. The first three rows share one GC sample. Even concentrating its full reported cost in one five-second window would add under one percentage point. The hourly GC CPU was about 0.012% on both guests, with 84 cycles each. Speed and CPU cannot be inferred from one another.

The preselected 20 s band around uptime 187 s modulo 1,200 contained 4/5 ordinary and 1/5 grouped utun resumptions after gaps of at least 250 ms. This periodic pattern alone does not identify an OS task. [Ordinary events](evidence/intel-attribution-2026-12-13/paired-control.json) and [grouped events](evidence/intel-attribution-2026-12-13/paired-batch.json) retain signed timings for the slowest receive in every reported gap.
