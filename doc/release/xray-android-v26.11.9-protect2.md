# Xray Android 26.11.9-protect2

This managed Xray build releases one-shot leastPing HTTP connections,
bounds WebSocket TLS handshakes and cancels routed TCP DNS queries
when their deadline expires. It includes native routing and Android
socket protection. Balancer selection history is available in optional
diagnostic builds.

The Maven coordinate is
`dev.tfox.fluttervless:xray-android:26.11.9-protect2`. The
[upstream Core](https://github.com/XTLS/Xray-core/releases/tag/v26.11.9)
is commit `676eaf66f8f05d4d558ee7a74b4736623d3feeb9`.
The [signed build](https://github.com/XIIIFOX/flutter_vless/actions/runs/47544681457)
used producer `7803fdd462cc332a55887fc972f6edafe5969e19` with
Go 1.27.3. All four fresh Core binaries have 16 KiB ELF load alignment.
The AAR includes arm64-v8a, armeabi-v7a, x86 and x86_64. Its tun2socks
and GeoDAT files match protect1.

The [Maven Central publication](https://github.com/XIIIFOX/flutter_vless/actions/runs/47545811197)
released the reviewed deployment. The four public files and their
detached signatures match the signed build. All four signatures
verified against the same public key as protect1.

| File | SHA-256 |
| --- | --- |
| `xray-android-26.11.9-protect2.aar` | `a609a972b55229026980b1be45fa7b94f83ece1f9db243085df5d75c38cb6b50` |
| `xray-android-26.11.9-protect2.pom` | `716da3511ff9d7f5f0e18695a0d003495b83fc9e7c0ec0ad80b0114357f21ea3` |
| `manifest.json` | `9ac79039739c5418c722bc1d4136a686c9cf20285a0fdd178f847e642acd4cff` |
