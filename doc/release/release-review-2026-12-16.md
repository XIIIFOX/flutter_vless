# Flutter Vless 1.1.8+2 release review · 16 December 2026

**Hold the combined release.** The Windows peak replay passed. There is
still a reproducible Android TCP timeout and no single build combines
the runtime updates and the new Apple UDP recovery code.

The [17 December Android follow-up](android-release-tcp-reuse.md) verified
the TCP fix in the source checkout. Public distribution is pending.

## Which build was checked

| Component | Test branch at `678d3ddd` | [PR #32 at f5ed9874](https://github.com/XIIIFOX/flutter_vless/pull/32) |
| --- | --- | --- |
| Root, platform interface | 1.1.8+2, 1.1.8 | 1.1.8+2, 1.1.8 |
| Android, macOS, Windows packages | 1.1.8 | 1.1.8+1, minimums raised in the root |
| Android Xray | 26.11.9-protect1 | 26.11.9-protect2 |
| Apple and Windows Xray | 26.11.9-r1 | 26.11.9-r2 |
| iOS HEV | Local UDP recovery archive | Tun2SocksKit 5.15.0 |
| macOS HEV and MTU | Local UDP recovery archive, 1500 | HEV 2.15.0-r2, 4000 |

The test harness and reporting commits do not change app defaults.
The [Apple correction](apple-ordinary-udp.md) is in `c4f8103f` and
`b1555d85`. The two branches share some older fixes. A successful
test on one does not prove that the other has the same binary,
configuration or capability. Use a focused integration on the release
candidate and keep its SwiftPM exports and Xray ABI checks. Preserve
the recovery capability and verify the actual linked archives, MTU
and extension build number before comparing performance.

## Platform decisions

| Platform | Verified evidence | Release work |
| --- | --- | --- |
| Android | [Reused TCP ports with Xray](udp-attribution-and-xray.md#android-with-the-xray-client) on API 35 arm64 gave 0/140 successes with the published worker, 0/360 with an unpatched rebuild and 360/360 with the patch. [Vision and XHTTP](https://github.com/XIIIFOX/flutter_vless/actions/runs/49616696144) also had incomplete short exchanges. | Integrate the [eligible TCP tuple reuse fix](../../third_party/tun2socks-native/android/gvisor-forwarder-timewait.patch) into a versioned Android runtime for all supported ABIs. The four tun2socks libraries are identical between protect1 and protect2. Recheck Vision, WebSocket and XHTTP, including port reuse, long transfers, UDP and the delivered Example. |
| iOS | [Ordinary recovery tests](apple-ordinary-udp.md) passed for brief pressure on the simulator. The [iPhone 13 Pro Max diagnostic hour](udp-transfer-and-close.md#physical-iphone-13-pro-max) delivered 14,745,600/14,745,600 datagrams. CPU mean 43.75%, p99 47.69%, maximum 52.03% over 719 measured windows. Four successive high windows lasted about 20 s. | Review that sustained increase. Repeat on the real device with the final provider. Diagnostic build 161 used different HEV and Xray. Confirm signed-extension startup, forwarding and recovery with the packaged code. |
| macOS Intel and Apple Silicon | [Both architectures and the simulator](https://github.com/XIIIFOX/flutter_vless/actions/runs/49835202562) recovered the original UDP association with the new default HEV. At 100 ms all replies arrived. At 350 ms the held datagrams could drop, then all subsequent replies arrived. | Rerun the combined candidate with the intended MTU on both architectures. Earlier [diagnostic reserve hours](udp-queue-recovery.md) delivered every datagram but had timing failures. Intel had 55.13% p99 at one second and a 2.09 s delivery gap during a sender stall. Apple Silicon had incomplete one-second timing and 1.56 s maximum group latency. A live signed VPN hour with the new HEV is still unverified. |
| Windows x64 | [Wintun and SOCKS5 hours](windows-cpu-peaks.md) at 41.93 Mbit/s delivered all TCP bodies on Server 2022 and 2025. No loaded one-second CPU sample reached 50%. The isolated idle peak is recorded separately. | Recheck the r2 consumer and the [IPv6 UDP loss case](windows-linux-udp-queue-recovery.md) on the final worker. A diagnostic hour lost 1,544 datagrams. Later zero-loss pilots changed the receiving test socket and do not qualify the ordinary worker. Verify the default Windows setup, runtime licenses and manifest in the final ZIP. |

The supported Flutter targets are Android, iOS, macOS and Windows.
A Linux-hosted test runner does not qualify a Linux product.

## Packaging and repeatable checks

* At review time [pub.dev](https://pub.dev/packages/flutter_vless/versions)
  served root 1.1.8+1 and the three implementations at 1.1.8.
  [Example](../../example/pubspec.yaml) resolves local path overrides.
  A clean app installed from the registry can still receive older code.
* The tracked-archive dry runs of the three platform packages from #32
  passed. Its root correctly refused dependency resolution while the
  raised implementation minimums were unavailable. Dry runs from the
  test branch included both iOS HEV slices and the universal macOS
  archive. This only checks archive contents. The existing public
  implementation versions cannot carry new binaries.
* Check the final package manifests, matching changelogs, SDK and AAR
  hashes and consumer setup. Keep raw experiments out of the public
  archive. After release approval, publish updated implementations before
  the root. Resolve a fresh app without overrides and an app locked to the
  old versions, then confirm the chosen runtime files and capabilities.
* For each final build, apply the [performance criteria](performance-acceptance.md)
  to fresh runs. Check direct and routed paths, balancing and failover,
  reconnect and cleanup alongside the repeated 41.93 Mbit/s workload.
  Keep diagnostic and ordinary Release rows separate.

## Review runs

The [Windows regression replay](https://github.com/XIIIFOX/flutter_vless/actions/runs/49881052013)
passed on Server 2025 with nine peak tests and three loopback and
delivery controls. The new checker accepted all 20 phases in the four
existing hours. No new hour was counted. Local Python 3.12 discovery
passed 295 Windows tests. The first run on macOS with Python 3.9.6
had three UDP subprocess errors and one timer failure. The rerun used
the Python 3.12 workflow environment with the same test code.

The local Flutter test run passed 684 tests
across the root, platform interface, three implementations and Example.
Ten integration cases required explicit Core binaries or soak settings.

The [compatibility run](https://github.com/XIIIFOX/flutter_vless/actions/runs/49880721694)
supplied both pinned Core versions and passed 693 Flutter and Dart tests
including the 34-node round-robin check. Its one skipped workload ran
separately in the [routing soak](https://github.com/XIIIFOX/flutter_vless/actions/runs/49880700089).
Do not add those local and CI counts together.

### Proxy routing and protocol checks

[Eight routing trials](evidence/proxy-routing-2026-12-16.csv) exercised
`random`, `roundRobin`, `leastPing` and `leastLoad` for one minute each
on Windows and macOS Intel. Both runners verified direct routes and
group membership with the pinned upstream Core 26.11.9. The source
paced blocks independently of the 41.93 Mbit/s hour. Each CPU reading
covers the Core process over approximately ten seconds, including the
final shorter interval. These are functional controls for routing.

| Platform | Verified across four policies | leastPing switch / return | leastLoad switch / return |
| --- | ---: | ---: | ---: |
| Windows | 510 MiB | 253 / 626 ms | 2,370 / 6,960 ms |
| macOS Intel | 488 MiB | 135 / 510 ms | 2,684 / 6,732 ms |

Failover and return are timed after deliberately changing node
availability. The configured health-check intervals were 400 ms for
leastPing and 10 s for leastLoad. The direct route remained available
with both members down. This interval measures policy recovery rather
than an unexplained outage of a healthy continuous transfer.

In the same workflow, both runners verified HTTP over 13 different
protocol and transport configurations, three launches apiece. All
[78 connection attempts](evidence/protocol-starts-2026-12-16.csv) passed,
including VLESS over TLS, Reality Vision, WebSocket, gRPC, HTTPUpgrade
and XHTTP H2/H3, VMess, Trojan, Shadowsocks AEAD/2022, Hysteria2
and userspace WireGuard. Intel passed 40 endpoint discovery tests.
These are local connectivity checks, separate from sustained routing
and from the packaged clients.

### macOS QUIC routing needs follow-up

The [first macOS compatibility job](https://github.com/XIIIFOX/flutter_vless/actions/runs/49880721694/job/153715286525)
failed the [QUIC Initial routing test](../../third_party/xray-vpn-routing/overlay/app/dispatcher/native_routing_quic_runtime_test.go)
for `default-proxy/sniff-true/empty-sni`. The client did not receive a
reply within three seconds. The proxy origin counted all six expected
payload hashes and one extra hash. The extra payload was observed once.
The empty-SNI decoder and three other empty-SNI paths passed. The test
prints a completion marker even when a subtest fails. Check the actual
exit status and origin counts.

This is a two-Core loopback test of optional native routing. It runs
without HEV, Wintun or a signed Network Extension. The Apple VPN
input enables QUIC detection for routing, so this path
deserves a separate check on the shipping configuration. The first
attempt passed on Windows and Ubuntu. The trace cannot distinguish a delayed
reply, an extra input, a fixture issue or a runtime defect. Keep the
deadline and exact-datagram checks. Capture per-datagram timing, origin
identities and an independent timer on repetition before attributing
this to a runner or the application.

GitHub [cancelled the first retry](https://github.com/XIIIFOX/flutter_vless/actions/runs/49880721694/job/153722698877)
before assigning an arm64 runner. A [fresh Core matrix](https://github.com/XIIIFOX/flutter_vless/actions/runs/49885464733)
at `ca2f6a8b` passed on macOS, Windows and Ubuntu. Apple Silicon
passed all 44 QUIC routing cases, including the [previously failing
case](https://github.com/XIIIFOX/flutter_vless/actions/runs/49885464733/job/153732334124)
in 0.20 s. The Core, routing test and compatibility workflow were
unchanged. The timeout is intermittent and its cause remains open.
