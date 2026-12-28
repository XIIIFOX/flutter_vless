# macOS

macOS supports all three [connection modes](../api.md#connection-modes).
`VlessMode.vpn` uses a Packet Tunnel Network Extension. Both proxy modes run
Xray in the app process and expose the primary SOCKS or HTTP endpoint through
`getLocalProxy()`. `VlessMode.localProxy` leaves network preferences unchanged.
`VlessMode.systemProxy` and legacy `proxyOnly: true` configure macOS proxy
preferences and may require authorization. Apps can ignore these preferences.

## VPN protection

Packet Tunnel traffic protection is mandatory. It retains capture and virtual DNS
while native workers recover; `CONNECTED` also requires the provider's forwarding
readiness. Explicit stop disables on-demand recovery before stopping the tunnel.

VPN mode preserves imported listeners and adds its own loopback SOCKS adapter
with a free profile port and unique tag. The plugin provides private session credentials
and preserves imported management APIs, services and caller statistics policy.
IPv4 and IPv6 payloads are captured and delegated to caller routing. System
A/AAAA queries use caller Core DNS; the native missing/localhost default uses
TCP DNS through the selected proxy without a system-resolver fallback for failed
remote queries. Domain-based direct rules remain supported, and IPv4
`bypassSubnets` become direct rules inside Xray below managed DNS rules.
Stop the current VPN before replacing its configuration.

Profiles are stored using Keychain persistent references. The app and extension
must share a registered `group.` App Group or the same dedicated Keychain access
group. An optional `keychainAccessGroup` initialization value selects the latter;
both targets must have the corresponding entitlement. Legacy plaintext profiles
are migrated when loaded.

Update the plugin and the Packet Tunnel support product together. Runtime
revision `xray-macos-v26.12.22-r1` supplies the private startup and asset
location bridges and closes listeners after invalid server `h2Params`.
SwiftPM first looks for `macos/flutter_vless_macos/XRay.xcframework`
inside the plugin, then `macos/XRay.xcframework`. The second path holds
a verified copy of the release. Clear any stale copy at the first path.
If neither exists, SwiftPM downloads the same universal archive from
GitHub Releases and verifies its SHA-256 checksum. With this SDK both the app and the
extension call the desktop Go memory policy directly. The soft limit adjusts
between 192 and 384 MiB according to the retained heap. Process RSS can exceed it.

SwiftPM selects the universal HEV 2.15.0 archive bundled with the plugin on
Intel and Apple Silicon. It combines the [r2 session changes](../release/hev-macos-v2.15.0-r2.md)
with bounded UDP recovery. The extension checks the worker's recovery
and 4000-byte MTU capabilities before starting. Leave
`FLUTTER_VLESS_MACOS_HARDENED_HEV` unset for this default. A value of `0`
selects the legacy kit and `1` requires a local candidate build.

After updating an existing checkout, rebuild both targets. Remove any old
SDK or HEV overrides you set for experiments. Xcode may cache a SwiftPM
manifest after a local framework changes in place. Reset its package caches
and rebuild if it still selects the older SDK. An installed, running extension
keeps the old binary until the updated app starts a new session.

For a CocoaPods plugin build, place the checksum-verified framework in
`macos/XRay.xcframework` inside the installed `flutter_vless_macos` package
before building. Flutter integrates the pod as a local `:path` dependency,
for which CocoaPods skips `prepare_command`. See the
[macOS SDK archive and checksum](../release/xray-macos-v26.12.22-r1.md).

## Quick Run The Example

Use the example app first if you want to verify that Xcode signing, the Packet
Tunnel target, and the Swift package products are wired correctly.

```bash
cd example
flutter pub get
../tool/prepare_apple_swiftpm.sh
open macos/Runner.xcworkspace
```

Open `Runner.xcworkspace`, not `Runner.xcodeproj`. Set your Apple Team on both
macOS targets, then run from Xcode or:

```bash
flutter run -d macos
```

## What You Need

- macOS 13 or newer
- a Packet Tunnel extension target
- App Groups enabled
- the setup command from the package

## Proxy-Only Setup

If you only need proxy-only mode in your own app, run this once from the Flutter
app root after `flutter pub get`:

```bash
dart run flutter_vless:setup --platform macos --proxy
```

This sets the minimum deployment version to macOS 13, where needed, and
enables sandbox networking for Runner. Flutter generates SwiftPM metadata
during the build. The command needs no Apple signing data or Xcode invocation.

## Recommended Setup Command

For Packet Tunnel VPN mode in your own app, run the full setup command from
your Flutter app root:

```bash
dart run flutter_vless:setup --platform macos --vpn \
  --bundle-id com.example.myapp \
  --group-id group.com.example.myapp \
  --team-id ABCDE12345
```

## Bundle Id Convention

Pass the base app bundle id to `initializeVless()`:

```dart
await flutterVless.initializeVless(
  providerBundleIdentifier: 'com.example.myapp',
  groupIdentifier: 'group.com.example.myapp',
);
```

## What To Read Next

- [macos_packet_tunnel_architecture.md](../macos_packet_tunnel_architecture.md)

That note explains the routing, DNS, and packet-tunnel invariants that matter when you touch the macOS backend.

## Runtime Notes

- proxy-only mode and tunnel mode are different code paths
- the packet tunnel is more sensitive to DNS and route configuration than a normal proxy-only start
- the provider captures IPv4 and IPv6, publishes virtual DNS `10.0.85.53`, and excludes only prepared transport endpoint addresses
- provider readiness combines the current HEV worker state with authentication to the managed local SOCKS listener; check an allowed URL separately for remote reachability
- routed DoH retains caller hosts and domain policy; bounded `tcp+local`, `https+local` and `h2c+local` use closed, interface-bound branches described in [Apple DNS](../apple-readiness-and-dns.md)
- validate IPv6-only/NAT64/handover and system-VPN behavior on the target network; compilation and controlled Actions fixtures do not establish those paths
- use the architecture note before changing packet tunnel logic

## PacketTunnelProvider.swift

The example's macOS tunnel target uses a thin provider wrapper:

```text
example/macos/XrayTunnel/PacketTunnelProvider.swift
```

The shared implementation lives in the package support target. That keeps app
projects from copying the full provider manually.

## Common Pitfalls

- mixing up the base bundle id and the extension bundle id
- changing routing without checking DNS reachability
- assuming proxy-only delay results prove packet-tunnel health
