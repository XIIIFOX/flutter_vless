# Package releases

Keep the root and federated changelogs aligned with their package metadata.
Native runtime versions, Dart package versions and example build numbers are
separate values.

<a id="selected-build-suffix-version-plan"></a>

## Package versions

| Package | Version |
| --- | --- |
| `flutter_vless_platform_interface` | `1.1.8` |
| `flutter_vless_android` | `1.1.8` |
| `flutter_vless_macos` | `1.1.8` |
| `flutter_vless_windows` | `1.1.8` |
| `flutter_vless` | `1.1.8+2` |

The root requires the implementation packages and platform interface at
`^1.1.8`. Pub treats the build suffix as part of package version ordering;
published package versions cannot be overwritten. Native runtime revisions
and application build numbers follow their own versioning.

## Native runtimes

The repository uses Xray-core **26.11.9**, pinned to
`676eaf66f8f05d4d558ee7a74b4736623d3feeb9` and built with Go 1.27.3.

| Platform | Runtime notes |
| --- | --- |
| Android | [26.11.9-protect2](xray-android-v26.11.9-protect2.md) |
| iOS | [26.11.9-r2](xray-ios-v26.11.9-r2.md) and [candidate HEV 2.15.0-r1](hev-ios-v2.15.0-r1.md) |
| macOS | [26.11.9-r2](xray-macos-v26.11.9-r2.md) and [HEV 2.15.0-r2](hev-macos-v2.15.0-r2.md) ([HEV downloads](https://github.com/XIIIFOX/flutter_vless/releases/tag/hev-macos-v2.15.0-r2)) |
| Windows | [26.11.9-r2](xray-windows-v26.11.9-r2.md) |

Example resolves the implementation packages in this checkout. Rebuild the app
and its Apple packet tunnel extension to use the new libraries. Applications
using previously published Dart packages retain those packages' runtime pins.

The December qualification records compare CPU, memory and delivery during
first connections, reconnects and sustained transfers.
[iPhone receipts and five-second samples](hev-ios-v2.15.0-r1.md#second-physical-run-on-10-december)
and [desktop and Android measurements](https://github.com/XIIIFOX/flutter_vless/blob/836ad158e84ea80865281272affa6a324ea25856/doc/release/vpn-forwarding-performance-regressions.md).

Verify public archive/AAR checksums and loaded capabilities before updating
consumer pins. Update Apple SwiftPM and CocoaPods references together. Keep
Android device/emulator ABIs and 16 KiB alignment, Apple memory safeguards,
private startup interfaces and managed-service ownership intact.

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
