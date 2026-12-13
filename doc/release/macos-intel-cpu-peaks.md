# Intel CPU peaks at equal transfer volume

The [subsequent hour with published archives](macos-intel-published-hour.md) had one CPU window above 50% and one second-long verification gap. All bytes matched.

The [three Intel hours](macos-intel-block-progress.md) delivered 56,623,104,000 bytes in total. Four of 2,160 windows reached 50% of one core. One was a recovery in throughput. The other three coincided with higher CPU costs across several threads and a separate process. The strongest evidence of a shared slowdown is in burst 40 and workers 220. Steady 461 leaves the most uncertainty about the contribution from the library. These are measurements of native fixtures on GitHub-hosted Intel macOS, outside a signed Network Extension.

## Four windows

Every row represents 400 verified 64 KiB blocks, exactly 25 MiB. The denominator is elapsed wall time. The numerator is CPU time for the process minus the synthetic client and origin. It includes HEV, Xray, Swift, the test utun adapter and diagnostic clocks. Whole-process system time overlaps these components. It must never be added to them.

| Run and window | Seconds | Mbit/s | Residual CPU | CPU ms per 25 MiB | CPU ms above 50% | Enclosing GC CPU ms | RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Steady 368](evidence/intel-cpu-peaks-2026-12-13/steady.json) | 3.551 | 59.06 | 52.67% | 1,870 | 94.67 | 8.42 | 30.83 |
| Steady 461 | 5.013 | 41.84 | 51.43% | 2,578 | 71.45 | 10.29 | 31.34 |
| [Burst 40](evidence/intel-cpu-peaks-2026-12-13/burst.json) | 5.065 | 41.41 | 52.33% | 2,650 | 117.93 | 4.91 | 28.95 |
| [Workers 220](evidence/intel-cpu-peaks-2026-12-13/workers.json) | 5.004 | 41.91 | 59.10% | 2,957 | 455.43 | 29.61 | 29.77 |

The GC column includes the full enclosing Go sample period. Even charging it all to the peak accounts for at most 14.4% of the CPU over the threshold. The data do not indicate a GC surge. No window had a recorded bridge backpressure wait. No hour reported a retry on send or a client retransmitted byte. The three non-recovery windows had within 1% of their respective median packet counts in each direction. Traffic volume, extra packets and a sustained CPU loop would produce different signatures.

**Steady 368.** Window 367 took 6.098 s at 34.39 Mbit/s and consumed 1,898 ms of residual CPU. Window 368 consumed slightly less CPU for the same bytes. It processed them in 3.551 s as the sender caught up with its absolute schedule. Spreading 1,870 ms over five seconds would give 37.40%. That is a sensitivity calculation only. The actual 52.67% still fails. The cost per 25 MiB was 21% above the median of the hour, ranking 33rd of 720.

**Steady 461.** At ordinary throughput, residual cost per 25 MiB was the highest of the hour. Client cost ranked second and source cost ranked first even though both are deducted. The independent fixed operation rose to 14.38 and 14.88 ms at +2.99 and +3.58 s. The window median of individual operations was only 3.62 ms. A few concentrated delays mattered. The mean rose to 4.98 ms. During the first 55 s of the independent process, before launch of the Vision child, one five-second interval already averaged 5.70 ms for that same operation. This guest could exhibit such costs without the library running. It cannot tell us precisely how much of window 461 came from the guest.

**Burst 40 and workers 220.** Independent fixed work reached the most expensive and second most expensive windows of their respective hours. The burst window included one 115.97 ms control operation. The result survives removing the two costliest control observations from every window. Workers 220 was a broader shift with an 8.43 ms median operation. The second-long receive stall in that hour occurred much later, in window 555 at 28.02%.

## Independent checks

The control runs 256 local datagram exchanges and SHA-256 on 512 KiB on its own thread, in a separate process without the tunnel. It records **thread CPU** every quarter second. For each window average the samples started during that window. The table compares each cost with the median of the same metric over its own 720 windows. All tunnel and synthetic thread costs use CPU milliseconds per 25 MiB. Control costs use milliseconds per fixed operation. Last column ranks only the sensitivity calculation after dropping the two most expensive control samples per window. Rank 1 is the most expensive.

| Window | Residual | HEV | Residual less HEV | Client | Source | Control | Control rank after dropping two |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Steady 368 | 1.21× | 1.06× | 1.27× | 1.37× | 1.02× | 1.14× | 34 / 720 |
| Steady 461 | 1.67× | 1.48× | 1.74× | 3.40× | 2.98× | 1.43× | 11 / 720 |
| Burst 40 | 2.91× | 2.55× | 3.05× | 5.01× | 9.39× | 6.09× | 4 / 720 |
| Workers 220 | 2.11× | 1.94× | 2.18× | 2.22× | 2.34× | 2.34× | 1 / 720 |

To check the timing across the entire sample, compare Spearman correlations of residual time with fixed-work CPU in the same window and its neighbors. The last column compares signed changes between consecutive windows. This helps distinguish a shared long-term trend from simultaneous changes. The analysis is descriptive and post hoc.

| Hour | Same window | Previous control | Next control | First differences |
| --- | ---: | ---: | ---: | ---: |
| Steady | 0.885 | 0.688 | 0.677 | 0.680 |
| Burst | 0.819 | 0.610 | 0.619 | 0.516 |
| Workers | 0.779 | 0.585 | 0.568 | 0.630 |

The control uses a different instruction mix. Dividing a measured peak by its control multiplier would give an unjustified CPU estimate. No CPU sample was trimmed, rescored or removed from the release checks. The evidence supports shared guest variability. These observations cannot identify a hypervisor event or distinguish additional Xray, Swift and test adapter costs inside the historical residual.

## Same-guest rate replay

[Actions 49154854905](https://github.com/XIIIFOX/flutter_vless/actions/runs/49154854905/job/151209896595) used the published r2 Xray and HEV binaries and unmodified Swift bridge from consumer `f5ed9874`. The [manifest](evidence/intel-cpu-peaks-2026-12-13/replay-manifest.json) records input hashes, archive digest and sender timing. This is an independent 180 s test with a 10 s reconnect. The three historical hours used extra instrumentation and a rebuilt HEV with UDP patches. No CPU change between guests can be attributed to a library change.

Each of six pairs had a steady 75 MiB transfer and a 75 MiB transfer with a slow period followed by recovery. The order alternated. Compare their last 25 MiB on the same guest. Target times were 5, 5, 5 s versus 5.35, 6.10, 3.55 s. The schedule models the volume and rate of the past event. It does not simulate a VM pause. The [38 observed windows](evidence/intel-cpu-peaks-2026-12-13/replay.csv) and [paired ratios](evidence/intel-cpu-peaks-2026-12-13/replay.json) include all deviations from schedule.

| Pair | Steady / recovery windows | Actual Mbit/s | Residual CPU % | CPU ms per 25 MiB | Adapter CPU ms | Independent work ms |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 3 / 6 | 41.88 / 59.30 | 24.26 / 33.93 | 1,215 / 1,200 | 312 / 301 | 2.61 / 2.96 |
| 2 | 12 / 9 | 41.72 / 60.08 | 18.08 / 43.23 | 909 / 1,509 | 211 / 431 | 1.90 / 2.90 |
| 3 | 15 / 18 | 42.20 / 67.52 | 19.64 / 39.10 | 976 / 1,214 | 242 / 443 | 3.60 / 5.52 |
| 4 | 24 / 21 | 42.36 / 60.56 | 23.72 / 29.93 | 1,175 / 1,037 | 301 / 273 | 3.61 / 2.76 |
| 5 | 27 / 30 | 41.62 / 58.48 | 17.36 / 23.89 | 875 / 857 | 204 / 198 | 1.93 / 2.19 |
| 6 | 36 / 33 | 41.92 / 59.37 | 18.52 / 24.23 | 926 / 856 | 223 / 205 | 2.08 / 2.17 |

The recovery percentage was higher in all six pairs. Four of six used less total CPU for the same volume. The median paired ratio of CPU time was 0.984. Summing the six comparisons gives 6.075 CPU seconds over 29.996 s steady (20.25%) and 6.673 over 20.714 s in recovery (32.21%). Total CPU time increased 9.8%, driven by pairs 2 and 3. The independent work in these two recovery intervals also cost about 53% more than in their matched steady intervals. At window 17 the sender missed a deadline by 511 ms, which helps explain the extra recovery in window 18. The late wake was recorded at block 6763, also the longest verification gap.

Window 9 had the peak of 43.23%. Its test adapter used 430.74 CPU ms over 3.490 s, or 12.34 percentage points. Across all 36 first-connection windows the adapter accounted for 25.71% of residual CPU time. These clocks measure the fixture's utun operations up to the read callback and through the write call, with batches attributed on completion. They cannot be used to subtract a constant from prior runs or to estimate CPU for an installed extension.

| Phase | Verified bytes | Mbit/s | Mean / peak CPU | Peak RSS MiB | Maximum verification gap ms | Windows ≥50% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 180 s, six pairs | 943,718,400 | 41.9392 | 22.70% / 43.23% | 26.39 | 691.46 | 0 / 36 |
| 10 s reconnect | 52,428,800 | 41.8636 | 16.87% / 17.42% | 26.67 | 107.15 | 0 / 2 |

All bytes matched, with zero reported client retransmitted bytes and zero send retries. This replay passed. The four historical failures remain. No isolated library defect was established to justify changing runtime code or starting a post-fix hour. The [reproduction instructions](../../tool/fixtures/intel_attribution/README.md#equal-volume-cpu-attribution) describe the Actions job and offline checks.
