# HEV iOS 2.15.0-r1

This test branch pins the candidate built in Actions. Public distribution and a clean download using the release URL are pending.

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

The probe creates a temporary simulator, opens the HTTP origin on the host loopback interface, and removes both once it finishes. Run it with Xcode, the CocoaPods xcodeproj gem and an installed iOS Simulator runtime.

```sh
python3 tool/fixtures/ios-background-download/probe.py \
  --runtime com.apple.CoreSimulator.SimRuntime.iOS-26-5 \
  --output /tmp/ios-background-transfer-result.json
```
