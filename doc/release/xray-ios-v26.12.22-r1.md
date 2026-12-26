# Xray iOS 26.12.22-r1

The static XCFramework includes arm64 device and arm64 and x86_64 simulator slices. It exports the bounded UDP reply channel for the Packet Tunnel provider. The host app retains the normal SOCKS path. Rebuild the app and its extension together.

Built from [flutter_vless main](https://github.com/XIIIFOX/flutter_vless/commit/05b40410badcd5f1b1b64cde2b06e45393fc3256)
using [Xray-core 26.12.22](https://github.com/XTLS/Xray-core/releases/tag/v26.12.22)
at `cb0b20ee851d7fd68a903756b0c6ae3cd6486349` with Go 1.27.5. The managed build includes VPN routing
and connection lifetime fixes. The XDRIVE transport
uses cloud service URLs unless an explicit front is configured.

[Build and checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/51939838779) · [Download XRay.xcframework.zip](https://github.com/XIIIFOX/flutter_vless/releases/download/xray-ios-v26.12.22-r1/XRay.xcframework.zip)

| Asset | SHA-256 |
| --- | --- |
| `SHA256SUMS` | `6f0ba4e9db5277180a555541da737e3b99b5c7e639460e7281f804ff0e776898` |
| `XRay.xcframework.zip` | `c27965bf3b899bbaeb3873dcd6d982f3e615391d8088d073c0a4f003c6ff589c` |
| `manifest.json` | `562cee348cec0c7698f5b1cf54c8677c1631bd8fb8eff3c96ee8ac28b55ba48f` |
