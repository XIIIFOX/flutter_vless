# iOS

iOS uses a Network Extension packet tunnel. SwiftPM links Xray 26.12.22,
the Tun2SocksKit 5.15.0 adapter and the bundled HEV 2.15.0 static library.
The [published SDK](#using-the-prebuilt-xray-framework) and its checked-in
copy both support grouped UDP replies in the packet tunnel.
The tunnel checks for UDP queue recovery before starting HEV. A full outbound
queue can temporarily drop datagrams. Subsequent datagrams can still use the
same association once the queue drains.

The device and simulator slices, checksums and license notices are in
`ios/flutter_vless/Vendor`. Run `shasum -a 256 -c HEV-SHA256SUMS` from that
directory to verify the library. Rebuild both Apple targets from the pinned
sources with `bash tool/build_apple_queue_hev.sh build/hev-verification`
from the repository root, using a fresh output directory.

## Quick Run The Example

The bundled example already contains an `XrayTunnel` target. Use it first when
you want to verify signing, App Groups, and Packet Tunnel behavior before
copying setup into your own app.

```bash
cd example
flutter pub get
open ios/Runner.xcworkspace
```

In Xcode, select a real iPhone and set the same Apple Team on:

- `Runner`
- `XrayTunnel`

Then run from Xcode. After signing is configured, CLI runs can also work:

```bash
flutter run -d <your-iphone-id>
```

## What You Need

- a real Apple Developer account and a signing-capable iPhone
- iOS 15.0 or newer as the deployment target
- a Packet Tunnel extension target
- App Groups enabled on both the app and the tunnel target
- shared Keychain access between both targets (the existing App Group can be
  used; a dedicated Keychain access group is optional)
- the same base app bundle id passed from Dart

## Bundle Id Convention

Pass the base app bundle id to `initializeVless()`:

```dart
await flutterVless.initializeVless(
  providerBundleIdentifier: 'com.example.myapp',
  groupIdentifier: 'group.com.example.myapp',
  keychainAccessGroup: 'group.com.example.myapp',
);
```

The plugin appends `.XrayTunnel` internally for the tunnel extension.

## Runtime Notes

- real-device testing is strongly preferred
- `supportedModes` contains `VlessMode.vpn` and `VlessMode.localProxy`.
  Local mode runs in the app process. Use `getLocalProxy()` after `CONNECTED`
  to configure a SOCKS or HTTP client. iOS does not offer `systemProxy`.
- VPN sessions require traffic protection; recovery reports
  `CONNECTING` until the provider's forwarding health checks pass
- use Xray `direct` domain rules for split routing, including `domain:ru`
  or `domain:io`; the provider still routes these connections directly
- non-empty system `bypassSubnets` are rejected before the current session changes;
  there is no option to disable VPN traffic protection
- app-level blocking is not the same thing as tunnel routing

Use the current example provider when updating an existing integration. The
manager policy and provider recovery behavior work together. Reconnect from the
app to update older saved profiles; the current provider rejects profiles without
the required system protection. See
[iOS traffic protection](../security.md#ios-traffic-protection) for lifecycle
behavior and operating-system exceptions.

## Updating `geoip.dat` And `geosite.dat`

The iOS runtime can load geodata from a shared App Group directory, so these
files can be updated without rebuilding or releasing the application. Download
and validate both files in the containing app, then pass the absolute directory
path when starting Xray:

```dart
await flutterVless.startVless(
  remark: parsed.remark,
  config: parsed.getFullConfiguration(),
  geoAssetsDirectory: appGroupGeoDirectory,
);
```

The directory must be an existing absolute path. The Core bridge validates
files referenced by the configuration, including custom `ext:` data;
unused standard files are optional. The pinned published
`xray-ios-v26.12.22-r1` SDK supplies this bridge. For Packet Tunnel mode use the App Group shared by `Runner`
and `XrayTunnel`. Invalid referenced assets fail startup instead of silently
falling back to bundle files. Certificate/key lookup has a separate Core root.

Update the files while Xray is stopped. Download to temporary names, validate
the complete pair, and atomically replace the live files before the next
`startVless()` call. Do not overwrite a `.dat` file in place while Xray may be
reading it. Passing a new directory on a later start switches the next runtime
session; omitting `geoAssetsDirectory` restores Xray's default/bundled lookup.

The packaged Packet Tunnel provider forwards `geoAssetsDirectory` from its
`providerConfiguration` and calls `XRaySetAssetLocation` before `XRayStart`.
The example uses the packaged provider through this wrapper:

```text
example/ios/XrayTunnel/PacketTunnelProvider.swift
```

Calling Darwin `setenv()` in Swift is not equivalent: after gomobile has
initialized the Go runtime, Xray's Go-side `os.LookupEnv()` does not observe
that change. `XRaySetAssetLocation` performs the update inside Go and validates
the requested asset location first; Core checks the files referenced by the profile.

## Using the prebuilt Xray framework

SwiftPM looks for `ios/flutter_vless/XRay.xcframework` first, then
`ios/XRay.xcframework`. The repository includes a verified copy of the
[GitHub Release](../release/xray-ios-v26.12.22-r1.md) at the second path.
Remove stale copies at the first path when updating.

If neither path exists, SwiftPM downloads the same archive and verifies
its SHA-256 checksum. Both builds enable the bounded UDP reply channel
and HEV queue recovery in the packet tunnel. The app-side proxy keeps
ordinary SOCKS UDP behavior. To check the provider after linking, follow
the [extension verification steps](../../ios/XRAY_BUILD.md).

For a CocoaPods app target, use the same SDK in `ios/XRay.xcframework`
inside the installed `flutter_vless` package. When this directory is
absent, place the checksum-verified framework there before building.
Flutter integrates the pod as a local `:path` dependency, for which
CocoaPods skips `prepare_command`. The tunnel target still uses SwiftPM.

## Rebuilding the Xray Framework

The release build uses Go 1.27.5. It enables the packet tunnel UDP
channel and retains listener cleanup after invalid server `h2Params`.
Use full Xcode and Go 1.27.3 or newer. To keep concurrent XHTTP
uploads within the iOS Network Extension memory budget, the build patches a
temporary clone of Go's standard library and caps the HTTP/2 upload scratch
buffer at 128 KiB per stream. Your installed Go toolchain is never modified.

The cap can be adjusted only for a deliberate runtime experiment:

```bash
cd ios
XRAY_BALANCER_DIAGNOSTICS=1 H2BUF_CAP_KB=128 ./build_xray_ios.sh
```

Accepted values are 16–512 KiB. The build verifies its Go stdlib patch anchor
and fails instead of creating an unprotected framework if a future Go release
changes that source layout. For the complete build command, supported
overrides, and rationale, see [Build XRay.xcframework](../../ios/XRAY_BUILD.md).

## Suggested Setup Flow

For a standard Flutter Runner project, use
[`setup --platform ios --vpn`](../project-setup.md#macos-and-ios) to configure
the target and entitlements. For manual integration:

1. Run the bundled example on a real iPhone.
2. Add the package to your own app.
3. Create a Packet Tunnel extension named `XrayTunnel`.
4. Enable App Groups and Network Extensions on both targets. Configure
   [shared Keychain access](#keychain-profile-migration) using the App Group
   or an optional dedicated Keychain group.
5. Set `Runner`, `XrayTunnel`, and generated SwiftPM integration to iOS 15.0+.
6. Pass the base bundle id and App Group from Dart, and set the chosen Keychain
   group through `keychainAccessGroup` or Runner's Info.plist.
7. Test on a real device.

When you add the SwiftPM product for the tunnel target, use the package path
that Flutter generated under:

```text
ios/Flutter/ephemeral/Packages/.packages/flutter_vless-<version>
```

Avoid adding `ios/flutter_vless` directly from the Pub cache on old releases;
that can make SwiftPM search for a missing sibling `ios/FlutterFramework`
directory.

## PacketTunnelProvider.swift

Your tunnel target needs a `PacketTunnelProvider.swift` that subclasses
`FlutterVlessPacketTunnelProvider` from the SwiftPM product
`flutter-vless-tunnel-support`. The example wrapper is here:

```text
example/ios/XrayTunnel/PacketTunnelProvider.swift
```

Use the same target membership shape in your app: the provider file belongs to
the `XrayTunnel` target, not the Flutter `Runner` target.

## Common Pitfalls

- signing the app but not the extension
- using the extension bundle id instead of the base app bundle id
- expecting simulator behavior to match a real device

## Keychain profile migration

VPN mode requires Runner and XrayTunnel to share access to the profile's Keychain
item. A **dedicated Keychain access group is optional**. Choose either:

- Reuse the registered App Group enabled on both targets, such as
  `group.com.example.myapp`. No additional `keychain-access-groups` entitlement
  is needed for this option, and the App Group name has no Team ID prefix.
- Use a dedicated group, such as
  `$(AppIdentifierPrefix)com.example.myapp.vpn-secrets`, in the
  `keychain-access-groups` entitlement on both targets. The bundled example
  demonstrates this option.

Pass the chosen group to `initializeVless(keychainAccessGroup: ...)` or set
Runner's `FlutterVlessKeychainAccessGroup` Info.plist string. For a dedicated
group, Dart must receive its fully expanded value; the example uses Xcode's
build-expanded Info.plist value. The plugin does not automatically reuse
`groupIdentifier` when the Keychain setting is omitted. Proxy-only mode does not
require shared Keychain access.

Apple documents App Group reuse in
[Sharing access to keychain items among a collection of apps](https://developer.apple.com/documentation/security/sharing-access-to-keychain-items-among-a-collection-of-apps).

The containing app migrates old profiles when loading/activating them. The VPN
profile stores schema version 2 and an opaque persistent Keychain reference;
the full config is stored with `AfterFirstUnlockThisDeviceOnly` and no iCloud
synchronization. Missing entitlements/items and a device that has not been
unlocked after reboot fail with `VPN_KEYCHAIN_ERROR`, without plaintext fallback.
A new provider rejects an unmigrated legacy profile and asks the user to open
the containing app. No protection is claimed before network settings succeed.

Updates retain the old item while an active provider could use it. Interrupted
updates and failed deletions are reconciled after disconnect and disarming
on-demand. Stop preserves the profile secret; profile removal waits for teardown
and deletes owned items. Changing the shared group requires removing the existing
profile first. Large values are stored whole or rejected; no temporary plaintext
file or truncation is used.

Update **both** the Swift support package and the copied
`PacketTunnelProvider.swift`. Updating only the Dart package cannot replace
source in another application's extension target. Both CocoaPods plugin builds
and the SwiftPM plugin/tunnel-support products include the shared security module.

## Local proxy access and DNS

VPN mode adds its own loopback SOCKS adapter with random native session
credentials. Imported listeners, their authentication and inbound routing tags
are preserved. The private adapter uses an available profile port and a unique
tag; its SOCKS and embedded HTTP handlers both require authentication. HEV and
readiness clients use this adapter, while isolated delay probes create only
their own authenticated HTTP input. Session credentials are never exported.

`mode: VlessMode.localProxy` preserves the explicitly configured local proxy access policy.
An intentional `auth: noauth` proxy can be used by other local applications;
VPN listener-isolation guarantees do not apply. Explicit local accounts are
supported by the configuration model. Standalone delay returns -1 while an
app-process proxy-only runtime is active, so a probe cannot replace it.

The current provider installs virtual system DNS `10.0.85.53`. Its requests pass
through authenticated local SOCKS to the caller's Core DNS configuration. When
the caller has no explicit remote resolver, the protected default uses TCP DNS
through the selected remote proxy, including HTTP/SOCKS servers without UDP
support. Service DNS rules precede application `UDP -> direct` rules. Proxy
endpoint names are resolved before routes are installed; user DNS never falls
back to the system resolver when proxy DNS fails. No public resolver is excluded
from VPN routes. See [Apple readiness and local DNS](../apple-readiness-and-dns.md)
for bounded `tcp+local`, `https+local` and `h2c+local` preparation.

DNS through a plain HTTP/SOCKS server does not encrypt that transport. `CONNECTED`
means the current native packet worker and authenticated local listener are
ready. Check an allowed URL with `getConnectedServerDelay` to measure the remote
network path; private-only profiles need no public connectivity exceptions.
Delay probes validate HTTPS
certificates and hostnames; the iOS 15-compatible socket TLS probe supports TLS 1.2
and returns -1 for a TLS-1.3-only destination rather than bypassing the proxy.
