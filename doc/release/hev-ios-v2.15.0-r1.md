# HEV iOS 2.15.0-r1

This test branch pins the candidate built in Actions. Public distribution and a clean download using the release URL are pending.

On 10 December 2026, a clean Example checkout resolved its Dart packages locally.
The first iOS build with an empty SwiftPM cache received HTTP 404 from the
release URL. With the exact Actions archive placed in an isolated Xcode package
cache, the same Runner workspace and unmodified SwiftPM manifest resolved all
eight HEV files against the producer manifest. The unsigned arm64 Release
Example and embedded XrayTunnel both built as 1.1.8 (151). The extension
linked the session-buffer, startup, statistics and stop functions.

The iOS Packet Tunnel uses HEV to forward packets to the authenticated
loopback SOCKS listener. Revision r1 allocates the TCP ring and UDP batch
buffers once per session on the heap. SwiftPM selects an arm64 library for
iPhone and an arm64 or x86_64 library for the simulator. The provider checks
the session-buffer capability when starting the worker. HEV updates its
traffic counters atomically while the provider reads them.

The descriptor lookup and Swift wrapper come from Tun2SocksKit 5.15.0,
commit `6cd93d0583db031d576ff1796f832f65f3aee06a`. The plugin includes
their original MIT license. [Adapter sources](https://github.com/EbrahimTahernejad/Tun2SocksKit/tree/6cd93d0583db031d576ff1796f832f65f3aee06a/Sources)

The producer checks forwarding stack use, links the device library and exercises four concurrent statistics readers under ThreadSanitizer. The simulator verified two transfers of 8 MiB in each direction, IPv6 TCP and UDP, and 24 concurrent TCP sessions. Its test process measured a 13.22 MiB physical footprint before the concurrent sessions, 15.40 MiB with all sessions open, and 13.24 MiB after stopping. [Producer and packet checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/47563425491)

- Upstream HEV `2.15.0`, commit `00c7eb9ad7ca381b0f1fee880abc1077fe9b93be`
- Producer commit `b12b151febf4697d13bcda21f501a9ae9065a0ae`
- Candidate archive SHA-256 `84997ce226207980a0c36b736e7aaa9db02cf0dd3cb7bfdb46374f099501d822`
- Manifest SHA-256 `8b5ee057d446e96cd65c2c1de068f3997aa25df5ef463d9c7abd4b2f5a8318bb`

## Physical iPhone qualification, 10 December 2026

A signed build 152 ran the candidate with the public Xray iOS r2 on an iPhone 13 Pro Max. The first connection verified 50 MiB, including EOF. The 45-minute Vision/TLS attempt verified 10,363,665,784 of 14,155,776,000 bytes in 1,989.31 seconds. The receiver reported an aborted connection (Darwin POSIX 53) 12.90 seconds after the test app entered the background. Its error receipt contains NWPath.unsatisfiedReason = notAvailable. The fixture omitted NWPath.status, so this field cannot establish a path change. Both the traffic source and receiver ran inside that app. The trigger for the aborted connection remains open.

| Phase | First body | Duration | Verified bytes | Provider CPU mean / sampled peak | Peak physical footprint |
| --- | ---: | ---: | ---: | ---: | ---: |
| First connection | 358.58 ms | 12.03 s | 52,428,800 | 21.32 / 22.10% | 12.75 MiB |
| Interrupted Vision/TLS run | 329.83 ms | 33 min 09 s | 10,363,665,784 | 20.36 / 24.99% | 15.13 MiB |

The 397 provider intervals showed one PID and one HEV generation. One five-second interval showed zero received bytes immediately before the connection error. The highest provider CPU interval occurred before minute 15. The final sample recorded a 14.61 MiB physical footprint and a ready worker. The fixture stopped and disabled its own VPN profile, and the ordinary Example build 139 launched with its stored preferences. Minutes 42–45 were outside the observed interval. [Measurements](evidence/iphone-152-candidate-2026-12-10.json) and [per-window CPU, traffic and memory](evidence/iphone-152-candidate-2026-12-10.csv).

The provider recorded 26,748,208 download bytes in the sample ending 1.04 seconds before the background transition, 7,362,424 in the five seconds spanning the transition, and zero in the next five seconds. Both ready and HEV-running flags stayed set in that last window. The reported 30.15 ms maximum gap covers consecutive delivered chunks. The fixture did not record the last chunk timestamp before the error, so the terminal gap is unknown. This run provides no packet-loss count and cannot settle how the tunnel behaves with an independently running traffic source and receiver.

### Isolating the download from the test application

A separate simulator control exercised the receiver needed for a future phone test of background transfers. A loopback HTTP origin paused after the first 1 MiB. The simulated iPhone application moved to the background and the test stopped its process with SIGSTOP. Only then did the origin offer the remaining 31 MiB. The process remained stopped for 30.239 s through completion. On resume, the same process checked the entire 32 MiB file produced by the system background download. Sender and receiver returned SHA-256 `7d951710a44d93de3d2e8b257419ec349bc022d71f47c89f1841a60b58ab32db`. This control measures the download fixture on iOS 26.5 Simulator. A physical background VPN run still needs an origin independent of the phone's test application. [Control receipt](evidence/ios-background-transfer-control-2026-12-10.json) and [Apple background download lifecycle](https://developer.apple.com/documentation/foundation/downloading-files-in-the-background).

The simulator probe creates a temporary device, serves the file on the host loopback interface and removes both after the run. Run the following command from the fixture checkout with Xcode, the CocoaPods xcodeproj gem and an installed iOS Simulator runtime. [Probe source](https://github.com/XIIIFOX/flutter_vless/tree/f98734d514f59a619c2b7534f471b89456bb44da/tool/fixtures/ios-background-download)

```sh
python3 tool/fixtures/ios-background-download/probe.py \
  --runtime com.apple.CoreSimulator.SimRuntime.iOS-26-5 \
  --output /tmp/ios-background-transfer-result.json
```

## Second physical run on 10 December

The signed test host waited for the active foreground state and recorded lifecycle events with its idle timer disabled. The same packet-tunnel executable ran in both attempts. Its 35,658,496 bytes before the signature matched at SHA-256 `8148f532ae50604f7ea228373a4719825bd1c12eb1020b500f7c988ebe90ad6e`. The extension used the device library from the pinned HEV archive and public Xray r2. [Test fixture history](https://github.com/XIIIFOX/flutter_vless/tree/49f1cbec04ccc8f226e714177eacfdadbfd3b1f6/tool/fixtures) and [foreground instrumentation added for this run](https://github.com/XIIIFOX/flutter_vless/blob/f98734d514f59a619c2b7534f471b89456bb44da/tool/fixtures/ios-owned-profile-152-lifecycle-delta.patch).

| iPhone 13 Pro Max phase | OS connected (ms) | First body (ms) | Verified bytes | Receiver incl. EOF (Mbit/s) | Mean / sampled peak CPU | Peak footprint |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| First Vision/TLS connection | 306.9 | 390.8 | 52,428,800 | 34.733 | 16.11 / 20.04% | 12.60 MiB |
| Repeat Vision/TLS connection | 206.2 | 217.6 | 52,428,800 | 34.939 | 11.07 / 13.96% | 12.42 MiB |
| WebSocket/TLS | 208.1 | 219.2 | 52,428,800 | 38.111 | 18.67 / 23.33% | 12.85 MiB |
| XHTTP/h2/TLS | 208.2 | 227.9 | 52,428,800 | 34.921 | 9.30 / 10.23% | 13.49 MiB |
| Round robin, authenticated A and B | 213.0 | 12227.0 | 104,857,600 | 34.952 | 6.38 / 7.61% | 12.95 MiB |
| HEV replacement, before and after | 205.1 | 15704.9 | 104,857,600 | 34.908 | 11.69 / 21.67% | 12.88 MiB |
| Sustained Vision/TLS | 204.0 | 213.2 | 14,155,776,000 | 41.912 | 21.60 / 23.02% | 14.77 MiB |

In the two-stream cases, first body and receiver speed refer to the second stream. The total byte count includes both streams. The replacement reached ready in 3.476 s and delivered its first verified body in 3.498 s after the replacement request. Short runs used 50 MiB per stream over 10 seconds of pacing. Their receiver times include the final socket close. CPU is a percentage of one core measured within the extension. Most short cases contain two valid sampling intervals.

The sustained transfer delivered all 14,155,776,000 source bytes through EOF in 2702.00 s. The source produced 41.94319 Mbit/s at the 41.94304 Mbit/s target. The largest gap between delivered chunks was 47.90 ms. The test host recorded no background or lock event during the transfer.

The extension produced 540 valid CPU intervals covering 2700.48 s. The observations included 1 provider process and 1 HEV generation. There were 0 intervals without download bytes and 0 intervals above 50% of one core. Final physical footprint was 14.22 MiB. This sampler cannot measure subinterval peaks, Go GC allocation, TCP retransmissions, or traffic from an independent client suspended in the background.

| Sustained session window | Mean / sampled peak CPU | Peak footprint |
| --- | ---: | ---: |
| 0–15 min (890 s sampled) | 21.22 / 23.02% | 14.52 MiB |
| 15–30 min (895 s sampled) | 21.82 / 22.66% | 14.77 MiB |
| 30–45 min (895 s sampled) | 21.76 / 22.32% | 14.70 MiB |
| 42–44 min (115 s sampled) | 21.61 / 22.24% | 14.70 MiB |

The historical iPhone build 147 delivered the same 14,155,776,000 application bytes over 45 minutes at 41.912 Mbit/s, with provider CPU mean / sampled peak of 21.61 / 22.46% and peak footprint 14.88 MiB. It used the earlier Xray build and enabled a Go GC sampler. The two runs provide observed device comparisons across those configurations. [Build 147 measurements](https://github.com/XIIIFOX/flutter_vless/blob/49f1cbec04ccc8f226e714177eacfdadbfd3b1f6/doc/release/evidence/iphone-147-2026-12-05.json).

After the test, the original Example build 139 launched and its stored preferences were present. The test provider had exited. [Device receipts, per-phase totals and lifecycle](evidence/iphone-152-candidate-repeat-2026-12-10.json) and [five-second CPU, memory and traffic measurements](evidence/iphone-152-candidate-repeat-2026-12-10.csv).
