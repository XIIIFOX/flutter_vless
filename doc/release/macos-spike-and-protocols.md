# Cross-platform UDP, CPU and connection regressions, 15 December 2026

**Keep the current experiment on the test branch.** The spike exceeded the target in some full CPU windows. At other times CPU remained low while packets went missing or a single TCP stream stopped. Keep separate gates for CPU, speed, progress, memory and integrity. See the [earlier Intel spike](macos-concurrent-udp-and-tcp.md#the-late-spike-on-intel) and [run manifest](evidence/macos-spike-2026-12-15/manifest.json).

[Cross-platform UDP comparison](evidence/macos-spike-2026-12-15/udp-cross-platform.csv) contains 31 trials, including 12 with missing datagrams. The mix of targeted stress experiments cannot estimate a user-facing failure rate. The tables below distinguish repeated trials and the scope of each CPU measurement. [Proxy and balancer results](evidence/macos-spike-2026-12-15/proxy.csv) list all 24 desktop strategy runs.

For the physical iPhone results and subsequent Android and Windows comparisons, see [device CPU, loss and timing checks](device-udp-and-worker-comparison.md).

## Mac UDP spike

| Run | Case | Verified | Lost | Unsent | Mbit/s | Mean / raw peak CPU | Peak RSS MiB | Max gap ms | Pass |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| [Intel 2](evidence/macos-spike-2026-12-15/mac-repeat-x86_64-video.json) | ipv4-plain | 229,817 | 15,943 | 0 | 32.30 | 72.55 / 98.84% | 29.14 | 653.50 | No |
| [Intel 2](evidence/macos-spike-2026-12-15/mac-repeat-x86_64-video.json) | ipv4-drain | 245,660 | 100 | 0 | 35.22 | 43.16 / 85.75% | 32.82 | 202.15 | No |
| [Intel 2](evidence/macos-spike-2026-12-15/mac-repeat-x86_64-video.json) | ipv6-drain | 245,760 | 0 | 0 | 32.24 | 24.74 / 49.76% | 30.21 | 192.00 | No |
| [Intel 2](evidence/macos-spike-2026-12-15/mac-repeat-x86_64-video.json) | ipv6-plain | 229,056 | 16,704 | 0 | 37.80 | 101.80 / 154.80% | 27.02 | 105.64 | No |
| [M 1](evidence/macos-spike-2026-12-15/mac-arm64-video.json) | ipv4-plain | 245,756 | 4 | 0 | 32.48 | 18.41 / 23.18% | 37.28 | 184.32 | No |
| [M 1](evidence/macos-spike-2026-12-15/mac-arm64-video.json) | ipv4-drain | 245,436 | 324 | 0 | 27.60 | 11.88 / 20.82% | 37.17 | 419.09 | No |
| [M 1](evidence/macos-spike-2026-12-15/mac-arm64-video.json) | ipv6-drain | 245,760 | 0 | 0 | 41.94 | 25.46 / 31.71% | 37.77 | 52.61 | Yes |
| [M 1](evidence/macos-spike-2026-12-15/mac-arm64-video.json) | ipv6-plain | 245,760 | 0 | 0 | 41.94 | 46.00 / 50.65% | 37.59 | 41.96 | No |
| [M 2](evidence/macos-spike-2026-12-15/mac-repeat-arm64-video.json) | ipv4-plain | 245,711 | 49 | 0 | 35.13 | 19.46 / 28.80% | 37.62 | 176.78 | No |
| [M 2](evidence/macos-spike-2026-12-15/mac-repeat-arm64-video.json) | ipv4-drain | 245,760 | 0 | 0 | 39.43 | 14.35 / 18.54% | 37.22 | 191.29 | No |
| [M 2](evidence/macos-spike-2026-12-15/mac-repeat-arm64-video.json) | ipv6-drain | 245,760 | 0 | 0 | 41.94 | 28.28 / 36.26% | 37.48 | 65.33 | Yes |
| [M 2](evidence/macos-spike-2026-12-15/mac-repeat-arm64-video.json) | ipv6-plain | 245,760 | 0 | 0 | 41.94 | 36.18 / 139.58% | 37.94 | 43.87 | No |

[Mac rates and packet totals by case](evidence/macos-spike-2026-12-15/mac-udp.csv). The raw peak of 139.58% is a 3.13 ms fragment. See [the time-weighted check](#apple-silicon-repeat).

The first Intel job remained in the measurement step for over 45 minutes, past its configured 40-minute step timeout, with no uploaded Intel results. We requested cancellation of that outstanding job after obtaining all four Intel cases on a second runner. No Intel measurement is inferred from the missing artifact. The first Apple Silicon artifact was already archived and verified. GitHub accepted cancellation and force-cancellation requests for the redundant run. After the manifest snapshot, GitHub confirmed [cancellation](https://github.com/XIIIFOX/flutter_vless/actions/runs/49552489293) at 14:32:55 UTC.

### Methods and limitations

Both [initial run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49552489293) and [repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49556282389) use the same test branch, bridge from consumer `f5ed9874`, released Xray and rebuilt HEV. Each hosted Mac runs IPv4 single, IPv4 bounded, IPv6 bounded, then IPv6 single, each in a new process. No system VPN is installed by these tests. See [fixture commands](../../tool/fixtures/intel_attribution/README.md#udp-sessions-queues-and-one-way-delivery).

Each sender targets 4,096 × 1,280-byte datagrams per second for 60 seconds, or 41.94304 Mbit/s. A group contains eight datagrams. Recovery allows 32 groups per rolling 31.25 ms. Each trial plans 245,760 packets. A two-second drain for a missing ID is part of the measured elapsed time. Count a sender shortfall separately from missing packets after send. A passing transfer needs exact delivery, CPU under 50% in every original load window, less than one second between verified packets and both rates within 1% of target.

CPU is relative to one logical core. For Apple UDP it includes the test process less sender and verification threads. HEV worker CPU is a subset. The one-second observations include a final partial interval kept for byte and time reconciliation. For example, a 126.49% figure on Apple Silicon belongs to the last 5.6 ms, outside the set of full one-second samples. The original approximately five-second windows determine the verdict. The 1, 5 and 15 second samples after transfer measure cooldown, outside the gates.

A second process uses a timer and a fixed workload of 256 local datagram send/receive pairs plus SHA-256 over 512 KiB. Socket and digest times are thread CPU measured separately from the tunnel. A slowdown there is evidence of a shared influence. The timer thread can have different scheduling priority from the sender. Tick delays alone do not identify a VM freeze. GC CPU, live Go bytes at the previous collection, runtime memory, native allocations and process RSS have different definitions. Never add these memory counters or subtract Go GC CPU from process CPU. Final path balances use full-interval counters after drain because instant snapshots are asynchronous.

### Apple Silicon, first run

[Aligned windows](evidence/macos-spike-2026-12-15/mac-arm64-aligned.csv) · [One-second samples](evidence/macos-spike-2026-12-15/mac-arm64-spike.csv) · [Stage counts](evidence/macos-spike-2026-12-15/mac-arm64-path.json) · [Control](evidence/macos-spike-2026-12-15/mac-arm64-control.jsonl)

* IPv6 delivered all packets in both cases. With single reads the 20–25 second window reached 50.65% CPU. The mean was 46.00%. With bounded reads the mean was 25.46% and the peak was 31.71%. The runs were sequential and independent work also varied. The difference cannot all be attributed to the receive loop.
* IPv4 send time stretched to 75.40 and 88.98 seconds. Neither run achieved the requested rate. Both Xray byte counters represented all packets. Missing IDs matched system-wide full socket drops, 4 and 324 respectively. Every successfully emitted HEV data packet was verified.
* In the bounded run the sender completed no groups at 55.0–55.3 seconds. A separate timer was late from 54.991 to 55.379 seconds. The final missing ID, 171995, fell in the 55.4–55.5 second sender bin. Earlier missing IDs started at 116633 in the 30.3 second bin after another independent delay. System counters include other processes. This evidence points to pressure between Xray and HEV when scheduling is disrupted.

### Apple Silicon, repeat

[The repeated run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49556282389/job/152595032023) followed a runner-capacity cancellation before the initial ARM job began. The bounded IPv6 case passed again at 41.94 Mbit/s, 28.28% mean and 36.26% peak CPU. The bounded IPv4 case delivered all packets but reached only 39.43 Mbit/s. Its single-read control missed 49 packets. [Both Xray counters saw all 245,760 packets](evidence/macos-spike-2026-12-15/mac-repeat-arm64-path.json), while the full-socket drops increased by 49.

The single-read IPv6 case triggered a separate measurement problem. The [139.58% raw maximum](evidence/macos-spike-2026-12-15/mac-repeat-arm64-peak-context.json) covered 32 packets in just 3.13 ms, after twelve normal windows. Its [preceding window](evidence/macos-spike-2026-12-15/mac-repeat-arm64-aligned.csv) used 47.62%. With the final fragment included the weighted result is 47.68% over 5.003 s. The largest of the original twelve windows is 47.73%. Keep the original red verdict. The new offline summary reports the peak duration and both views, preventing a subsecond fragment from being described as a sustained CPU spike.

### Intel, independent repeat

[Five-second windows](evidence/macos-spike-2026-12-15/mac-repeat-x86_64-aligned.csv) · [One-second measurements](evidence/macos-spike-2026-12-15/mac-repeat-x86_64-spike.csv) · [Full packet balances](evidence/macos-spike-2026-12-15/mac-repeat-x86_64-path.json) · [Independent clocks](evidence/macos-spike-2026-12-15/mac-repeat-x86_64-control.jsonl)

The bounded IPv4 case reproduced the high CPU at 50–55 seconds seen in [the earlier run](macos-concurrent-udp-and-tcp.md#the-late-spike-on-intel). Neither the depth of the receiver queue nor the GC counters track the late jump. The CPU total is especially sensitive to the host. A simple increase in the amount of data delivered cannot explain the change in cost per packet.

| Interval (s) | Verified Mbit/s | CPU | HEV worker | CPU µs per verified packet | Fixed socket / hash µs | GC / assist CPU ms | Allocated bytes per verified packet |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0–20 | 41.92 | 51.37% | 10.35% | 125.48 | 731 / 1,730 | 125.15 / 9.82 | 801 |
| 30–35 | 31.61 | 69.64% | 13.41% | 225.57 | 1,179 / 2,900 | 273.25 / 15.02 | 880 |
| 45–50 | 33.58 | 27.73% | 5.99% | 84.56 | 1,080 / 2,499 | 18.81 / 0.79 | 784 |
| 50–53 | 46.42 | 117.52% | 23.65% | 259.22 | 1,040 / 2,677 | 28.07 / 1.12 | 767 |
| 50–55 | 41.19 | 85.75% | 17.93% | 213.17 | 1,040 / 2,640 | 36.21 / 1.48 | 798 |
| 55–60 | 33.71 | 42.85% | 9.37% | 130.19 | 1,282 / 2,676 | 52.87 / 2.10 | 774 |

The 50–53 s segment is nested inside the peak window. Medians use fixed-work operations that began and ended inside each listed interval. All intervals use actual measured elapsed time with rounded labels.

1. **A shared slowdown and a catch-up burst both occurred.** Against the first 20 s at a similar delivered rate, socket and hash work became 42% and 53% more expensive. The test origin and verifier also cost more per packet. However, compared with the immediately preceding five seconds, the independent socket cost fell slightly and digest cost rose only 6% while CPU per delivered packet rose 152%. The two fixed-work controls alone cannot explain this jump. At similar sub-target rates of 36.50 and 36.80 Mbit/s, seconds 48–49 and 51–52 used 31.20% and 112.25% CPU. Even the cost per verified packet went from 87.52 to 312.30 µs. Those selected samples illustrate the difference without changing the original five-second verdict.

   System CPU for the whole test process went from 88.85 µs per verified packet at 45–50 s to 217.35 µs at 50–55 s. Even assigning all sender and verifier CPU to system time leaves a lower estimate of 137.86 µs per packet at the peak. More time was charged in the kernel. A separate local socket pair and a digest do not reproduce the whole UDP path. VM scheduling and workload-dependent kernel costs both remain possible. These data cannot identify a library function responsible for the jump.
2. **GC contributed earlier.** At 30–35 s, Go reported 273 ms of GC CPU, concentrated near second 31. Go runtime memory peaked near 18.35 MiB, then fell to 14.35 MiB by 45 s. The receiver backlog peaked at 270 frames. At 50–55 s the GC counter advanced only 36 ms over six cycles, with 1.48 ms of assist. Last-GC live bytes fell from 3.43 to 3.14 MiB. The GC limiter stayed inactive. During the 125.63% one-second peak, GC CPU advanced 3.68 ms. These measurements do not support a GC spiral as the primary explanation for the late spike.
3. **Memory remained resident.** RSS went from 26.66 MiB at one second to 32.82 MiB at completion and 32.95 MiB after 15 seconds of idle. During the 50–55 s window RSS rose just 0.10 MiB. Native allocator live bytes stayed near 1 MiB and the measured goroutine count was 22 at both boundaries. This does not account for every resident page or demonstrate a leak.
4. **Loss occurred earlier than the largest CPU peak.** The 100 missing IDs lay in nine ranges, starting and ending in sender completion bins at 18.8 and 30.4 seconds. Both Xray byte counters covered all packets. The change in system-wide full socket drops was exactly 100. HEV recorded 245,660 payloads and one control frame, with zero measured bridge-pressure drops. The Swift verifier received every emitted data frame. This locates the deficit between the Xray relay counter and successful HEV delivery. Packet IDs locate the loss in sender time. The exact kernel drop time is unknown.

The other bounded case delivered every IPv6 packet under the CPU limit, but the sender took 78.05 s. The IPv4 sender took 69.35 s. A reduction in CPU over either full run cannot establish an improvement at constant speed.

## Other one-way UDP tests

All cases use the same payload size and planned packet rate. Windows and Android tests use an owned SOCKS peer with their real VPN interfaces on hosted machines. Each platform has different timers, processes, receiver code and memory accounting. The iOS simulator uses a synthetic fd. The Apple speed calculation includes the drain for missing packets. Windows uses the latest of 60 seconds, last send and last verified packet. Its additional wait to confirm gaps is outside the rate. The tests exercise an isolated UDP stream without a full video application.

| Platform | Verified / 245,760 | Missing | Mbit/s | Mean / peak CPU | Peak RSS MiB | Max verified gap ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Android IPv6](evidence/macos-spike-2026-12-15/android-udp-spike-report.json) | 245,760 | 0 | 41.94 | 13.48 / 14.69% | 177.63 | 14.71 |
| [Windows 2022 IPv4](evidence/macos-spike-2026-12-15/windows-wintun-udp-ipv4.json) | 245,527 | 233 | 41.90 | 25.06 / 30.94% | 69.70 | 187.22 |
| [Windows 2022 IPv6](evidence/macos-spike-2026-12-15/windows-wintun-udp-ipv6.json) | 245,668 | 92 | 41.93 | 3.69 / 7.81% | 68.85 | 108.12 |
| [iOS simulator IPv4](evidence/macos-spike-2026-12-15/ios-udp.json) | 230,663 | 15,097 | 38.09 | 15.87 / 18.04% | 126.94 | 342.54 |

[Android](https://github.com/XIIIFOX/flutter_vless/actions/runs/49553752316) verified all 300 MiB in 59.998 s. The CPU sample covers 52.09 seconds fully within the load. The three-process RSS sum rose from 176.42 to a peak of 177.63 and reached 176.02 MiB in the last fully sampled interval. This IPv6 case avoids the Wi-Fi alias. It does not cover IPv4 or multi-flow UDP.

The [first Windows run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49553136571) exercised IPv4 and IPv6 on separate hosts. Every planned datagram was sent. The verifier counted no corrupt, duplicate or reordered replies. The large difference between CPU measurements is not an isolated IP family effect. The original totals include unrelated control traffic, so a separate Xray counter is needed to locate the losses.

The [first iOS simulator job](https://github.com/XIIIFOX/flutter_vless/actions/runs/49554067367) sent its full load in 59.999 seconds. The verifier counted 94 missing ranges with a longest run of 1,078 IDs. The 2.004 second drain is included in measured speed. A single run using this source and a private fd cannot determine loss on a phone.

### Windows repeat with a dedicated counter

[Four independent Windows 2022 jobs](https://github.com/XIIIFOX/flutter_vless/actions/runs/49555400199) calibrated the `udp-origin` outbound byte counter using one packet. The units were 1,290 bytes for IPv4 and 1,302 bytes for IPv6. The original sender allows 32 groups per 31.25 ms after a delay. The limited variant permits four groups per 6.25 ms. Only test pacing changed. Neither mode changes a Wintun or Xray parameter.

| Case | Missing | Mbit/s | Mean / peak CPU | Peak RSS MiB | Max gap ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| [IPv4](evidence/macos-spike-2026-12-15/windows-wintun-udp-ipv4-pair.json) | 0 | 41.94 | 5.59 / 12.50% | 67.63 | 200.62 |
| [IPv4 limited](evidence/macos-spike-2026-12-15/windows-wintun-udp-ipv4-limited-pair.json) | 0 | 41.94 | 52.15 / 61.30% | 67.48 | 214.40 |
| [IPv6](evidence/macos-spike-2026-12-15/windows-wintun-udp-ipv6-pair.json) | 0 | 41.94 | 3.90 / 11.56% | 67.72 | 173.09 |
| [IPv6 limited](evidence/macos-spike-2026-12-15/windows-wintun-udp-ipv6-limited-pair.json) | 0 | 41.94 | 6.95 / 10.94% | 66.77 | 93.42 |

The counter and verifier each recorded 245,760 packets in all four cases. The limited IPv4 run breached the CPU gate in 7/12 windows. Xray averaged 39.10% and tun2socks 13.04%. All four jobs ran on different VMs so the effect of pacing is confounded with VM variability. The successful packet counts do not explain the earlier missing IDs.

[Independent Windows repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49558725791) with the same binaries and pacing choices:

| Case | Missing | Mbit/s | Mean / peak CPU | Peak RSS MiB | Max gap ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| [IPv4](evidence/macos-spike-2026-12-15/windows-wintun-udp-ipv4-pair-repeat.json) | 102 | 41.93 | 7.47 / 11.49% | 69.49 | 200.28 |
| [IPv4 limited](evidence/macos-spike-2026-12-15/windows-wintun-udp-ipv4-limited-pair-repeat.json) | 0 | 41.94 | unreliable | 68.40 | 199.83 |
| [IPv6](evidence/macos-spike-2026-12-15/windows-wintun-udp-ipv6-pair-repeat.json) | 0 | 41.94 | 13.89 / 17.90% | 70.18 | 125.26 |
| [IPv6 limited](evidence/macos-spike-2026-12-15/windows-wintun-udp-ipv6-limited-pair-repeat.json) | 0 | 41.94 | 6.40 / 16.25% | 68.11 | 174.11 |

All 102 missing IPv4 IDs fell within 100 ms of the sender resuming after a pause of at least 10 ms. Those periods contained 12,711 of 245,760 sends. The Xray counter saw all 245,760 datagrams. The remaining segment includes Xray forwarding, tun2socks, Wintun and the verifier socket. This run cannot distinguish them. Sender pacing is under fixture control only.

The limited IPv4 replay reported 2.73% mean and 8.15% peak. Both worker CPU counters were unchanged for the five-second windows ending at 15, 30 and 50 seconds despite 25 MiB crossing the tunnel in each. The new [coverage gate](../../tool/windows/runtime_udp_downlink.py) rejects such samples. An offline replay over all ten Windows UDP runs flagged just this result. The rapid variability makes these hosted CPU readings unsuitable for precise comparisons. Delivery and the CPU verdict are recorded independently.

### iOS Simulator with counters at both Xray boundaries

[Three launches in one simulator](https://github.com/XIIIFOX/flutter_vless/actions/runs/49556232498) used separate app processes on the same hosted Mac. The first launch ran the original HEV source. The next launches used diagnostic builds with a receive count and successful frame write counters read after worker termination.

| Launch | Missing | Mbit/s | Mean / peak CPU | Peak RSS MiB | Max gap ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Unmodified HEV](evidence/macos-spike-2026-12-15/ios-2-stock.json) | 13,838 | 38.30 | 15.45 / 17.84% | 126.78 | 505.30 |
| [Observed single](evidence/macos-spike-2026-12-15/ios-2-single.json) | 0 | 41.94 | 16.00 / 17.61% | 128.55 | 35.14 |
| [Observed bounded](evidence/macos-spike-2026-12-15/ios-2-drain.json) | 0 | 41.94 | 15.37 / 19.45% | 129.61 | 26.71 |

In the first launch, 245,760 datagrams left the sender. Both Xray counters and the verifier saw 231,922. The measured deficit preceded the first Xray counter. No additional net deficit was visible between the second Xray counter and the verifier. HEV read counts were unavailable on that launch. Changing how HEV reads the downstream socket cannot by itself recover those missing packets. The first run with 15,097 losses lacked stage counters. Both later launches reported one HEV session, 512 KiB receive capacity, ten configured slots and zero failed fd writes.

### First launch and replay in a second simulator

[The next comparison](https://github.com/XIIIFOX/flutter_vless/actions/runs/49558893753) reversed the launch order. The first and fourth installations used the identical signed binary, SHA-256 `b2c6dd172a89e10f6f6f60c76275e1751bd615b043c98b70af39dbbee63cba84`. Each install started a new process. No tunnel was carried across trials.

| Launch | Missing | Mbit/s | Mean / peak CPU | Peak RSS MiB | Max gap ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Observed single first](evidence/macos-spike-2026-12-15/ios-3-single.json) | 1,917 | 40.27 | 28.58 / 33.84% | 130.00 | 414.51 |
| [Bounded](evidence/macos-spike-2026-12-15/ios-3-drain.json) | 0 | 41.94 | 26.61 / 28.92% | 128.70 | 104.01 |
| [Unmodified HEV](evidence/macos-spike-2026-12-15/ios-3-stock.json) | 0 | 41.94 | 31.88 / 37.60% | 129.88 | 52.42 |
| [Observed single last](evidence/macos-spike-2026-12-15/ios-3-single-repeat.json) | 0 | 41.94 | 28.73 / 33.14% | 128.72 | 55.77 |

All 1,917 missing IDs were absent at the first Xray boundary. HEV read, fd write and final verifier counts agree. Across three disposable simulator sessions, losses occurred on the first launch each time. Every later launch delivered all packets, including unmodified HEV. A first-launch or scheduling effect is plausible. This comparison does not locate a failure in Xray code, prove an HEV fix or predict a physical iPhone's behaviour.

## Which findings carry across platforms?

| Platform | Data path in this test | What carries across |
| --- | --- | --- |
| macOS | Published Xray r2, diagnostic builds of HEV based on r2, Swift bridge and synthetic packet flow, MTU 4000 | A bounded receive loop can reduce the number of scheduler turns. Xray and HEV socket pressure are separate limits. |
| iOS Simulator | Published Xray r2, HEV 2.15.0 source and a private datagram fd, MTU 1500 | Darwin's single-read fallback is also present in iOS. The macOS Swift bridge is absent. The iOS upstream source also retains its original interrupted-read and backpressure behaviour. |
| Android API 35 x86_64 | VpnService, tun2socks and Xray 26.11.9-protect2 | The HEV change cannot affect this path. Check worker CPU and continued progress separately from the emulator's network. |
| Windows Server 2022 and 2025 | Wintun, tun2socks and Xray 26.11.9-r2 | The HEV change cannot affect this path. UDP still needs a separate delivery test. |

[Darwin target checks](evidence/macos-spike-2026-12-15/ios-darwin-result.json) and the [isolated session loop](evidence/macos-spike-2026-12-15/ios-darwin-splice.json) cover the fallback without a device. On a queue of 4,096 ready packets the bounded loop yielded 410 times instead of 4,096. The number of receive calls stayed essentially unchanged. This check makes no claim about network performance.

The iOS simulator slice in Tun2SocksKit 5.15.0 is a stub. The Actions job builds its HEV source revision `00c7eb9a` with pinned submodules. Simulator CPU and memory reflect the guest process on the hosted Mac. The installed iPhone and signed macOS Network Extension were outside this test. No production binary, device configuration or release pin changed.

## Protocol, routing and failover controls

The [CLI matrix](evidence/macos-spike-2026-12-15/cli-protocol-traffic.json) verified 36/36 HTTP exchanges over owned loopback paths. It covered VLESS raw TLS, REALITY Vision, WebSocket TLS, gRPC TLS, HTTPUpgrade TLS, XHTTP H2 and H3, VMess AEAD, Trojan, Shadowsocks AEAD and 2022, and Hysteria2. [Test scope](evidence/macos-spike-2026-12-15/cli-summary.json) includes the TLS rejection case, 137 Dart tests, 38 Example tests and six Core integration cases. Short CLI checks cannot establish sustained VPN throughput. WireGuard configuration coverage does not include an active WireGuard tunnel.

[Upstream CLI](https://github.com/XIIIFOX/flutter_vless/actions/runs/49551786079) and [released desktop binaries](https://github.com/XIIIFOX/flutter_vless/actions/runs/49552004829) passed four 60-second routing strategies per host. The released desktop pin was `b7ae98ff`. The [per-strategy table](evidence/macos-spike-2026-12-15/proxy.csv) includes process CPU, memory, stop, failover and recovery times. CPU uses the process counter in each roughly ten-second application window. These are rate-limited routing tests with verified responses, separate from the 41.94 Mbit/s load.

| Released desktop | random, roundRobin, leastPing, leastLoad | Total verified MiB | Max sampled CPU | Peak memory MiB | Slowest failover / recovery (s) |
| --- | --- | ---: | ---: | ---: | ---: |
| Mac Intel | 4/4 | 472 | 6.08% | 23.33 | 0.96 / 15.72 |
| Mac Apple Silicon | 4/4 | 494 | 1.58% | 32.81 | 9.52 / 7.21 |
| Windows 2022 | 4/4 | 512 | 2.92% | 25.50 | 1.62 / 13.35 |
| Windows 2025 | 4/4 | 512 | 2.25% | 26.79 | 5.70 / 3.47 |

Only leastPing and leastLoad exercise forced failover and recovery. The longest recoveries came from leastLoad. Success here allows seconds of delay before a previously unavailable route is used again.

## Sustained TCP and connection churn

[Windows 2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/49551793945) ran each transport for three minutes with 900 MiB verified per run. All 108 complete five-second intervals remained under 50%, with a minimum interval rate of 41.82 Mbit/s. [Per-window data](evidence/macos-spike-2026-12-15/wintun-tcp.csv) uses the combined CPU and simultaneous RSS of Xray and tun2socks. The Android totals below also include the service daemon. Summing RSS across processes can count shared pages multiple times.

| Test | Verified MiB | Mbit/s | Mean / peak CPU | Peak summed RSS MiB |
| --- | ---: | ---: | ---: | ---: |
| Windows Vision | 900 | 41.94 | 11.63 / 15.94% | 94.46 |
| Windows WebSocket TLS | 900 | 41.94 | 16.68 / 20.94% | 90.83 |
| Windows XHTTP H2 | 900 | 41.94 | 12.37 / 16.25% | 99.82 |
| [Android XHTTP H2](evidence/macos-spike-2026-12-15/android-vless-xhttp-h2-tls-first.csv) | 3,000 | 41.76 | 32.79 / 34.66% | 182.55 |
| [Android WebSocket, repeat](evidence/macos-spike-2026-12-15/android-vless-websocket-tls-repeat.csv) | 3,000 | 41.83 | 32.34 / 34.23% | 182.53 |
| [Android WebSocket, explicit route check](evidence/macos-spike-2026-12-15/android-vless-websocket-tls-ready.csv) | 3,000 | 41.83 | 46.12 / 49.35% | 183.82 |
| Android Vision, diagnostic Wi-Fi | 3,000 | 41.77 | 45.98 / 50.00% | 182.22 |
| Android Vision, diagnostic mobile | 3,000 | 41.80 | 10.42 / 12.98% | 181.89 |
| [Android Vision, timed out](evidence/macos-spike-2026-12-15/android-vless-raw-reality-vision-first.csv) | 2,437 of 3,000 | incomplete | 15.62 / 17.30% | 181.38 |

[Android initial run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49551801884) used the published worker binaries without the diagnostic overlay. The WebSocket job failed on the physical path to the host alias with ENETUNREACH before the VPN started. The fixture now checks for an active IPv4 route and exact control response. Only unreachable network or host errors can retry for up to 30 seconds before a measurement. It never reconnects or retries the measured stream.

The [first WebSocket repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49553758867) and [repeat with route check](https://github.com/XIIIFOX/flutter_vless/actions/runs/49554680456) used identical verified AARs on different VMs. The second needed one preflight probe taking 509 ms. The two jobs already differed in average CPU over the first third of the transfer, 32.08% and 45.17%. The last thirds were 32.52% and 46.85% respectively. The gap affected both Xray and tun2socks. The higher-CPU run has only 0.65 percentage point of margin on the peak. More trials are necessary to claim headroom under this load.

On Vision the client [timed out](evidence/macos-spike-2026-12-15/android-outage.json) 497.523 seconds into the transfer. The host had completed 2,455 MiB of writes. Bytes acknowledged by a local write can still be queued. The difference of 18 MiB is not a measured loss. The previous two complete TUN receive intervals fell from 25,140,184 to 12,030 bytes. CPU fell from 14.96% to 1.52%. The workers stayed alive. A fresh TLS stream verified its expected response and EOF 2.518 seconds after the timeout on the same connection generation.

The Wi-Fi scan completed 9.078 seconds before the read failure. In the [paired scan control](https://github.com/XIIIFOX/flutter_vless/actions/runs/49555167295) two scans were requested during each 300 MiB transfer. The [longest block at 203 MiB](evidence/macos-spike-2026-12-15/android-scan.json) took 5.540 seconds on direct TLS and 4.766 seconds on Vision. Both delivered all bytes. Direct TLS failed the five-second progress requirement. This reproduces a delay independently of the VPN. The longer interruption still needs its own evidence.

The [iOS short connection test](https://github.com/XIIIFOX/flutter_vless/actions/runs/49551998697) used diagnostic HEV session counters. [Three bursts](evidence/macos-spike-2026-12-15/ios-churn.csv) each started 200 connections over 20 s. All 600 completed. Live sessions and ring bytes reached zero after every burst. CPU over each burst from the first burst marker to immediate idle was 7.09%, 7.86% and 9.19%. Maximum five-second CPU was 10.94%. After the 60-second idle periods the physical footprint was 24.51, 24.79 and 25.13 MiB. RSS fell from 126.61 to 82.55 MiB. [Go samples](evidence/macos-spike-2026-12-15/ios-churn-go.csv) show 3 → 18 GC cycles and 9 → 9 goroutines. The two unavailable samples came after HEV stopped. This is a short test, insufficient to exclude a long-term leak.

The ten-minute Vision repeats used the Android diagnostic overlay. The [Wi-Fi replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/49554988388) and [cellular replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/49554996116) both delivered 3,000 MiB. The [Wi-Fi peak](evidence/macos-spike-2026-12-15/android-vless-raw-reality-vision-diagnostic.csv) was exactly 50.00% for 5.38 s ending at 306.876 s. The job passed its transfer checks, yet this falls outside a strict below-50% target. [Cellular](evidence/macos-spike-2026-12-15/android-vless-raw-reality-vision-mobile.csv) peaked at 12.98%. Different virtual machines and network paths prevent attributing the difference to either variable in isolation.

### Short connections on Windows and Android

Each VPN case opens ten new connections per second in three 20-second bursts, with cooldowns between bursts. The Android emulator separately checks 200 direct exchanges per case.

| Runner and transport | Verified per burst | Peak sampled CPU | Peak summed RSS MiB |
| --- | --- | ---: | ---: |
| [Windows 2022 Vision](evidence/macos-spike-2026-12-15/churn-49555400551.json) | 200 / 200 / 200 | 11.88% | 79.06 |
| Windows 2022 WebSocket | 200 / 200 / 200 | 18.01% | 76.53 |
| Windows 2022 XHTTP | 200 / 200 / 200 | 8.39% | 89.55 |
| [Android Vision](evidence/macos-spike-2026-12-15/churn-49553749314.json) | 200 / 197 / 200 | 13.72% | 170.30 |
| Android WebSocket | 200 / 200 / 197 | 14.12% | 170.91 |
| Android XHTTP | 200 / 200 / 200 | 11.30% | 171.25 |
| [Android repeat, Vision](evidence/macos-spike-2026-12-15/churn-49554678916.json) | 200 / 200 / 200 | 14.10% | 168.64 |
| Android repeat, WebSocket | No validated Wi-Fi before the test | — | — |
| Android repeat, XHTTP | 200 / 200 / 200 | 7.63% | 172.50 |

[Windows](https://github.com/XIIIFOX/flutter_vless/actions/runs/49555400551) passed 1,800/1,800 exchanges. XHTTP Go HeapAlloc fell from 17.72 to 12.23 and 4.17 MiB after two explicit diagnostic collections. The temporary HTTP/2 request body allocation disappeared from the second post-GC profile. These observations support reclaimable memory in this test. They do not justify adding forced collections in production.

[Android first](https://github.com/XIIIFOX/flutter_vless/actions/runs/49553749314) and [repeat](https://github.com/XIIIFOX/flutter_vless/actions/runs/49554678916) used `b7ae98ff` with diagnostics. The five measured cases verified 2,994 of 3,000 VPN exchanges and 1,000 of 1,000 direct exchanges. Six connect calls timed out at about eight seconds before TLS. The origin had no matching IDs. Neighbouring sockets completed connect in 0–2 ms. Counters showed a single tun0 generation, no observed TUN errors or drops and less than 2 ms of Xray GC pause in the surrounding intervals. The original cases lack a matching guest handshake trace. Successful repeats cannot locate the missing handshakes in these failures.

In the [targeted Android WebSocket timing run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49556795720) the [guest timing records](evidence/macos-spike-2026-12-15/android-ws-churn-timing.json) showed 200/200 handshakes per burst and zero observer drops. All 600 VPN exchanges and 200 direct exchanges completed. This confirms intermittent behaviour. It does not show that the six earlier timeouts were repaired.

## Release decision and remaining checks

* Keep the HEV change experimental. None of the observed Intel UDP variants in the independent replay passed all the gates. The same scheduler change cannot fix the earlier drop before the first Xray counter on iOS, nor a downstream problem in Windows tun2socks.
* Reproduce the same packet arrival trace with sender and socket queue measurements on a stable host. Check the kernel time and scheduling of the Xray worker, HEV and the bridge. Include a second low-rate association before considering the batching change. A successful short transfer at the target rate is a prerequisite for interpreting an hour-long comparison at that rate.
* Maintain different regression tests for Android connection startup, progress during Wi-Fi scans, and short-lived TCP connections. A passed retry leaves the original failure in the record.
* The [manifest](evidence/macos-spike-2026-12-15/manifest.json) lists the tested commits, workflow conclusions and retained artifact digests. Measurements and raw performance gates can be inspected independently of the workflow conclusion. Archive hashes cover the downloaded Actions artifacts. The selected CSV and JSON files here include offline derivations. No signed local VPN, physical phone, release tag or production dependency was changed.
