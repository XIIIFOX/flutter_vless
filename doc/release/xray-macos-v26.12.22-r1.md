# Xray macOS 26.12.22-r1

The universal XCFramework includes Intel and Apple Silicon. Both the app and Packet Tunnel extension use the desktop memory policy. Rebuild both targets with the matching SDK and the bundled HEV worker.

Built from [flutter_vless main](https://github.com/XIIIFOX/flutter_vless/commit/05b40410badcd5f1b1b64cde2b06e45393fc3256)
using [Xray-core 26.12.22](https://github.com/XTLS/Xray-core/releases/tag/v26.12.22)
at `cb0b20ee851d7fd68a903756b0c6ae3cd6486349` with Go 1.27.5. The managed build includes VPN routing
and connection lifetime fixes. The XDRIVE transport
uses cloud service URLs unless an explicit front is configured.

[Build and checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939838779) · [Download XRay.xcframework.zip](https://github.com/XIIIFOX/flutter_vless/releases/download/xray-macos-v26.12.22-r1/XRay.xcframework.zip)

| Asset | SHA-256 |
| --- | --- |
| `SHA256SUMS` | `601a35ab6ba17056b7089bfea9b9125b7a5c4f00186babe37884214f1710ee3a` |
| `XRay.xcframework.zip` | `e5d778e113115835d272fe8a0343aa3c76a2b3bfbe4518d01a71a6643389f78e` |
| `manifest.json` | `ef2b7c3c644562deb0754dd4d1447bdda1075cc6ae1480d2126809864c844dfe` |
