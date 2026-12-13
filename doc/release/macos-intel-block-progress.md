# TCP stalls after the first byte on Intel macOS

**Outcome on 13 December 2026.** A 1,120.79 ms interior wait coincided with a 1,120.38 ms pause on a separate loopback TCP stream and a missed timer deadline covering the entire 935.95 ms wait after an ACK. This is strong evidence of a shared delay on the runner. The traces do not isolate a defect in the library. Production code is unchanged. All three hours delivered every byte at the target speed. Four of 2,160 CPU windows reached 50% or more and one hour also failed continuity. These are failed acceptance checks.

## What was measured

These are native, single-flow tests on disposable GitHub-hosted Intel Macs. They use the ordinary HEV path, the Swift packet bridge from consumer `f5ed9874`, Xray r2, a local Vision peer and a kernel utun. Only the temporary copies contain the instrumentation. The HEV TCP path is the r2 implementation. The fixture also includes the previous UDP changes. There is no signed Network Extension, internet speed test or change to VPN routing on a developer machine.

The client checks every byte and the sequence of 64 KiB blocks. An **interior wait** is the elapsed time of a successful receive after a positive read in the same block. Count each split block once using its longest interior wait. Keep its position in the stream, independent of any longer first read. The **verification gap** includes time waiting for the source, reads, processing and verification. A slow verification can have a very short interior wait.

The first release candidate checks remain in force. Each phase requires 5,242,880 bytes per scheduled second, a rate within 1% of 41.94304 Mbit/s and verification gaps below one second. For the CPU gate, every window must stay below 50% of one core after removing the synthetic origin and client threads. The measurement still includes the Swift utun adapter and instrumentation. Every 400 blocks a new window starts. During catch-up those nominal five-second windows can be shorter. The CSV retains their actual lengths.

The [phase table](evidence/intel-blocks-2026-12-13/phases.csv) includes the short checks, every first connection and reconnect, all failures with data, CPU, memory and retransmission counters. The [manifest](evidence/intel-blocks-2026-12-13/artifacts.json) identifies input revisions and verified archive digests. The [measurement protocol](../../tool/fixtures/intel_attribution/README.md) describes the clocks and offline replay.

## Repeating the old reconnect

In [trial 7 of the original series](https://github.com/XIIIFOX/flutter_vless/actions/runs/49004556741/attempts/3) the origin finished sending blocks 623 and 626 just 0.272 ms apart. The client stalled for 1,941 ms during verification of block 623, followed by 376 ms at block 626. utun resumed at offsets 40,852,664 and 41,057,168. These are 23,736 and 31,632 bytes into their blocks. The historical probe did not capture the exact receive call or first ACK that freed space. These times cannot be attributed retroactively.

* [The first 12 pairs](https://github.com/XIIIFOX/flutter_vless/actions/runs/49105405819) reproduced the send cluster with blocks 623–627 due at the original generation time of block 623 during reconnect. All twelve pairs passed. The send returns were 0.179–0.400 ms apart. The original byte markers often landed 24 bytes before a segment boundary.
* [The next 12 pairs](https://github.com/XIIIFOX/flutter_vless/actions/runs/49106362583) kept that cluster on first connection. On reconnect the group began at block 620. A saturated HEV ring carries 65,528 bytes, eight fewer than a test block. Three extra fills predicted a shift of 24 bytes. This aligned the first original utun boundary in ten reconnects and both in five (trials 5–9). In all five, the ring filled at both markers. The client received each target byte within 0.81 ms of the first read in the respective block. The experiment never forced a pause, capped a receive or held an ACK. These are exact segment boundaries. The OS may combine segments differently on each client read.

| Series and phase | Transfers | Mean Mbit/s | Mean / peak CPU | Peak RSS MiB | Max interior ms | Max verification ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Uniform](evidence/intel-blocks-2026-12-13/replay.csv), first | 12 | 41.901 | 16.27% / 19.64% | 25.48 | 20.97 | 110.80 |
| Cluster 623, reconnect | 12 | 41.857 | 16.53% / 29.94% | 26.92 | 76.20 | 205.45 |
| [Cluster 623](evidence/intel-blocks-2026-12-13/aligned.csv), first | 12 | 41.826 | 23.33% / 30.54% | 25.54 | 17.22 | 205.02 |
| Cluster 620, reconnect | 12 | 41.789 | 22.05% / 29.10% | 26.96 | 30.69 | 212.27 |

Each short transfer verified 52,428,800 bytes. The two series account for 48 transfers and zero client retransmitted bytes. The longest interior delay was at block 24 of reconnect 9 in the first series. The matching write to utun completed at +22.66 ms. The test client had 65,528 unread bytes beginning at exactly the requested offset at +61.42 ms and again at +76.06 ms. Its receive returned at +76.20 ms.

## Hourly measurements

The [steady run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49104560546/job/151050095556) offered one block every 12.5 ms. The [burst run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49105307121/job/151052458205) offered 16 blocks every 200 ms, with the first group at 100 ms. The [third run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49111369440/job/151071678750) repeated the steady schedule with additional wall and thread CPU clocks. Each guest ran a separate process with an ordinary TCP stream, timer and fixed CPU work. Each hour recorded 85 GC cycles and less than 0.015% of one core in GC.

| Mode | Mbit/s | Mean / peak CPU | Windows ≥50% | Peak RSS MiB | Split blocks | Interior ≥100 / ≥250 ms | Worst interior / verification ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Steady](evidence/intel-blocks-2026-12-13/steady.csv) | 41.9427 | 30.28% / 52.67% | 2/720 | 32.59 | 286,873 | 17 / 5 | 748.35 / 751.66 |
| [Burst](evidence/intel-blocks-2026-12-13/burst.csv) | 41.9423 | 18.28% / 52.33% | 1/720 | 32.74 | 287,247 | 1 / 0 | 177.64 / 417.34 |
| [Steady with thread clocks](evidence/intel-blocks-2026-12-13/workers.csv) | 41.9426 | 27.19% / 59.10% | 1/720 | 32.30 | 287,382 | 19 / 7 | 1,120.79 / 1,236.07 |

Each hour verified 18,874,368,000 bytes with zero retransmitted bytes reported on the client socket. There was a separate 10 s reconnect after each hour. All three reconnects passed. Their peak CPU was 38.46%, 17.71% and 25.30%, respectively. The two brief burst setup transfers on fresh connections each reported 37 retransmitted bytes. This did not recur in the hours.

### Block 221835 in the third hour

The [saved observation](../../tool/fixtures/intel_attribution/stall-221835.json) includes the receive, socket samples, matching HEV and utun records, and the overlapping events from the independent process. Run `python3 tool/fixtures/intel_attribution/test_block_report.py` to replay the join offline. The [full summary](evidence/intel-blocks-2026-12-13/workers-blocks.json) retains both the longest interior waits and the longest verification gaps.

The client had read 65,528 bytes of 65,536. The next requested byte was at offset 14,538,244,088. Time zero is the start of the receive for the remaining eight bytes. The interval between completed verifications was longer because it also included waiting for the first part of the block.

| Relative ms | Observation |
| ---: | --- |
| −21.401 | Origin send returned. This says when the origin handed off the block. |
| −0.757 | Last progress on the separate direct TCP stream. |
| +0.017 | The independent timer was due. It next woke at +948.021 ms. |
| +0.056 / +0.140 | The utun adapter observed the ACK and Swift began the bridge send. |
| +0.329 / +0.334 | HEV received the ACK. The callback released 7,920 bytes in the full ring. |
| +936.283 | Next successful HEV read began, 935.949 ms after the callback. |
| +945.944 / +945.979 | Read completed and the matching native segment was written. |
| +946.198 | The direct sender generated its next block, due at +0.295 ms. |
| +955.537 / +955.575 | The adapter took the output batch and finished writing to utun. |
| +958.810 | The client socket already held 15,840 unread bytes beginning at exactly the requested offset. |
| +1,119.619 | Direct TCP progress resumed. |
| +1,120.790 | Client receive returned. Its enclosing thread span used only 0.337 ms of CPU. |

The two TCP intervals overlap for 1,119.62 ms. Removing the control stream's expected 12.5 ms spacing leaves 1,107.88 ms of direct lateness. The first timer miss alone covers the entire callback-to-read wait. A second missed deadline overlaps the final wait at the client. Across both misses the union inside the receive is 1,110.77 ms. The separate process does not link Xray or HEV or use the packet bridge.

There is **no HEV queue sample** between release and read. The sampling thread missed its own deadline. We cannot partition that interval between scheduling and waiting for data. The successful HEV operation after the wait used 9.76 ms of CPU in 9.78 ms of elapsed time. Its CPU measurement starts on entry to the operation. Likewise, the 162 ms from confirmed availability to client return cannot be explained by missing bytes in the bridge. These observations support guest-wide timing interference without identifying a host service or proving that the entire VM stopped.

### All long waits in the third hour

This table uses the longest single overlapping late interval per control, as in the first hour's table. The CPU value covers the complete 400-block window. No window containing a long interior wait breached the CPU limit in this run.

| Block | Receive ms | Longest observed interval | Independent timer / TCP late ms | CPU window | Residual CPU |
| ---: | ---: | --- | ---: | ---: | ---: |
| 42808 | 344.56 | 342.28 ms from ring release until read | 103.45 / 89.53 | 108 | 34.90% |
| 42898 | 535.69 | 535.55 ms before the Swift output batch | 185.58 / 167.50 | 108 | 34.90% |
| 138980 | 312.83 | 311.36 ms from utun write attempt to client return | 256.31 / 290.41 | 348 | 34.26% |
| 139005 | 449.77 | 373.63 ms waiting for ring space, including 275.31 ms for ACK handoff | 89.40 / 95.37 | 348 | 34.26% |
| 221835 | 1,120.79 | 935.95 ms from ring release until read | 948.00 / 1,107.88 | 555 | 28.02% |
| 234950 | 330.53 | 325.78 ms from utun write attempt to client return | 93.23 / 98.88 | 588 | 25.03% |
| 235143 | 551.64 | 439.35 ms from utun write attempt to client return. 61,568 bytes already queued at +113.12 ms | 111.06 / 132.71 | 588 | 25.03% |

### Repetition across guests

All twelve interior waits of at least 250 ms across the three hours overlapped both a missed independent timer deadline and delayed direct TCP progress. They occurred at several different stages. In block 139005 the adapter's read batch took 275.34 ms of wall time and 1.00 ms of thread CPU. It overlapped the 275.31 ms between observing an ACK and trying the bridge send. In block 42898 the corresponding batch took 561.42 ms of wall time and 0.37 ms of CPU. At block 235143 most of the wait followed the utun write attempt. A timestamp gap attributed to a stage does not imply that stage consumed the same amount of CPU.

The first steady guest's four-second band at uptime 218–222 s modulo 1,200 s missed all seven long waits on the third guest. A second check was specified [before analyzing the third result](https://github.com/XIIIFOX/flutter_vless/commit/80ee0e597a9fa10e5484044771127cef893d5b06). Choose only the end of the longest independent timer interval in the first 20 minutes. Look within five seconds of that point and the next two predicted times. Here the timer and direct columns show full intervals, including their expected spacing.

| Third guest center, uptime s | Worst timer interval ms | Worst direct interval ms | Interior waits ≥250 ms by block |
| ---: | ---: | ---: | --- |
| 1,413.153 (reference) | 195.58 | 298.39 | 42808, 42898 |
| 2,613.153 | 273.79 | 307.94 | 138980, 139005 |
| 3,813.153 | 554.31 | 512.48 | 234950, 235143 |

Both predictions found a cluster. Block 221835 was outside all three bands. Periodicity alone misses the most severe incident. These bands are diagnostic only. All samples count toward acceptance.

### Where time elapsed in the five longest steady waits

The [byte-level events](evidence/intel-blocks-2026-12-13/steady-blocks.json) use uptime relative to the start of each individual receive. The first ACK that released a full ring is matched by flow, ordinal and sequence. A later ACK cannot substitute for it. HEV output time is sampled after the native socketpair write succeeds. It can postdate actual receipt if the writing thread is descheduled. The independent columns below are the longest single late interval clipped to the same receive. Overlapping times must not be added.

| Block | Bytes already read | Interior ms | Longest observed interval | Independent timer / TCP late ms |
| --- | ---: | ---: | --- | ---: |
| 242595 | 50,944 | 748.35 | 720.97 ms from observing ACK in the utun adapter to starting the bridge send | 518.38 / 597.61 |
| 146475 | 23,384 | 508.58 | 505.60 ms until the adapter observed the ACK. HEV already had over 1 MiB queued at +71.20 ms | 298.95 / 405.56 |
| 146487 | 58,552 | 407.44 | 407.06 ms from successful HEV output to entry into the Swift adapter's write batch | 149.47 / 156.13 |
| 50466 | 51,464 | 362.54 | 362.12 ms of the receive elapsed before the HEV output timestamp. Its socket read finished before the receive began | 162.43 / 152.48 |
| 146493 | 60,296 | 337.58 | 193.56 ms waiting for ring space, then 143.04 ms from the utun write attempt to client return | 75.00 / 134.26 |

At block 242595 the send to HEV began at +727.17 ms. The ACK reached native input at +738.71 ms. The callback freed 7,920 bytes 0.009 ms later. HEV read again within 0.071 ms, successfully wrote the matching segment at +738.88 ms and the receive ended at +748.35 ms. This identifies the delayed handoff. It does not show 721 ms of CPU spent encoding an ACK. In the [burst trace](evidence/intel-blocks-2026-12-13/burst-blocks.json), the longest interior wait included 168.80 ms from native output to the Swift write batch. The independent timer and direct stream were simultaneously late for 171.69 and 175.54 ms.

### CPU failures

The [equal-volume analysis and Intel replay](macos-intel-cpu-peaks.md) separate time per 25 MiB from changes in the delivery rate and independent thread costs.

| Job, window | Actual s | Mbit/s | Residual | Independent fixed work vs median | GC CPU in enclosing interval |
| --- | ---: | ---: | ---: | ---: | ---: |
| Steady 368 | 3.55 | 59.06 | 52.67% | 3.97 vs 3.47 ms | 8.42 ms |
| Steady 461 | 5.01 | 41.84 | 51.43% | 4.98 vs 3.47 ms | 10.29 ms |
| Burst 40 | 5.06 | 41.41 | 52.33% | 12.73 vs 2.09 ms | 4.91 ms |
| Steady with thread clocks 220 | 5.00 | 41.91 | 59.10% | 7.98 vs 3.42 ms | 29.61 ms |

The first spike followed a 6.10 s window at 34.39 Mbit/s. The sender then caught up on its original schedule. The second spike was at ordinary throughput. The third coincided with the most expensive independent work of its hour. In the fourth, the independent process spent 2.34 times its median CPU per fixed workload, the second highest of 720 windows. The full measured process used 71.45% in that window before deducting the client and origin threads.

The fourth CPU spike ended 1,100 s into the hour. The window containing block 221835 ended at 2,775 s and measured 28.02% residual CPU, 38.93% whole process CPU and 31.38 MiB RSS. The two events are distinct. The GC CPU envelope was 7.70 ms in the latter window. The observations do not establish GC as the cause of the pause or identify the cause of every CPU peak. Slower execution of unrelated work, instantaneous rate and instrumentation can all affect this metric. A signed extension requires separate measurement.

### Unsuccessful setup attempts

The [first short burst](https://github.com/XIIIFOX/flutter_vless/actions/runs/49104560546/job/151050095703) delivered all bytes at 41.4412 Mbit/s. The last group was due at 9.9875 s and the sender started preparing it 113.44 ms late. The rate missed the 1% threshold. The sender now centers each burst inside its interval. The [next setup](https://github.com/XIIIFOX/flutter_vless/actions/runs/49105040359) tried to apply the same diagnostic patch twice and failed before any traffic. Running the offline test on pristine source fixed the order. The original speed, gap, byte and CPU requirements were preserved.
