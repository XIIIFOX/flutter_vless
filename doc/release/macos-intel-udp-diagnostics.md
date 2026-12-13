# Intel CPU and Darwin UDP return paths, 12–13 December 2026

[Five-second measurements](evidence/macos-intel-cpu-5s-2026-12-13.csv) cover 1,692 Intel intervals. [Evidence by run](evidence/macos-intel-udp-2026-12-13.json) includes artifact checksums, phase summaries, the UDP controls and minute measurements. The archive hashes refer to downloaded Actions artifacts. A diagnostic run may be red even when one of its component checks passed.

These are measurements on GitHub-hosted macOS, with consumer `f5ed9874` and Xray 26.11.9 r2. The Vision fixture owns a kernel utun and a loopback peer. The UDP fixture drives the Swift packet bridge directly. Neither run starts a signed Network Extension. No remote VPN, public destination or external throughput measurement is involved.

## Two ways a UDP reply can disappear

In the [cold r2 trace](https://github.com/XIIIFOX/flutter_vless/actions/runs/49020796721) Intel returned 2,048/2,048 and Apple Silicon 2,047/2,048 exact replies. In Apple Silicon exchange 1942 the origin received and sent 3,972 bytes. Xray's loopback outbound counted 3,972 bytes up and zero down, even after a 32-byte follow-up. Two process sockets shared the observed source port. The unmatched 64-byte packet was an ICMPv6 neighbour solicitation (type 135). It contained no application reply.

**Port selection in the local fixture.** With a wildcard outbound, an existing concrete loopback listener can receive the reply. The [controlled comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/49023123282) uses the published binaries. It checks exact payload bytes in the other socket, closes that socket and requires the same Xray flow to receive the next marker. Specifying the loopback source on only the test freedom outbound blocks the competing bind. This covers both address families, including FakeDNS A and AAAA. Setting this address on users' real outbounds would change their routing and is deliberately excluded.

The [concurrent allocator run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49022930800) held 160 sockets per process, all on system-assigned IPv4 loopback ports, before starting Xray. The old path lost 12/640 on Intel and 11/640 on Apple Silicon. In 9 and 3 cases respectively a listener in that same process received both the original body and the marker. The 3 and 8 remaining misses lack proof of the recipient. Those tests failed the attribution check. The address-specific path returned 640/640 on each architecture. The [serial run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49023349372) removes short-lived listeners from sibling processes. No test forces a particular port in these allocator runs.

| Serial allocator | Old IPv4 | Old FakeDNS A | Confirmed collisions | Fixed IPv4 | Fixed FakeDNS A |
| --- | ---: | ---: | ---: | ---: | ---: |
| Intel | 317/320 | 319/320 | 4 | 320/320 | 320/320 |
| Apple Silicon | 318/320 | 318/320 | 4 | 320/320 | 320/320 |

All eight missing bodies and all eight follow-up markers reached a different owned listener. In each case the wildcard Xray outbound recorded zero downlink bytes. This reproduces the observed signature without selecting a conflicting port or enabling address reuse. The original exchange 1942 did not capture the recipient directly.

**HEV control and data paths.** A different failure starts after Xray has counted the full downlink. On Darwin a single interrupted `recvmsg` can turn the HEV backward result negative. The splice loop waits for work while permanently skipping that direction. Interrupted `recv` on the SOCKS control connection instead sets the session timeout to zero and exits immediately. Fault injection checks each call independently and requires exactly one interruption, a retry on the same descriptor in the candidate and an exact application reply. Clean processes must pass with no injected faults.

The patches retry interrupted calls and preserve completed messages. A full bridge receives one delayed retry outside the lwIP lock. Persistent congestion can still discard a UDP datagram. The session remains usable for later packets. Permanent errors retire unusable associations. The mapdns fix sets the IPv4 family along with its value. This last fix targets HEV mapdns, distinct from Xray FakeDNS. The natural failure above has different counters from an interrupted HEV read. The older timeouts did not record enough evidence to identify their recipients.

The [first integration attempt](https://github.com/XIIIFOX/flutter_vless/actions/runs/49021522230) detected missing injection hooks. Darwin `ar csq` can append duplicate objects during an incremental rebuild. Both injected builds now use clean archives, and the soak binary is rebuilt with the wrapper removed. The [next run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49021898855) exposed premature control shutdown before origin delivery and a runner network failure on Intel. A [later comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/49022378908) flagged normal shutdown after a successful control retry. The regression now distinguishes retirement on the initial send from teardown after delivery.

The [final UDP run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49023123282) passed on each architecture. The negative native control failed 12 of 16 cases as expected. The patched library passed 16/16. The end-to-end bind and interruption comparisons passed 8/8 and 12/12 per machine, including the expected failures of the original code. The clean candidate then returned 512/512 in each of IPv4, IPv6, FakeDNS A and FakeDNS AAAA on each architecture, 4,096/4,096 total. One quarter of requests were short. All replies were full size. The first 256 processes per architecture were serial and the remaining 1,792 ran four at a time.

## CPU on Intel

The [follow-up on Intel timing](macos-intel-attribution.md) aligns the original peak with fixed control work, traces individual blocks through HEV and utun, and reports fresh independent and concurrent hours.

Each rate is calculated from verified bytes over elapsed time. The target is 41.94304 Mbit/s within 1% per phase. CPU is percent of one logical core. Residual CPU removes only the synthetic client and origin threads. It still includes the utun adapter, Swift diagnostics, the HEV worker and Xray. Whole process CPU also includes the synthetic threads. The peak gate checks every five-second residual window. The progress gate requires every verified block gap to be shorter than one second. A result must pass both.

### Xray without the packet bridge

An embedded Xray client connected to the same pinned Vision peer. The measured process excluded the generator, SOCKS application client, HEV and utun. Each phase lasted ten seconds. The first [core-only receipt](https://github.com/XIIIFOX/flutter_vless/actions/runs/49021421284) is valid, but the full comparison failed because the report was missing its runner information. Later comparisons collected that information before starting.

| Run | First rate / reconnect Mbit/s | First mean / peak CPU | Reconnect mean / peak CPU |
| --- | ---: | ---: | ---: |
| Initial | 41.970 / 41.878 | 4.46% / 4.87% | 3.66% / 3.71% |
| A | 41.950 / 41.866 | 3.32% / 3.48% | 2.94% / 3.01% |
| B | 41.959 / 41.737 | 3.60% / 3.92% | 7.05% / 10.16% |

These are separate measurements. Subtracting a core-only mean from a full-path peak would not isolate the bridge's cost.

### Small trials and three minutes at constant rate

The candidate groups up to eight already available TCP packets per internal datagram when lwIP emits them synchronously. It never waits to fill a group. Only a matching Swift decoder can enable the format on its socketpair. Existing UDP packets retain ordinary framing. Both arms use the same native code and the HEV UDP corrections. The control uses the ordinary Swift source.

[Run A](https://github.com/XIIIFOX/flutter_vless/actions/runs/49021961284) reduced 437,250 packets to 96,559 internal datagrams in the grouped portion. [Run B](https://github.com/XIIIFOX/flutter_vless/actions/runs/49023783602) reversed the order and retained the unsent suffix on buffer pressure, reducing 437,353 packets to 96,251 datagrams. Neither measurement encountered fallback or abort. The second build separately tests backpressure, concurrent sends, stop, reset and timeout with the HEV scheduler. Each short row covers six ten-second transfers. All rates passed, all bytes matched and every worker stopped. Client TCP retransmit bytes were zero.

| Run | Bridge | Phase | Mbit/s | CPU mean / peak | Peak whole | Peak RSS MiB | Max gap ms |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| A | batch | 10 s × 6 first | 41.894 | 23.08% / 27.94% | 35.15% | 23.79 | 123.2 |
| A | batch | 10 s × 6 reconnect | 41.841 | 20.69% / 23.60% | 28.46% | 24.75 | 114.4 |
| A | batch | 180 s first | 41.945 | 19.44% / 28.55% | 36.63% | 26.08 | 144.9 |
| A | batch | 180 s then 10 s reconnect | 41.847 | 16.98% / 17.83% | 21.60% | 26.39 | 108.1 |
| A | control | 10 s × 6 first | 41.854 | 23.82% / 43.13% | 60.90% | 23.82 | 662.5 |
| A | control | 10 s × 6 reconnect | 41.866 | 21.66% / 38.90% | 50.87% | 24.53 | 144.4 |
| A | control | 180 s first | 41.945 | 18.18% / 23.94% | 28.83% | 26.54 | 156.8 |
| A | control | 180 s then 10 s reconnect | 41.934 | 17.67% / 17.93% | 21.75% | 26.75 | 106.2 |
| B | batch | 10 s × 6 first | 41.808 | 30.24% / 45.89% | 59.18% | 23.73 | 152.4 |
| B | batch | 10 s × 6 reconnect | 41.849 | 28.88% / 41.20% | 51.64% | 24.44 | 172.1 |
| B | batch | 180 s first | 41.942 | 27.90% / 33.52% | 40.78% | 26.48 | 660.3 |
| B | batch | 180 s then 10 s reconnect | 41.979 | 28.43% / 31.16% | 41.58% | 26.70 | 162.4 |
| B | control | 10 s × 6 first | 41.937 | 29.24% / 34.69% | 43.00% | 23.76 | 139.8 |
| B | control | 10 s × 6 reconnect | 41.923 | 31.39% / 45.50% | 56.69% | 24.29 | 130.6 |
| B | control | 180 s first | 41.941 | 29.46% / 52.36% | 65.77% | 26.60 | 143.6 |
| B | control | 180 s then 10 s reconnect | 41.920 | 31.29% / 32.35% | 38.77% | 26.84 | 109.3 |

In B the final control window reached 52.36% at 180.01 s and failed the gate. The whole process used 65.77%, including 48.53% system time. The HEV thread used 12.82%. Thread CPU overlaps system time. The last minute added one Go GC cycle and 3.54 ms of total GC CPU. Across the same window, the median independent 256-datagram task took 6.336 ms of thread CPU, versus 1.683 ms for windows below the threshold. Inbound packets/s changed from a median 1,413 to 1,434. This is compatible with more expensive socket processing on that runner. It does not attribute all of the extra CPU to the host. Neither the number of packets nor GC alone explains the spike.

The sustained mean changed from 18.18% to 19.44% in A and from 29.46% to 27.90% in B. Reducing the internal datagram count did not produce a consistent reduction in CPU. The grouped bridge remains opt-in for research. The production consumer and existing archives are unchanged.

### Independent one-hour runs

Both hours delivered 18,874,368,000 exact bytes plus 52,428,800 after reconnect. The target rate held in all four phases. All 1,444 residual windows were below 50%. Both workflows failed the one-second continuous progress requirement. The CPU gate also requires a valid continuity result. Its failure in these two workflows reflects that prerequisite. No samples were removed.

| Bridge | Phase | Mbit/s | Residual mean / p95 / peak | Last minute | Whole mean / peak | Peak RSS MiB | Max gap ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Ordinary](https://github.com/XIIIFOX/flutter_vless/actions/runs/49022210364) | 60 min | 41.9422 | 18.78% / 22.99% / 33.28% | 22.18% | 22.73% / 46.27% | 29.81 | 1455.57 |
| Ordinary | 10 s reconnect | 41.9181 | 19.90% / 19.99% / 19.99% | — | 23.98% / 24.15% | 30.25 | 129.71 |
| [Grouped](https://github.com/XIIIFOX/flutter_vless/actions/runs/49025695315) | 60 min | 41.9426 | 17.45% / 21.72% / 44.72% | 20.61% | 21.30% / 62.40% | 29.96 | 1133.31 |
| Grouped | 10 s reconnect | 41.7454 | 20.70% / 21.03% / 21.03% | — | 25.07% / 25.42% | 30.47 | 200.79 |

| Bridge | Minutes 0–10 | 10–20 | 20–30 | 30–40 | 40–50 | 50–60 | GC cycles / GC CPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Ordinary | 16.18% | 20.96% | 20.41% | 17.46% | 18.85% | 18.84% | 84 / 0.0075% |
| Grouped | 20.00% | 16.90% | 17.06% | 15.80% | 17.08% | 17.86% | 84 / 0.0130% |

Each run used a different hosted Intel machine. The grouped worker turned 5,087,464 packets into 1,130,719 datagrams over the hour. Its counters showed zero fallbacks, cancellations and aborts. Four whole-process windows reached 50% on that runner. Neither bridge reported a backpressure wait and neither client reported retransmitted TCP bytes. The integrity check measures application delivery within this setup.

* At 05:19.61 in the ordinary run the client waited 1,455.57 ms for block 25,453. The origin generated the block 1,186.43 ms late. Of the client gap, 1,196.98 ms preceded generation and 258.42 ms followed the origin send. Residual CPU was 15.47% in that window.
* At 23:03.67 in the grouped run the gap for block 110,603 was 1,133.31 ms. The origin generated it 342.22 ms late. The send took 0.34 ms. Verification finished 787.65 ms after the send and 21.43 ms after the client's first read. Residual CPU was 18.77%.
* The [previous reconnect](https://github.com/XIIIFOX/flutter_vless/actions/runs/49004556741/attempts/3) stalled for 1,941.24 ms after the origin had already sent block 623. The client received the beginning almost immediately and then waited for the rest. This case remains distinct from late generation.

These time boundaries cannot assign all delay after the send to Xray, HEV or the operating system. Both hour-long runs recovered without reconnecting at the gap. Neither reproduces a lasting zero-traffic state or a late GC surge. Keep the release on hold while the timing failures and variability of Intel peaks remain open.

## Reproduction

From this test branch, build the candidate without test hooks on Darwin with the following command. Use a fresh output directory. The published r2 archives and default consumer remain unchanged.

```sh
bash tool/build_macos_hev_candidate.sh build/hev-udp-next third_party/hev-macos-candidate --r2-udp
```

In the branch's CI workflow, supply the full runtime consumer SHA `f5ed9874b5de238a6a839706690e39bb0b859696`. The following manual validations are restricted to GitHub-hosted runners.

| Validation | Measurements |
| --- | --- |
| `macos-udp-interrupt` | Eight concrete bind controls, twelve interrupted or clean flows, sixteen native cases, then 2,048 new uninstrumented processes per architecture |
| `macos-udp-allocator` | Ordinary system port selection with 160 prior listeners. The diagnostic expects at least one captured overlap in the wildcard control and all 640 exact replies in the fixed arm |
| `macos-intel-transfer-ab` | Embedded Xray alone, then six short first connections and reconnects and one 180 s transfer plus reconnect on each bridge |
| `macos-intel-udp-hour` | A 3,600 s transfer and 10 s reconnect using the ordinary Swift bridge and HEV UDP fixes, with no grouping or fault wrapper |
| `macos-intel-batch-hour` | Same hour and reconnect using the experimental paired HEV and Swift grouping changes, with activation and abort checks |

Run `python3 tool/report_macos_transfer.py DIR` on an extracted transfer artifact. The input must have full phase coverage, the verified route cleanup, Vision and worker receipts and exact payloads. The independent host observer runs outside the tunnel. Its cost is never subtracted from CPU.
