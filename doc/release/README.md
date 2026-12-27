# Package releases

[26.12.22 runtime qualification and hourly comparisons](runtime-26.12.22.md)

Keep the root and federated changelogs aligned with their package metadata.
Native runtime versions, Dart package versions and example build numbers are
separate values.

<a id="selected-build-suffix-version-plan"></a>

## Package versions

| Package | Version |
| --- | --- |
| `flutter_vless_platform_interface` | `1.1.9` |
| `flutter_vless_android` | `1.1.9` |
| `flutter_vless_macos` | `1.1.9` |
| `flutter_vless_windows` | `1.1.9` |
| `flutter_vless` | `1.1.9` |

The root requires `^1.1.9` for all three implementations and the platform
interface. Each implementation also requires `^1.1.9` of the interface.
Native runtime revisions and application build numbers follow their own versioning.

## Native runtimes

The repository uses Xray-core **26.12.22**, pinned to
`cb0b20ee851d7fd68a903756b0c6ae3cd6486349` and built with Go 1.27.5.
See the [qualification table](runtime-26.12.22.md) for per-platform results.

| Platform | Runtime notes |
| --- | --- |
| Android | [26.12.22-protect1](xray-android-v26.12.22-protect1.md), signed AAR with TCP port reuse recovery |
| iOS | [26.12.22-r1](xray-ios-v26.12.22-r1.md), [UDP reply channel](../../third_party/xray-ios-udp/README.md) and HEV 2.15.0 with recovery |
| macOS | [26.12.22-r1](xray-macos-v26.12.22-r1.md) with bundled HEV 2.15.0 and UDP recovery |
| Windows | [26.12.22-r1](xray-windows-v26.12.22-r1.md), Wintun 0.14.1 and the [pinned tun2socks x64 helper](../../third_party/tun2socks-windows/README.md) in managed VPN setup |

Example resolves the implementation packages in this checkout. Rebuild the app
and its Apple packet tunnel extension to use the new libraries. Applications
using previously published Dart packages retain those packages' runtime pins.

Verify public archive/AAR checksums and loaded capabilities before updating
consumer pins. Update Apple SwiftPM and CocoaPods references together. Keep
Android device/emulator ABIs and 16 KiB alignment, Apple memory safeguards,
private startup interfaces and managed-service ownership intact.

See the [integration record](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/integration-1.1.8-2.md) for branch history,
[performance criteria](performance-acceptance.md) and device coverage.
The [signed iPhone comparison](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/ios-signed-hour-165.md) includes the
hourly CPU and delivery data, memory breakdown and separate UDP and
TCP controls on the iOS candidate.

## Release workflow

1. Review user-visible changes in the root and platform changelogs. Keep setup,
   API documentation and examples consistent with the exported interfaces.
2. Run relevant Dart and native tests, platform builds and controlled runtime
   tests. Use the [VPN matrix](../device_matrix.md) for live DNS, routing,
   statistics, lifecycle and recovery checks on the affected systems.
3. Inspect package contents with a publication dry run. Exclude build outputs,
   credentials, private profiles and internal validation records.
4. Check clean dependency resolution using the version constraints above,
   without local overrides. Confirm registry availability before publishing.
5. Publish the platform interface, updated implementations and root package in
   dependency order. Native runtime distribution follows its own
   [Android Maven checklist](android-runtime-maven-central.md) and
   [Apple SDK build guide](../../ios/XRAY_BUILD.md).

For Apple provider changes, update existing host extensions as described in the
platform guides. A new package dependency does not replace an iOS provider file
previously copied into an application.
