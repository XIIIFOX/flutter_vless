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
