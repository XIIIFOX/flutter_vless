# Xray Android 26.11.9-protect3

The updated tun2socks workers allow a fresh TCP SYN to reopen a recently
closed connection on the same pair of addresses and ports. The regression
test also covers duplicated SYNs and stale packets. Use this AAR with the
Android service that creates the private worker configuration with mode
0600 before writing SOCKS credentials.

The Maven coordinate is `dev.tfox.fluttervless:xray-android:26.11.9-protect3`.
The [signed build](https://github.com/XIIIFOX/flutter_vless/actions/runs/50620512124)
used producer `d9453996adb6bf638c693c7a172345564ed79ce3`, Go 1.27.3 and
[Xray 26.11.9](https://github.com/XTLS/Xray-core/commit/676eaf66f8f05d4d558ee7a74b4736623d3feeb9).
Each Xray library was rebuilt from the same Core revision as protect2.
The build retains socket protection, native routing, one-shot leastPing
cleanup and cancellation of pending WebSocket TLS and TCP DNS operations.
The reviewed workers use Go 1.26.3. All eight libraries have 16 KiB ELF
load alignment across arm64-v8a, armeabi-v7a, x86 and x86_64.
Both GeoDAT files match protect2.

## Distribution

Central validated the signed bundle. [Publication](https://github.com/XIIIFOX/flutter_vless/actions/runs/50622328516)
failed because the organization reached its monthly release size limit.
The library and Example use [protect1](xray-android-v26.11.9-protect1.md)
from Maven Central. Only the [separate candidate checkout](https://github.com/XIIIFOX/flutter_vless/tree/92b34b62e241e23d0af16f879a56d2dd698d2acd)
resolves protect3 from the
[public Maven snapshot](https://github.com/XIIIFOX/flutter_vless/tree/f5c5004a7f947434e377aa93d79ad2874ede03c2/dev/tfox/fluttervless/xray-android/26.11.9-protect3)
at commit `f5c5004a7f947434e377aa93d79ad2874ede03c2`. All 40 files match the signed bundle.
The Example uses strict SHA-256 verification. The four detached signatures
were checked with the same public key as protect2.

| File | SHA-256 |
| --- | --- |
| [AAR](https://raw.githubusercontent.com/XIIIFOX/flutter_vless/f5c5004a7f947434e377aa93d79ad2874ede03c2/dev/tfox/fluttervless/xray-android/26.11.9-protect3/xray-android-26.11.9-protect3.aar) | `8b17db6b8fbc4fb4e8d9c65e7be1e6df93926ec16898b7373ec8dd09eadf88de` |
| [POM](https://raw.githubusercontent.com/XIIIFOX/flutter_vless/f5c5004a7f947434e377aa93d79ad2874ede03c2/dev/tfox/fluttervless/xray-android/26.11.9-protect3/xray-android-26.11.9-protect3.pom) | `90dbc18c74b9c50805acbc102de986dbb0bbf5a57f828eedec76381369501a46` |
| `manifest.json` | `e285ad074b152c2d5760731c645631449ecb7370b29dec56e6955e226c3fe2aa` |

See the [Central checklist](android-runtime-maven-central.md)
and the [ordinary Release Example test](../../tool/fixtures/tcp_tuple_reuse/release/README.md).
