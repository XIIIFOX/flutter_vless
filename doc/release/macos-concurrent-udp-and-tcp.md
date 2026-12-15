# Intel recovery and concurrent UDP measurements on 15 December 2026

**Release decision. Keep the candidate in the test branch.** Reading up to ten ready UDP datagrams per HEV scheduling turn reduced mean CPU from 94.59% to 37.33% over the first 45 s at the same IPv4 input rate on Intel. The next ten seconds averaged 81.90% CPU. Full-run packet losses, a worse IPv4 p99 latency and higher peak RSS prevent qualification. The [34 one-way measurements](evidence/macos-concurrent-2026-12-15/one-way.csv) include sender limits and failures. See the [Intel spike](#the-late-spike-on-intel) and [Apple Silicon results](#apple-silicon-burst-recovery).

This follows the [MTU study](macos-intel-mtu-study.md). All timed network tests used GitHub-hosted Macs, the exact consumer revision `f5ed9874`, owned local endpoints and a synthetic packet flow. The TCP experiment includes a kernel utun and Vision. The UDP tests exercise the real HEV and Xray SOCKS relay with a loopback origin. They do not measure a signed Network Extension, an external network, QUIC or an actual video player. The [manifest](evidence/macos-concurrent-2026-12-15/manifest.json) records runner versions, artifact digests and binary hashes. The [fixture guide](../../tool/fixtures/intel_attribution/README.md#udp-sessions-queues-and-one-way-delivery) describes dispatch and replay.

CPU is a percentage of one logical core. It excludes the synthetic client and origin threads, includes bridge callbacks and counts both processes when Xray runs separately. A value above 100% is possible. Each transfer must match the requested bytes, keep CPU below 50% in every window, maintain the requested rate within 1% and avoid gaps of at least one second. Table means are weighted by elapsed time. RSS covers the whole measured process and is sampled. A failed gate does not erase the other measurements.

## TCP recovery on Intel

[Actions 49533303096](https://github.com/XIIIFOX/flutter_vless/actions/runs/49533303096/job/152503001576) used the same experimental HEV archive, MTU 8000, MSS 7960 and five UDP receive buffers for all four legs. Only the matching experimental Swift bridge enabled grouping of up to four ready packets per internal datagram. The group never waits for more packets. Each leg ran for 180 s with six recoveries and a separate 10 s reconnect in plain / grouped / grouped / plain order.

| Transfer | Mbit/s | Mean CPU | Peak CPU | Peak RSS MiB | Largest gap ms | Windows ≥50% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Individual frames | 41.93 | 17.67% | 56.37% | 26.09 | 237 | 1 / 72 |
| Grouped | 41.94 | 16.55% | 53.72% | 26.44 | 2,532 | 1 / 72 |
| Individual, reconnect | 41.91 | 16.14% | 16.61% | 26.36 | 106 | 0 / 4 |
| Grouped, reconnect | 41.96 | 14.53% | 14.79% | 26.64 | 107 | 0 / 4 |

All 3,984,588,800 bytes matched. Kernel client retransmitted and out-of-order bytes were zero. Grouping eliminated 190,520 internal datagrams including reconnects. In 22 of 72 equal-position pairs with both independent control costs matched within a factor of 1.10 and rates within 1.05, CPU time fell just 0.68% from 789 to 783 ms per 25 MiB. The result included 14 pairs with lower CPU. Measured HEV cost fell 2.54%, while the adapter cost grew 1.49%. This selection is descriptive. All [152 windows](evidence/macos-concurrent-2026-12-15/batch-x86_64.csv) remain in the [full evaluation](evidence/macos-concurrent-2026-12-15/batch-x86_64.json). [UDP boundary and burst tests](evidence/macos-concurrent-2026-12-15/batch-x86_64-udp.json) passed with the grouped decoder.

### Two CPU failures and a separate stall

| Leg and window | Mbit/s | CPU | CPU ms per 25 MiB | Independent fixed work, ms vs leg median | CPU ms over limit | GC ms in enclosing interval |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Plain 1, window 20 | 59.96 | 56.37% | 1,972 | 7.124 / 3.110 | 222.90 | 74.54 |
| Grouped 2, window 6 | 86.58 | 53.72% | 1,301 | 3.454 / 2.584 | 90.05 | 5.21 |

The independent process times a fixed number of local datagram operations and a 512 KiB hash. CPU cost also rose in the sender and client. In the next grouped leg, the same window reached 86.72 Mbit/s at 35.98% CPU. Higher delivery rate and changing guest costs both matter. The enclosing GC totals cannot account for either excess.

The [incident timeline](evidence/macos-concurrent-2026-12-15/batch-incident.json) places a separate 2,531.64 ms progress gap in grouped leg 2, window 27 at 22.67% CPU. The client had 65,512 of the block's 65,536 bytes. The utun had accepted 63,656 bytes beyond that block by 3.17 ms into the gap. A separate TCP stream was late for 2,512.23 ms and an independent timer for 2,528.74 ms within the same interval. These intervals overlap and cannot be summed. The evidence strongly favors a shared runner delay. No group fallback, cancellation or backpressure wait occurred during that leg.

### A different hazard under forced buffer pressure

An [offline replay](evidence/macos-concurrent-2026-12-15/same-pcb.json) forces `ENOBUFS` after two individual sends in the grouped fallback. A same-connection ACK or window update can then send segment 5 ahead of the pending suffix, giving 1, 2, 5, 3, 4. A timeout can repeat segment 3. A temporary guard for this one connection restored order in both ACK cases and prevented premature retransmission. An unacknowledged segment could still be retransmitted after draining. The test uses real lwIP ACK and timer handling with in-memory capture. It demonstrates a risk in the experimental grouping code. It does not show that the timed pause or any released runtime suffers this race. Keep grouping disabled.

## Published UDP libraries and the effect of session count

[Apple Silicon](https://github.com/XIIIFOX/flutter_vless/actions/runs/49534801069/job/152508214289) and [Intel](https://github.com/XIIIFOX/flutter_vless/actions/runs/49534801069/job/152513919232) linked both published r2 archives at MTU 4000 with no queue instrumentation. An earlier Intel download failed before starting the probe and was retried. Each round sent 16 numbered requests and checked all 16 replies before starting the next. The number of active port pairs varied while the number and size of packets per round stayed fixed. Payloads were 1,280 bytes. A target of 41.94 Mbit/s **each way** represents 83.89 Mbit/s aggregate. Measured rates include the round-trip barrier.

| Embedded Xray | Sessions | Target each way | Actual each way | Mean CPU | Peak CPU | CPU µs per delivered datagram |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | 1 | 41.94 | 41.85 | 41.81% | 47.88% | 51.1 |
| Apple Silicon | 16 | 41.94 | 41.88 | 75.30% | 81.30% | 92.1 |
| Apple Silicon | 16 | 20.97 | 20.96 | 32.77% | 33.77% | 80.0 |
| Intel | 1 | 41.94 | 38.43 | 115.36% | 120.56% | 153.7 |
| Intel | 16 | 41.94 | 17.09 | 117.13% | 127.11% | 351.0 |
| Intel | 16 | 20.97 | 16.38 | 124.81% | 129.74% | 390.2 |

The high-rate rows combine two transfers each. At half rate there was one transfer per mode. Every packet matched in all 20 trials. Intel took longer to deliver the requested volume. CPU per datagram includes both requests and replies in the divisor. This is a closed-loop measurement and cannot predict loss under an independent sender.

At 16 sessions, the embedded probe delivered 81,920 replies in 74,026 Swift flow writes on Intel and 71,857 writes on Apple Silicon. On both architectures it registered 5,120 input callbacks. The reverse path often handed off individual packets even when the requests arrived together. Session count changed the CPU spent inside HEV and Xray. The time in the test flow methods accounts for only a small portion of the total.

The separate-process trials used the same Xray library and configuration. At the high 16-session target, the components were as follows.

| Runner | Actual Mbit/s each way | Xray process | HEV thread | Test flow methods | Remaining work | Total CPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | 41.94 | 42.31% | 24.10% | 2.42% | 7.95% | 76.78% |
| Intel | 17.68 | 64.63% | 41.02% | 2.36% | 10.97% | 118.98% |

Splitting introduces another runtime. The totals are close to embedded runs at 16 sessions. At one session, Intel throughput in split mode was 32.04 Mbit/s versus 38.43 embedded. Treat the component measurements as diagnostic estimates. Xray and HEV both contribute substantial CPU. The remainder includes Swift bridge work, system calls, scheduling and measurement overhead. See [Intel data](evidence/macos-concurrent-2026-12-15/cost-x86_64.json) and [Apple Silicon data](evidence/macos-concurrent-2026-12-15/cost-arm64.json).

## Concurrent UDP and memory under pressure

The [calibration](https://github.com/XIIIFOX/flutter_vless/actions/runs/49532839177) exercised four cases for 15 s of target volume per host. All 61,440 replies in each leg matched. Measured rates were 40.99–41.95 Mbit/s each way on Apple Silicon and 16.99–21.11 on Intel. The highest queue depth per session was one. These transfers could not test copying under pressure.

The [longer experiment](https://github.com/XIIIFOX/flutter_vless/actions/runs/49534245795) used a fresh process for each of four cases per host. HEV was rebuilt with queue counters. The MTU 8000 build also used five receive buffers and the experimental short-packet copy. The MTU 4000 build used ten. Each case planned 1,228,800 packets per direction. The test stops at a complete window of 20,480 requests after 300 s if the offered rate falls behind. Thus Intel windows span more than five seconds. See [Intel windows](evidence/macos-concurrent-2026-12-15/long-x86_64.csv) and [Apple Silicon windows](evidence/macos-concurrent-2026-12-15/long-arm64.csv).

| Host | MTU / IP | Matched each way | Mbit/s each way | CPU mean / peak | ≥50% | Peak RSS MiB | Max gap ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Apple Silicon | 4000 / v4 | 1,228,800 | 41.94 | 47.22 / 58.95% | 12 / 60 | 38.81 | 322.72 |
| Apple Silicon | 8000 / v4 | 1,228,800 | 41.94 | 46.94 / 52.48% | 1 / 60 | 39.73 | 75.32 |
| Apple Silicon | 8000 / v6 | 1,228,800 | 41.94 | 47.77 / 50.33% | 1 / 60 | 39.75 | 38.75 |
| Apple Silicon | 4000 / v6 | 1,228,800 | 41.94 | 47.01 / 49.25% | 0 / 60 | 39.61 | 176.13 |
| Intel | 4000 / v4 | 573,440 | 19.55 | 126.10 / 137.04% | 28 / 28 | 28.54 | 321.14 |
| Intel | 8000 / v4 | 573,440 | 19.14 | 124.39 / 132.84% | 28 / 28 | 28.48 | 1,012.78 |
| Intel | 8000 / v6 | 552,960 | 18.82 | 126.82 / 137.62% | 27 / 27 | 28.76 | 359.13 |
| Intel | 4000 / v6 | 471,040 | 15.95 | 125.06 / 137.82% | 23 / 23 | 28.39 | 324.14 |

All 4,915,200 requests on Apple Silicon and 2,170,880 on Intel were answered and verified. The barrier prevented Intel from even issuing the remaining 2,744,320 requests. The Intel gap has no independent control clock in this workload and its cause is unknown. All 16 sessions closed in every case. The steady queue depth still peaked at one, so the copy path never ran. A different breakdown of CPU outliers on Apple Silicon cannot establish a benefit from this change.

### Testing the allocation change separately

The offline experiment queues 513 payloads in each of 16 sessions at MTU 8000. With at least five packets waiting, the experimental HEV build copies a payload of at most 4,000 bytes into smaller storage when possible. The original packet survives any allocation or copy failure. All 8,208 payloads were verified in each full comparison. Peak bytes count allocations retained by queued packets using `malloc_size`. They exclude the rest of the process and transient space for a copy.

| Host | Payload bytes | Original MiB | Candidate MiB | Reduction |
| --- | ---: | ---: | ---: | ---: |
| [Apple Silicon](evidence/macos-concurrent-2026-12-15/long-arm64-queue.json) | 1,280 | 67.13 | 15.54 | 76.9% |
| Apple Silicon | mixed | 67.13 | 39.34 | 41.4% |
| [Intel](evidence/macos-concurrent-2026-12-15/long-x86_64-queue.json) | 1,280 | 66.76 | 15.16 | 77.3% |
| Intel | mixed | 66.76 | 38.96 | 41.6% |

A separate test sent 32 bursts of 12 packets per session to 16 sessions, four ports at a time. All eight cases verified 6,144 replies with no reorder or loss. The maximum queue depth reached 12 per session. The candidate performed 3,579 successful copies for [Intel IPv4](evidence/macos-concurrent-2026-12-15/long-x86_64-pressure.json) and 3,584 for Intel IPv6 and [both Apple Silicon cases](evidence/macos-concurrent-2026-12-15/long-arm64-pressure.json). Compared with MTU 4000, peak queued storage was still 10 KiB higher in all cases. These short bursts confirm the path executes. They do not measure sustained deep queues or establish a reduction in extension RSS.

## Go scheduling at fixed volume

[Actions 49537706608](https://github.com/XIIIFOX/flutter_vless/actions/runs/49537706608) ran 12 trials per host on both released archives. Six settings ran in forward and reverse order. Each trial verified 40,960 packets per direction. The table combines the two trials per setting. The runtime confirmed the actual parallelism. One logical core at 100% is the reference even when Go can use several.

| Host | Sessions | GOMAXPROCS | Mbit/s each way | CPU mean / peak | CPU µs/datagram | Peak RSS MiB | GC cycles |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Apple Silicon](evidence/macos-concurrent-2026-12-15/procs-arm64.json) | 1 | 3 default | 41.94 | 43.71 / 52.63% | 53.35 | 37.58 | 88 |
| Apple Silicon | 1 | 2 | 41.93 | 34.29 / 39.81% | 41.87 | 36.36 | 84 |
| Apple Silicon | 1 | 1 | 41.94 | 43.48 / 48.93% | 53.08 | 35.58 | 80 |
| Apple Silicon | 16 | 3 default | 41.95 | 65.26 / 87.22% | 79.64 | 39.17 | 72 |
| Apple Silicon | 16 | 2 | 41.94 | 68.66 / 86.08% | 83.82 | 38.38 | 72 |
| Apple Silicon | 16 | 1 | 41.95 | 57.47 / 64.11% | 70.15 | 37.38 | 73 |
| [Intel](evidence/macos-concurrent-2026-12-15/procs-x86_64.json) | 1 | 4 default | 38.50 | 112.26 / 115.33% | 149.30 | 26.13 | 94 |
| Intel | 1 | 2 | 37.74 | 110.46 / 117.57% | 149.87 | 25.25 | 88 |
| Intel | 1 | 1 | 39.31 | 108.47 / 113.75% | 141.26 | 24.94 | 84 |
| Intel | 16 | 4 default | 18.47 | 116.72 / 132.27% | 323.55 | 28.04 | 72 |
| Intel | 16 | 2 | 21.19 | 126.35 / 133.01% | 305.24 | 27.02 | 72 |
| Intel | 16 | 1 | 22.52 | 117.79 / 120.14% | 267.84 | 26.46 | 72 |

At 16 sessions Intel used 17.2% less CPU time per delivered datagram with parallelism one. Both repeats favored that setting. Completing the same volume sooner kept the average load above 116%. The GC cycle count was unchanged. Go's internal CPU classes have a different reference clock from process CPU. On Apple Silicon the per-datagram change was +9.9% in one repeat and −25.2% in the other. The default 16-session runs on this guest themselves differed from 49.46% to 81.05% mean CPU. A global scheduler change would also affect unrelated streams and encryption. These results do not support shipping it.

## One-way UDP at 41.94 Mbit/s

An independent origin sends 245,760 sequential datagrams over one relay. The receiver verifies the full payload, IP and UDP headers, reverse tuple, checksums and unique IDs. The upload is limited to the setup exchange. A missing datagram is never replaced. Each IP family starts in a fresh process. End-to-end rates include the wait for missing replies. Sender rates use the sender's active interval.

### Initial sender limitation

The initial sender waited at least 1.465 ms after each group of eight even when already late. In the [Apple Silicon run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49536596819/job/152514432434) and [Intel retry](https://github.com/XIIIFOX/flutter_vless/actions/runs/49537262936/job/152516753108) the effective interval per group exceeded the scheduled 1.953 ms. The slower pace invalidates qualification at the target. An earlier Intel download failed before starting. The original reports folded the entire overrun into the last window. These old peaks have different averaging intervals.

| Host | IP | Sent | Received | Sender Mbit/s | Received Mbit/s | CPU mean / peak | Peak RSS MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Apple Silicon](evidence/macos-concurrent-2026-12-15/video-arm64.json) | v4 | 126,432 | 126,417 | 12.95 | 12.94 | 11.82 / 13.65% | 36.58 |
| Apple Silicon | v6 | 115,384 | 115,368 | 11.81 | 11.81 | 11.95 / 16.56% | 36.03 |
| [Intel](evidence/macos-concurrent-2026-12-15/video-retry-x86_64.json) | v4 | 245,760 | 245,760 | 32.29 | 32.29 | 87.90 / 95.93% | 25.52 |
| Intel | v6 | 245,760 | 241,505 | 33.43 | 32.00 | 107.56 / 122.56% | 25.77 |

Apple Silicon hit the sender guard at 100 s. The 119,328 and 130,376 unsent packets were never in flight. The original test cancelled without waiting for the last deliveries, so 15 and 16 outstanding packets remain unclassified. Intel finished sending. After two seconds of waiting IPv6 was still missing 4,255 IDs (1.73%). An additional rejected packet in each Intel case matched the header of an ICMPv6 neighbour solicitation. The older Apple Silicon logs lack this classification.

### Corrected pacing

[Actions 49539174701](https://github.com/XIIIFOX/flutter_vless/actions/runs/49539174701) kept the same published libraries and payloads. The clock uses absolute deadlines. Up to four groups of eight may start in 3.906 ms when behind. Cancellation allows the same two seconds to collect missing IDs. The receiver counts a neighbour solicitation separately only after checking header fields, option lengths and the ICMPv6 checksum. A rejected UDP packet still fails the test.

| Intel | Sent Mbit/s | Received Mbit/s | CPU mean / peak | Peak RSS MiB | Missing IDs | Full socket drops | Longest missing run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| IPv4 | 39.18 | 36.09 | 79.36 / 95.19% | 26.01 | 12,297 | 12,297 | 668 |
| IPv6 | 40.64 | 38.43 | 80.10 / 104.26% | 29.28 | 5,759 | 5,759 | 133 |

Both transfers issued the entire volume. The largest gaps **while verifying packets** were 494 and 344 ms. A sub-second gap therefore does not rule out significant UDP loss. The difference in the guest UDP counter for full sockets exactly matched the deficit in each family. These guest counters alone cannot identify the socket. GitHub cancelled the Apple Silicon job before assigning a machine. The [Intel windows](evidence/macos-concurrent-2026-12-15/video-paced-x86_64.csv) and [loss ranges](evidence/macos-concurrent-2026-12-15/video-paced-x86_64.json) remain separate from the later capacity tests.

### Locating the loss

[Actions 49540320206](https://github.com/XIIIFOX/flutter_vless/actions/runs/49540320206/job/152527527331) enabled the built-in Xray traffic counters before opening the same relay. A fresh process captured counters after the setup reply and again after data collection. The HEV socket capacity lookup returned −1 in every case. The middle two cases requested 2 MiB. The comparison below keeps this run for **path accounting only**. See the [reconstructed counter deltas](evidence/macos-concurrent-2026-12-15/video-buffer-x86_64-path.json) and [original failures](evidence/macos-concurrent-2026-12-15/video-buffer-x86_64.json).

| Intel | Xray payload packets | Xray SOCKS packets | HEV data frames | Verified | Missing | Full socket drops | Mean CPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| IPv4 default | 245,760 | 245,760 | 239,307 | 239,307 | 6,453 | 6,453 | 84.00% |
| IPv4 requested 2 MiB | 245,760 | 245,760 | 234,642 | 234,642 | 11,118 | 11,118 | 84.55% |
| IPv6 requested 2 MiB | 245,760 | 245,760 | 245,760 | 245,760 | 0 | 0 | 82.32% |
| IPv6 default | 245,760 | 245,760 | 242,035 | 242,035 | 3,725 | 3,725 | 79.47% |

For each case, the Xray outbound counter grew by 314,572,800 payload bytes. Xray inbound downlink grew by 1,290 bytes per IPv4 datagram or 1,302 per IPv6 datagram including the SOCKS header. These are counts inferred from fixed lengths. HEV recorded 1,312 or 1,332 bytes per delivered datagram, including the utun address family. One additional 68-byte neighbour solicitation per process reconciled both the packet and byte totals. No data IDs were duplicated, corrupt or reordered.

The 21,296 missing packets localize the problem between the Xray SOCKS counter and successful HEV output. The Swift bridge accounted for every frame HEV wrote. Each missing count matched the change in Darwin's full-socket drops, including the zero-loss control. The system-wide counter includes other processes. The Xray counter measures bytes, without a per-packet kernel receipt. This is strong evidence for UDP receive pressure on this path. It does not show a crash or prove that the earlier TCP pauses have the same cause.

### Explicit receive capacity

[Actions 49541913962](https://github.com/XIIIFOX/flutter_vless/actions/runs/49541913962/job/152533081151) sampled the one connected, dual-stack HEV socket with an IPv4-mapped loopback address. Its receive capacity read back as 524,288 or 2,097,152 bytes. Xray's outbound socket reported 786,896 bytes throughout. The original validator also required the UDP listener to use the reserved TCP port. It rejected the role check in every case. The [stage records](evidence/macos-concurrent-2026-12-15/video-recheck-x86_64-path.json) preserve the independent capacity and byte checks. The [original report](evidence/macos-concurrent-2026-12-15/video-recheck-x86_64.json) retains the failures. The follow-up compares the connected peer with the actual UDP listener.

| Intel | HEV capacity | Sender Mbit/s | Received Mbit/s | CPU mean / peak | Peak RSS MiB | Missing IDs | Full socket drops |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| IPv4 | 512 KiB | 41.88 | 38.54 | 97.83 / 121.54% | 27.80 | 12,071 | 12,071 |
| IPv4 | 2 MiB | 40.96 | 38.01 | 95.17 / 109.30% | 29.23 | 10,296 | 10,296 |
| IPv6 | 2 MiB | 41.90 | 39.81 | 97.56 / 110.08% | 27.68 | 4,385 | 4,385 |
| IPv6 | 512 KiB | 41.94 | 38.72 | 94.93 / 110.64% | 27.43 | 11,150 | 11,150 |

All four transfers showed complete Xray byte totals, exact HEV to client delivery and missing IDs matching the full-socket counters. Increasing capacity left thousands of packets missing even at a lower offered rate. It also raises the potential queue per association. Kernel socket capacity is separate from application RSS. Keep the existing capacity.

### Scheduling one HEV receive turn

On Darwin, the pinned HEV task library falls back to one `recvmsg` when `MSG_WAITFORONE` is absent. Its usual UDP receive path returns after that first datagram even though the session has ten slots. In the control the worker then yields. The [experimental patch](../../tool/fixtures/intel_attribution/udp_drain.py) lets an established association read and forward up to ten ready datagrams before yielding. Every read is nonblocking. Each datagram is decoded and forwarded before reading another. The loop ends on an empty socket, shutdown, an error, a full bridge or the configured batch limit. An isolated packet can cost an extra check for an empty socket. This needs a separate fairness and low-rate evaluation before adoption.

The [offline regression tests](../../tool/fixtures/intel_attribution/test_udp_drain.c) cover 14 cases including the 1, 5 and 10 limits, interrupted reads, truncation, initial association, bridge pressure, hard errors and shutdown. The 16 earlier HEV cases also passed. All changes to HEV are applied only in disposable builds.

[Actions 49541207889](https://github.com/XIIIFOX/flutter_vless/actions/runs/49541207889/job/152530600641) used the same rebuilt r2 HEV with the existing interruption and address patches on both sides, the same published Xray, the same default HEV capacity setting, MTU 4000, eight sender groups per recovery interval and the same instrumentation. Only the receive loop varied. The default capacity could not be read back in this first run. Its [full results](evidence/macos-concurrent-2026-12-15/video-drain-x86_64.json) preserve that failure. Delays below are from each group start to verification of the first ID in that group if delivered. Latency percentiles exclude losses. The mean turn size counts turns with at least one successful read.

| Intel | Loop | Sender / received Mbit/s | Mean / peak CPU | HEV CPU | CPU µs per delivery | Peak RSS MiB | Missing | Packets/turn | p95 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| IPv4 | Single | 41.29 / 30.26 | 111.21 / 134.46% | 28.75% | 376.31 | 29.36 | 59,634 | 1.00 | 218.41 |
| IPv4 | Up to 10 | 35.79 / 35.79 | 52.71 / 94.04% | 11.13% | 150.80 | 31.70 | 0 | 6.15 | 7.55 |
| IPv6 | Up to 10 | 40.18 / 40.18 | 49.54 / 87.35% | 10.93% | 126.27 | 31.23 | 0 | 6.68 | 3.20 |
| IPv6 | Single | 41.67 / 33.32 | 106.52 / 130.79% | 38.70% | 327.39 | 27.39 | 42,644 | 1.00 | 182.33 |

The [worker counters](evidence/macos-concurrent-2026-12-15/video-drain-x86_64-path.json) recorded exactly one initial reply plus the verified datagrams. No bridge retry or exhausted retry occurred. Even in the slow controls the difference emerged before HEV obtained the data from its socket. The two candidate transfers verified 491,520 replies and had zero full-socket drops. Both ran below the required sender rate. One IPv4 verification gap reached 2,270.57 ms. The longest interval between sender groups was 2,211.21 ms, almost all inside the measured send group. The maxima alone cannot locate a system stall. CPU reached at least 50% in 8 of 15 IPv4 windows and 6 of 13 IPv6 windows. The apparent CPU gains include host variation, differing arrival rates and the cost of lost packets. No threshold was relaxed.

### Repeating the measurement

[Actions 49543442652](https://github.com/XIIIFOX/flutter_vless/actions/runs/49543442652/job/152538409128) checked the connected HEV socket against its actual UDP peer. All four HEV sockets had 524,288 bytes of receive capacity. Xray used 786,896 bytes. The [stage counters](evidence/macos-concurrent-2026-12-15/video-replay-x86_64-path.json) matched the full volume sent to Xray and the HEV frame counts again. Every missing packet in the single-read controls matched the guest full-buffer delta. No bridge retry occurred. The candidate consumed 7.52 and 7.37 datagrams per nonempty turn. Its sender hit the 100 s limit before issuing the planned volume. The lower CPU in this run does not qualify performance at the required rate.

| Intel | Loop | Sent | Missing | Unsent | Received Mbit/s | CPU mean / peak | Peak RSS MiB | p95 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| IPv4 | Single | 245,760 | 7,039 | 0 | 33.26 | 65.75 / 87.05% | 27.61 | 70.91 |
| IPv4 | Up to 10 | 209,576 | 0 | 36,184 | 21.44 | 15.29 / 27.28% | 27.44 | 2.34 |
| IPv6 | Up to 10 | 213,448 | 0 | 32,312 | 21.85 | 16.18 / 33.64% | 27.55 | 2.91 |
| IPv6 | Single | 245,760 | 1,179 | 0 | 30.04 | 53.30 / 72.12% | 28.16 | 30.01 |

[Apple Silicon 49542002550](https://github.com/XIIIFOX/flutter_vless/actions/runs/49542002550/job/152533394665) repeated the earlier **buffer** test on the published libraries. It verified all 692,440 sent IDs. The other 290,600 were never issued. Every case stopped at the sender guard. All had zero UDP full-socket drops, complete Xray byte totals and matching HEV output. The same check against the reserved TCP port failed. See the [capacity readings](evidence/macos-concurrent-2026-12-15/video-m-arm64-path.json) and [time series](evidence/macos-concurrent-2026-12-15/video-m-arm64.csv).

| Apple Silicon | HEV capacity | Verified | Unsent | Received Mbit/s | CPU mean / peak | Peak RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| IPv4 | 512 KiB | 218,848 | 26,912 | 22.40 | 16.20 / 23.01% | 36.25 |
| IPv4 | 2 MiB | 192,224 | 53,536 | 19.66 | 14.98 / 20.29% | 36.28 |
| IPv6 | 2 MiB | 140,416 | 105,344 | 14.37 | 14.79 / 17.75% | 36.58 |
| IPv6 | 512 KiB | 140,952 | 104,808 | 14.43 | 13.59 / 16.05% | 36.84 |

### Burst recovery on the same offered schedule

[Actions 49545883957](https://github.com/XIIIFOX/flutter_vless/actions/runs/49545883957) used the same two HEV builds per architecture, with one difference to the sender in both trials. The rolling limit expanded from 8 groups in 7.8125 ms to 32 groups in 31.25 ms. Both limits correspond to twice the target rate during recovery. The latter tolerates longer timer coalescing while permitting sharper short bursts. No ID is released ahead of its absolute deadline. An offline test simulates an 18 ms delay on every timer wakeup over a full 60 s schedule. CPU, volume, delay and loss gates remain unchanged.

[Intel job 152546943489](https://github.com/XIIIFOX/flutter_vless/actions/runs/49545883957/job/152546943489) used the same 512 KiB HEV and 786,896-byte Xray receive capacities in all four cases. The owned UDP listener matched HEV's actual peer. All four cases reached the maximum 32 group starts in a sliding 10 ms interval. Consult the [all-run CSV](evidence/macos-concurrent-2026-12-15/one-way.csv) for actual sender rates, peak widths, missing IDs, CPU, RSS and failed checks. All 245,760 packets were sent per case. No duplicate or corrupt UDP packet passed the receiver.

| Intel | Loop | Sender / received Mbit/s | Mean / peak CPU | Peak RSS MiB | Missing | CPU µs per delivery | p95 / p99 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| IPv4 | Single | 39.17 / 36.53 | 83.89 / 143.80% | 30.50 | 9,281 | 235.17 | 81.49 / 185.19 |
| IPv4 | Up to 10 | 39.28 / 37.60 | 40.00 / 85.78% | 38.95 | 3,147 | 108.93 | 6.95 / 372.90 |
| IPv6 | Up to 10 | 39.03 / 37.83 | 35.15 / 51.38% | 30.78 | 77 | 95.13 | 5.17 / 16.15 |
| IPv6 | Single | 34.43 / 33.34 | 60.24 / 89.85% | 29.86 | 1,141 | 185.01 | 41.69 / 74.23 |

The closest whole-run comparison is IPv4. Sender rates differed by 0.3%. CPU time per verified delivery decreased 53.7%. The IPv4 p99 delay and measured peak RSS both worsened. Reducing the number of scheduling turns did not prevent losses.

The [reconciled counters](evidence/macos-concurrent-2026-12-15/video-recovery-x86_64-path.json) show an additional point of loss in the IPv4 candidate. The origin sent 245,760 datagrams. Both Xray byte totals correspond to 243,179, a deficit of 2,581 before Xray's first measured downlink counter. HEV read 242,613 data packets plus the initial reply, a further 566 missing. It wrote all 242,613 data packets to the bridge. All reached the client. Darwin's full-socket drops increased by 3,147. Across the other three trials Xray accounted for the full sent payload, while HEV reads accounted for exactly the delivered data. HEV recorded zero blocked bridge writes. A larger HEV queue alone cannot address a deficit before the Xray counter.

#### The late spike on Intel

The [timeline](evidence/macos-concurrent-2026-12-15/video-recovery-x86_64-timeline.csv) groups consecutive measurement windows by the 50% limit. These are parts of a single run. Their rates and CPU cannot be used as full-run results.

The [first nine IPv4 windows](evidence/macos-concurrent-2026-12-15/video-recovery-x86_64.csv) also allow a comparison at the same sender rate. The origin offered 41.941 Mbit/s for single reads and 41.943 for the candidate. The single-read loop delivered 40.94 Mbit/s at 94.59% average CPU, with 29.83% in HEV. The candidate delivered 41.93 Mbit/s at 37.33%, with 7.93% in HEV. This is a 60.5% reduction over the selected 45 seconds. The IPv6 control received a different load and does not support the same comparison.

| IP | Window numbers | Duration s | Received Mbit/s | CPU mean / peak | RSS at end MiB | Client µs / verified | Sender µs / sent | HEV µs / verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| IPv4 | 1–9 | 45.01 | 41.93 | 37.33 / 48.03% | 28.17 | 13.81 | 22.25 | 19.35 |
| IPv4 | 10–11 | 10.03 | 33.91 | 81.90 / 85.78% | 38.57 | 31.50 | 52.63 | 47.36 |
| IPv4 | 12–13 | 11.03 | 23.30 | 12.77 / 15.62% | 38.95 | 12.02 | 16.22 | 12.57 |
| IPv6 | 1–9 | 45.01 | 41.93 | 37.21 / 47.60% | 27.72 | 14.23 | 21.28 | 19.33 |
| IPv6 | 10 | 5.00 | 30.29 | 51.38 / 51.38% | 28.91 | 23.14 | 41.65 | 34.85 |
| IPv6 | 11–13 | 16.50 | 28.93 | 24.59 / 48.15% | 30.78 | 14.97 | 23.13 | 18.83 |

The [raw sender and ID reports](evidence/macos-concurrent-2026-12-15/video-recovery-x86_64.json) place the first and last missing IPv4 IDs in 100 ms sender completion bins beginning at 49.0 and 52.2 s. The two missing IPv6 ranges fall in the bin starting at 47.8 s. The deficits appeared while the offered rate was falling. All four counters for sender, client, HEV and remaining process work became more expensive per packet. The sender and client execute outside the tunnel CPU budget, but share the same process and guest. Their simultaneous slowdown supports a shared component. It does not isolate a host scheduling delay from contention inside the process. This experiment has no independent external control and no per-window Go heap trace. It cannot attribute the spike to GC or classify the 10.78 MiB increase in whole-process RSS as a leak.

#### Apple Silicon burst recovery

[Apple Silicon job 152546942988](https://github.com/XIIIFOX/flutter_vless/actions/runs/49545883957/job/152546942988) used the same protocol and timing rules. The [path counters](evidence/macos-concurrent-2026-12-15/video-recovery-arm64-path.json) reconciled every sent packet. There were no full-buffer drops or bridge retries. Only the single-read IPv4 trial met every gate. The IPv4 candidate hit the sender guard with 1,248 packets unsent. Both IPv6 trials finished the planned volume late. Lower CPU at a lower offered load cannot establish an improvement on this host. See the [raw windows](evidence/macos-concurrent-2026-12-15/video-recovery-arm64.csv) and [candidate timeline](evidence/macos-concurrent-2026-12-15/video-recovery-arm64-timeline.csv).

| Apple Silicon | Loop | Sent and verified | Received Mbit/s | Mean / peak CPU | Peak RSS MiB | p95 / p99 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| IPv4 | Single | 245,760 | 41.94 | 23.20 / 33.95% | 36.41 | 2.70 / 8.98 |
| IPv4 | Up to 10 | 244,512 | 25.01 | 8.28 / 16.78% | 36.95 | 7.53 / 11.23 |
| IPv6 | Up to 10 | 245,760 | 34.19 | 20.38 / 31.03% | 37.61 | 5.76 / 8.63 |
| IPv6 | Single | 245,760 | 31.57 | 26.39 / 44.75% | 37.78 | 13.02 / 16.70 |

## What remains open

The [next investigation](macos-spike-and-protocols.md) aligns independent clocks with the measured CPU windows and examines which symptoms also occur on iOS, Android and Windows.

Keep the published defaults. The separate TCP control signals point to a shared runner delay during the observed stall. The UDP tests found an independently reproducible scheduling cost in the Darwin HEV path. Under severe bursts packet loss can also precede the first measured Xray counter. Neither result identifies the cause of the earlier hour-scale incident in an installed extension.

A useful follow-up would pair the 45–55 s interval with a separate fixed-work process, per-window Go heap and GC counters, and direct measurement of socket occupancy. Apply the same arrival trace to both variants, include a low-rate second flow and check tail latency, shutdown and memory after draining. The candidate has yet to clear the short throughput, integrity and CPU checks required for an hour-long comparison. These measurements do not certify another operating system.
