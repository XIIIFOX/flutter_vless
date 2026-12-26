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
| [Android producer](https://github.com/XIIIFOX/flutter_vless/actions/runs/51925046947) | Classic and Routing unsigned AAR builds passed on four ABIs each | Signing requires main. Verify published bytes in a clean consumer. |
| [Apple producer](https://github.com/XIIIFOX/flutter_vless/actions/runs/51923820604) | Removed Core packages prevented module resolution | Ported constructor, mux and routing tests to the current Core. |
| [Windows](https://github.com/XIIIFOX/flutter_vless/actions/runs/51925742531) | Both hosts reached a proxy readiness failure in domain routing | Preserve the failure until the traffic test passes. |
| [Clean CI cache](https://github.com/XIIIFOX/flutter_vless/actions/runs/51925748031) | Go reported the correct module without a source directory | Download the exact version, verify both checksums and test an empty cache. |
