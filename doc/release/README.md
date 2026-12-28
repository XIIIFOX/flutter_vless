# Package releases

[26.12.22 runtime qualification and hourly comparisons](runtime-26.12.22.md)

Keep the root and federated changelogs aligned with their package metadata.
Native runtime versions, Dart package versions and example build numbers are
separate values.

<a id="selected-build-suffix-version-plan"></a>

## Package versions

| Package | Version |
| --- | --- |
| `flutter_vless_platform_interface` | `1.1.9+1` |
| `flutter_vless_android` | `1.1.9+1` |
| `flutter_vless_macos` | `1.1.9+2` |
| `flutter_vless_windows` | `1.1.9+1` |
| `flutter_vless` | `1.1.9+1` |

The root requires `^1.1.9+2` for macOS to exclude the oversized archive, and
`^1.1.9+1` for Android, Windows and the platform interface. Each implementation also requires `^1.1.9+1` of the interface.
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

## Pre-publication checks

Version 1.1.9 passed the tests and a dry run but lost ten pub points because
30 files in `bin/` and `lib/` needed formatting. The platform packages also
lacked standalone examples. The Android package uses a file allowlist, so a
new example needs a matching entry in its `.pubignore`.

1. Use stable Flutter. Update the five pubspecs, changelogs, usage constraints and
   the Example lockfile. Keep the existing API and SDK range when it already
   admits the latest stable dependency. Review breaking upgrades individually.
2. With the local federated paths used by CI, run `flutter pub upgrade` in the
   root, the four packages and Example. Run `python3 tool/pub_release.py check`
   after resolution. CI checks the public Dart sources including CLI tools,
   examples, metadata and dependency versions. Resolve stale locks, including
   transitive upgrades available to Example. Keep the Flutter SDK pins intact.
3. After successful CI and merge, check out the exact origin/main commit in a
   clean worktree. Run each command below in order. **Without** `--publish` the
   command checks a single package without uploading it. **With** `--publish`
   it repeats those checks and publishes that package. Wait for pub.dev to
   resolve each new dependency before checking its consumers.

```sh
python3 tool/pub_release.py flutter_vless_platform_interface --publish
python3 tool/pub_release.py flutter_vless_android --publish
python3 tool/pub_release.py flutter_vless_macos --publish
python3 tool/pub_release.py flutter_vless_windows --publish
python3 tool/pub_release.py flutter_vless --publish
```

The release command exports **two** clean trees of the same Git commit. It resolves hosted dependencies
without local overrides, runs analysis and tests, inspects the publication dry
run and requires a full [pana](https://pub.dev/packages/pana) score with
documentation enabled (currently 160/160). It checks the remote main commit
again immediately before uploading. Stop on a failed or incomplete check.
The dry run must report zero warnings. For a consecutive build suffix
(`+1` to `+2`), pub may suggest a patch increment. Only that specific
informational hint is accepted. Other hints require review.
Never bypass the checks with a standalone forced upload.

After indexing, verify each version and score on pub.dev. Install the root
from an empty pub cache, confirm the resolved implementations, open the live
README cover via the pub.dev image proxy and check all four screenshots.
The registry may finish analyzing a version several minutes after upload.


### Keep Flutter test output out of releases

In macOS 1.1.9+1 a Flutter test kernel increased the compressed package from
about 0.7 MB to 15 MB, despite a full pana score. Run tests only in the first
tree. Use the second tree for packaging and check the file listing again
immediately before upload. The checks reject build directories, compiled
Dart kernels and unexpected archive growth. The current review limits are
2 MiB per federated package and 16 MiB for the root, which includes the
README artwork, screenshots and Example. Inspect any increase before
changing those limits. A package-level `.pubignore` needs its own build
exclusions even when Git ignores those paths.
