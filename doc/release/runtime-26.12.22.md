# Xray 26.12.22 qualification

The [upstream release](https://github.com/XTLS/Xray-core/releases/tag/v26.12.22)
comes from `cb0b20ee851d7fd68a903756b0c6ae3cd6486349`. Record the producing
main commit, release tag, asset digest and consumer commit for each platform
before accepting an hour. An empty metric means no measurement is available.

## Release measurements

| Platform and test | Time | CPU mean / p99 / max % | Samples ≥50% | Memory MiB | Mbit/s | Loss / worst gap | Evidence |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Windows 2022 and 2025, VPN | Pending | — | — | — | — | — | TCP, IPv6 UDP and mixed pressure |
| Windows 2022 and 2025, SOCKS | Pending | — | — | — | — | — | Xray only |
| Android emulator, Release Example | Pending | — | — | — | — | — | Bulk TCP and short connections |
| iPhone 13 Pro Max, signed extension | Pending | — | — | — | — | — | One UDP flow, then separate 4 and 8 flow controls |
| macOS Intel, hosted native tunnel | Pending | — | — | — | — | — | Published SDK and HEV, controlled peer |
| macOS Apple Silicon, hosted native tunnel | Pending | — | — | — | — | — | Published SDK and HEV, controlled peer |

Use the [performance criteria](performance-acceptance.md). Target 3,600 s
at 41.94304 Mbit/s (5 MiB/s). CPU is relative to one logical core. Keep
the sampling period, counts above threshold and five-second aggregates.
Report requested and delivered bytes independently. Preserve incomplete
runs, restart reasons and first and last minute memory. A hosted macOS
tunnel does not establish installed Network Extension behavior. Android
guest counters and iOS process counters have different scopes.

## Earlier measurements for comparison

These hours used the previous Xray. See the linked reports for timing,
RSS accounting, flags and partial runs. The last column reports missing
UDP datagrams or failed TCP exchanges and the longest gap in milliseconds.

| Platform / workload | CPU mean / p99 / max % | Samples ≥50% | Memory MiB | Mbit/s | Loss / gap ms |
| --- | ---: | ---: | --- | ---: | ---: |
| [Android protect3](android-protect3-hour.md), Xray + tun2socks | 9.53 / 20.79 / 50.48 | 1 / 3,576 | RSS 125.00 → 136.13 | 41.94237 | 0 / 616.78 |
| [iPhone 165](ios-signed-hour-165.md), extension, UDP | 26.19 / 46.42 / 51.20 | 1 / 3,517 | Footprint 14.22 → 16.29 | 41.94304 | 0 / 46.17 |
| [Windows 2022](windows-udp-native.md), steady IPv6 UDP, 2 MiB sink | 16.42 / 32.81 / 45.33 | 0 | Peak RSS 84.56 | 41.94304 | 0 / 16.06 |
| Windows 2022, steady, 8 MiB | 14.08 / 31.25 / 40.61 | 0 | Peak RSS 83.58 | 41.94304 | 0 / 13.95 |
| Windows 2025, steady, 2 MiB | 24.15 / 45.30 / 95.37 | 12 | Peak RSS 89.70 | 41.94304 | 0 / 67.24 |
| Windows 2025, steady, 8 MiB | 26.85 / 46.88 / 140.59 | 15 | Peak RSS 89.29 | 41.94304 | 0 / 71.06 |
| Windows 2022, mixed, 8 MiB | 30.36 / 54.68 / 73.45 | 80 | Peak RSS 98.28 | 41.13911 | 282,633 / 1,669.62 |

Three other [mixed Windows runs](windows-udp-native.md) stopped early.
The iPhone 165 eight-flow trial recorded 30 samples at or above 50%
in one minute. Android's partial daemon-inclusive series cannot be used
as a full-hour comparison.

## Build and regression log

| Check | Observation | Follow-up |
| --- | --- | --- |
| [Windows RACK](../../third_party/tun2socks-windows/README.md), isolated transfer | With coarse timestamps the old helper stack sent 53,981,400 B for 7,500,000 B of payload, including 31,292 retransmissions. After correction both native and coarse clocks produced 7,795,848 B with zero retransmissions. | Eight ordering checks passed, including wrap and tick zero. Confirm UDP delivery separately on Windows with Wintun. |
| [Android producer](https://github.com/XIIIFOX/flutter_vless/actions/runs/51925046947) | Classic and Routing unsigned AAR builds passed on four ABIs each | The signed release below was verified in a clean consumer. |
| [Apple producer](https://github.com/XIIIFOX/flutter_vless/actions/runs/51923820604) | Removed Core packages prevented module resolution | Ported constructor, mux and routing tests to the current Core. |
| [Windows](https://github.com/XIIIFOX/flutter_vless/actions/runs/51925742531) | Both hosts reached a proxy readiness failure in domain routing | The managed rerun below passed the domain routing check. |
| [Clean CI cache](https://github.com/XIIIFOX/flutter_vless/actions/runs/51925748031) | Go reported the correct module without a source directory | Download the exact version, verify both checksums and test an empty cache. |
| [Android CI](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931030968/job/160559861603) | On a reused TCP tuple the control timed out five times at 8 s. The patched worker connected 5/5 in 3.072–4.434 ms. | 420 Kotlin and [54 emulator checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931030968/job/160559861466) passed. This used a fixture for the patched worker. |
| [Apple SDKs](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931022580) | iOS simulator and macOS both passed resolver refusal, routing, balancer and FakeDNS checks. A deliberate 350 ms HEV hold expired a datagram on each IP family. | Both sessions recovered 8/8 on the same connection. Keep fault injection separate from normal transfer loss. |
| [Windows build](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931034820) | Server 2022 and 2025 passed the managed build, proxy tests, VPN and Example on 26.12.22. | This validates functionality before the hour. |
| [Windows version check](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931025880) | 2,016 of 2,048 clock readings per host repeated. The patched worker passed all TCP checks. The first mixed test stopped at the version guard while the published asset was 26.11.9. | Zero UDP measurement time. Repeat on the matching public Core. |
| [XDRIVE](https://github.com/XIIIFOX/flutter_vless/actions/runs/51931030968) | S3 control connections went to the logical proxy instead of the storage URL. The two relay tests passed on Linux, Windows and macOS after restoring URL selection. | Verify explicit fronts, signed requests, byte equality and resource cleanup. |
| [Idle XDRIVE cleanup](https://github.com/XIIIFOX/flutter_vless/actions/runs/51935867623) | The internal fixture hit an import cycle after Core started importing XDRIVE. An external test now uses the real Core transport table. | Closing the Core drained the waiting WAL reader within 1 s and left the parent context active. |

## Release provenance

All four tags point at [05b40410](https://github.com/XIIIFOX/flutter_vless/commit/05b40410badcd5f1b1b64cde2b06e45393fc3256)
on main. The checks compared the release asset list, GitHub digests and fresh
unauthenticated downloads with the producer output. Each link records the full SHA-256.

| Build | Public assets | Consumer check |
| --- | --- | --- |
| [Android](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939846233) | [26.12.22-protect1](xray-android-v26.12.22-protect1.md) | [b7ae91d5](https://github.com/XIIIFOX/flutter_vless/commit/b7ae91d5) clean Gradle home, Release Example 166 on API 35 arm64, installed APK and packaged binaries checked. [Flutter smoke](https://github.com/XIIIFOX/flutter_vless/actions/runs/51943035435) passed. |
| [Windows](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939842628) | [26.12.22-r1](xray-windows-v26.12.22-r1.md) | [b533305f](https://github.com/XIIIFOX/flutter_vless/commit/b533305f) on [Server 2022 and 2025](https://github.com/XIIIFOX/flutter_vless/actions/runs/51941862463), fresh VPN and proxy consumers. |
| [iOS and macOS](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939838779) | [iOS](xray-ios-v26.12.22-r1.md) and [macOS](xray-macos-v26.12.22-r1.md) | The installer verifies the producer, archive, slices and extracted bytes. |

The transitional [Intel](https://github.com/XIIIFOX/flutter_vless/actions/runs/51943034679)
and [Android](https://github.com/XIIIFOX/flutter_vless/actions/runs/51943039371)
jobs stopped on inconsistent version assertions while the Apple SDKs were
still being built. Neither recorded transfer measurements. Recheck the
shared pins on the complete consumer commit.

## Protocol checks before the sustained tests

[Windows](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939849868/job/160587681318)
and [macOS](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939849868/job/160587680879)
used checksum-pinned upstream Xray 26.12.22 on loopback. All 78 HTTP payloads
matched. Times below measure the first HTTP response in milliseconds, including
the client startup. They tell us how the controlled protocol pairs behaved.
They do not measure installed VPN latency or processor load.
[Individual observations](evidence/26.12.22/protocols.csv).

| Protocol and transport | Windows min / median / max ms | macOS min / median / max ms |
| --- | ---: | ---: |
| hysteria2 | 49.84 / 50.37 / 74.13 | 29.38 / 32.46 / 36.34 |
| shadowsocks-2022 | 46.04 / 46.54 / 46.74 | 34.72 / 41.10 / 49.12 |
| shadowsocks-aead | 46.18 / 46.38 / 46.92 | 24.86 / 35.91 / 43.61 |
| trojan-raw-tls | 48.07 / 48.09 / 58.04 | 43.16 / 47.82 / 54.40 |
| vless-grpc-tls | 48.41 / 48.56 / 60.52 | 22.76 / 53.75 / 57.12 |
| vless-httpupgrade-tls | 48.12 / 48.27 / 68.34 | 57.57 / 60.89 / 66.19 |
| vless-raw-reality-vision | 47.96 / 47.99 / 58.41 | 26.06 / 35.28 / 64.57 |
| vless-raw-tls | 47.68 / 48.28 / 49.61 | 37.69 / 51.09 / 62.40 |
| vless-websocket-tls | 47.06 / 47.96 / 47.97 | 31.42 / 40.72 / 42.01 |
| vless-xhttp-h2-tls | 48.15 / 49.06 / 59.13 | 48.85 / 49.01 / 65.34 |
| vless-xhttp-h3-tls | 50.25 / 62.00 / 74.75 | 42.60 / 56.94 / 63.87 |
| vmess-aead-raw | 45.98 / 46.50 / 47.41 | 36.28 / 36.67 / 55.28 |
| wireguard-userspace | 47.54 / 48.18 / 67.77 | 28.83 / 47.21 / 52.58 |
