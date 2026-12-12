# Xray macOS 26.11.9-r2

The universal static XCFramework supports Apple Silicon and Intel.
The macOS app and packet tunnel adapt the Go soft memory limit from
192 to 384 MiB as the retained heap grows. The limit returns toward
192 MiB as demand subsides. RSS can exceed the soft limit.

This revision closes one-shot leastPing connections, bounds WebSocket
TLS and TCP DNS work, and exposes private balancer diagnostics. It
retains managed DNS, routing and Darwin interface binding.

- Upstream Xray-core `26.11.9`, commit `676eaf66f8f05d4d558ee7a74b4736623d3feeb9`
- [Producer and runtime checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/47540651136) at `369900f8f02dfcf28a0e7bec67778673638c6387`
- [XRay.xcframework.zip](https://github.com/XIIIFOX/flutter_vless/releases/download/xray-macos-v26.11.9-r2/XRay.xcframework.zip) SHA-256 `697de12072a0d7e623eec836fca5dace991d9597c1848c99b862f6cd73da9a96`
- Manifest SHA-256 `344621db9b9cacd97b8bc23064e3e0432f2f63fa093c93763dbb0266b20cca99`
