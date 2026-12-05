# Xray iOS 26.11.9-r2

The static XCFramework supports arm64 devices and arm64 and x86_64 simulators.
The packet tunnel uses the 30 MiB mobile Go memory limit.

This revision closes one-shot leastPing connections, bounds WebSocket
TLS and TCP DNS work, and exposes private balancer diagnostics. It
retains managed DNS, routing and Darwin interface binding.

- Upstream Xray-core `26.11.9`, commit `676eaf66f8f05d4d558ee7a74b4736623d3feeb9`
- [Producer and runtime checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/47540651136) at `369900f8f02dfcf28a0e7bec67778673638c6387`
- [XRay.xcframework.zip](https://github.com/XIIIFOX/flutter_vless/releases/download/xray-ios-v26.11.9-r2/XRay.xcframework.zip) SHA-256 `21c204b77d1315a73137c273edcfc13c0fe77c20c825907280dbabba50d5fb0f`
- Manifest SHA-256 `a758f79dbf7ad650307d33ebf7d4a58e9ee973ee333154e1265f23c3e0812a61`
