# Xray Windows 26.11.9-r2

Managed Windows x64 runtime for flutter_vless. It builds
[Xray-core 26.11.9](https://github.com/XTLS/Xray-core/releases/tag/v26.11.9)
at `676eaf66f8f05d4d558ee7a74b4736623d3feeb9` with Go 1.27.3.

The runtime closes each leastPing HTTP probe connection after use. It
also cancels pending WebSocket handshakes and routed TCP DNS requests
on shutdown. It supports opt-in VPN balancer diagnostics. The
`native-balancer capabilities` command reports capability `1` and
`native-services capabilities` reports the managed-lifetime bitmap `7`.

The [Windows build](https://github.com/XIIIFOX/flutter_vless/actions/runs/47540661659)
used [producer commit 369900f8](https://github.com/XIIIFOX/flutter_vless/tree/369900f8f02dfcf28a0e7bec67778673638c6387).
Windows Server 2022 and 2025 produced byte-identical executables.
The [Core regression checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/47540040208)
verified that each one-shot probe closes its connection.

Both runners passed proxy routing, Wintun VPN, numeric IPv6, private
balancer diagnostics and cleanup. The VPN checks timed the first
verified HTTPS response from startup. The repeat reversed the domain
routes. The balancer test timed protected recovery separately.

| Windows Server | First HTTPS | Repeat HTTPS | Balancer recovery |
| --- | ---: | ---: | ---: |
| 2022 | 1,976 ms | 1,485 ms | 2,406 ms |
| 2025 | 1,891 ms | 1,932 ms | 2,281 ms |

| File | SHA-256 |
| --- | --- |
| `Xray-windows-managed-64.zip` | `925e94228279c9dc4735160cf551277737e45ae845a8916c9368d7e2ba3caf12` |
| `xray.exe` in the archive | `09e0fdcbf410abb9a0707be8f8ccbbe280a16e1b68a9fae4ab8eba6a914d72b8` |
| `manifest.json` | `60ba02b46c934048a5c4d90d35072f508cb05956bf4e84e697e592824f779966` |

The release uses the Windows Server 2022 archive, manifest and SHA256SUMS.
The archive includes the executable, the full project GeoDAT files and
the Xray license. VPN mode also requires tun2socks and Wintun.
