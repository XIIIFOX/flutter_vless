![flutter_vless 1.1.9+1 — Performance Update](doc/assets/flutter-vless-hero-1.1.9.png)

# flutter_vless — Xray/V2Ray VPN plugin for Flutter
[![Pub Publisher](https://img.shields.io/pub/publisher/flutter_vless)](https://pub.dev/publishers/tfox.dev/packages)
[![Pub Version](https://img.shields.io/pub/v/flutter_vless.svg)](https://pub.dev/packages/flutter_vless)

Build cross-platform VPN and proxy apps for Android, iOS, macOS and Windows with VLESS Reality/XHTTP, VMess, Trojan, Shadowsocks, SOCKS5 and Hysteria2. Import share links, subscriptions, raw Xray JSON, Clash YAML, sing-box JSON and WireGuard profiles.

`flutter_vless` provides a compact Dart API for parsing share links and subscriptions, importing raw Xray JSON, Clash YAML, and sing-box JSON, generating Xray configurations, and running local proxies, system proxies and VPN tunnels through native platform backends. WireGuard profiles are supported through Clash YAML and sing-box JSON imports.

The package is open source and free to use. Platform-specific setup may be required for VPN/tunnel mode. See the [documentation](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/README.md), [platform guides](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/README.md), and [compatibility matrix](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/compatibility.md).


## Official Package

`flutter_vless` is developed and maintained by 13FOX Studio / tfox.dev.

- Official package: [pub.dev/packages/flutter_vless](https://pub.dev/packages/flutter_vless)
- Official publisher: [pub.dev/publishers/tfox.dev](https://pub.dev/publishers/tfox.dev)
- Official repository: [github.com/XIIIFOX/flutter_vless](https://github.com/XIIIFOX/flutter_vless)
- Website: [tfox.dev/flutter-vless](https://tfox.dev/flutter-vless/)
- Listed in the official Xray-core README under Xray Wrapper: [XTLS/Xray-core](https://github.com/XTLS/Xray-core#others-that-support-vless-xtls-reality-xudp-plux)

Redistributions and derived packages must preserve the copyright and MIT
license notices required by the license. See [NOTICE](https://github.com/XIIIFOX/flutter_vless/blob/main/NOTICE) and
[TRADEMARKS.md](https://github.com/XIIIFOX/flutter_vless/blob/main/TRADEMARKS.md).

## Contact & Services

Have a question for 13FOX Studio, need help integrating `flutter_vless`, or want
to discuss a custom Flutter app? Reach us on [Telegram](https://t.me/fast_mano)
or at [13fox.comp@gmail.com](mailto:13fox.comp@gmail.com).

Got your first connection working with `flutter_vless`? Give it a
[like on pub.dev](https://pub.dev/packages/flutter_vless) or a
[star on GitHub](https://github.com/XIIIFOX/flutter_vless) to help other Flutter
developers discover the package.

## At A Glance

| Platform | VPN tunnel | Proxy only | Key setup requirements |
| :--- | :---: | :---: | :--- |
| **[Android](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/android.md)** | ✅ | ✅ | Uses `VpnService`; supports per-app bypass through `blockedApps`. |
| **[iOS](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/ios.md)** | ✅ | ✅ | Requires Network Extension, App Group, and a signed physical device for tunnel testing. |
| **[macOS](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/macos.md)** | ✅ | ✅ | Requires a Packet Tunnel extension, App Group, and application signing. |
| **[Windows](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/windows.md)** | ✅ | ✅ | Requires local runtime/helper files; tunnel mode requires administrator privileges. |

All four platforms support `VlessMode.localProxy` for clients you configure
individually. macOS and Windows also support `VlessMode.systemProxy` for apps
that use the system proxy settings.

| Protocol/profile |  Clash YAML | sing-box JSON | Raw Xray JSON |
|---|---:|---:|---:|
| VLESS Reality/XHTTP | ✅ | ✅ | ✅ |
| VMess | ✅ | ✅ | ✅ |
| Trojan | ✅ | ✅ | ✅ |
| Shadowsocks | ✅ | ✅ | ✅ |
| Hysteria2 | ✅ | ✅ | ✅ |
| WireGuard | ✅ | ✅ | ✅ |

## Key Capabilities

- Android 16KB page size support for modern builds.
- Swift Package Manager support for iOS and macOS integration.
- Android device and emulator runtime binaries delivered through the main Maven runtime AAR.
- Share-link, subscription, raw JSON, Clash YAML, and sing-box import paths.
- Explicit connection modes, native capability discovery and local proxy address lookup.
- Connection status, traffic counters and delay measurements.
- Full-profile VPN routing with caller DNS and IPv4/IPv6 payload support.
- Immutable Xray profiles, typed routing and balancers, and exact JSON edits for Core fields.
- Typed [notification, quick access, reconnect, protection and diagnostics options](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/options-and-system-controls.md).

## Recommended Reading

1. New user setup: [Getting Started](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/getting-started.md)
2. Platform setup: [Platform Guides](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/README.md)
3. Public API contract: [API Contract](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/api.md)
4. Practical scenarios: [Examples](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/examples.md)
5. Config formats and advanced editing: [Configuration Guide](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/configuration.md)
6. Compatibility and limits: [Compatibility](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/compatibility.md)
7. Security and runtime boundaries: [Security](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/security.md)
8. If something fails: [Troubleshooting](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/troubleshooting.md)

## Try The Example First

The example app is the quickest way to verify platform setup before copying the
plugin into your own project.

If you downloaded a source archive, rename the top-level folder to
`flutter_vless` before running the bundled example. Flutter's SwiftPM
integration derives the root plugin package identity from the path dependency
directory name.

```bash
cd example
flutter pub get
flutter run -d android
# Or select your iOS device or Windows target.
```

iOS needs a signed real device for VPN mode. macOS needs SwiftPM metadata
prepared for macOS 13.0 and a valid Apple Team on `Runner` and `XrayTunnel`.
On Intel and Apple Silicon, the macOS Example uses Xray `26.12.22-r1` and
the bundled HEV 2.15.0 packet worker with UDP recovery.
On Windows x64, `flutter run -d windows` and `flutter build windows` in
`example/` automatically install and bundle the pinned Core and VPN helpers.
The first build needs internet access to download them.

For iOS or macOS, prepare SwiftPM metadata on macOS with
`../tool/prepare_apple_swiftpm.sh`. For macOS, open
`example/macos/Runner.xcworkspace`, select your Apple Team on both macOS targets
if signing is not already valid, then run:

```bash
flutter run -d macos
```

If Xcode is already open after running the prepare script, close it and reopen
the workspace.

## Installation

Add the dependency to `pubspec.yaml`:

```yaml
dependencies:
  flutter_vless: ^1.1.9+1
```

Then run `flutter pub get`.

From your Flutter app, prepare the platform and connection mode you need:

```bash
dart run flutter_vless:setup --platform macos --proxy
dart run flutter_vless:doctor --platform macos --proxy
```

For VPN mode or setup on Android, iOS, and Windows, see the
[project setup guide](doc/project-setup.md).

## Quick Start

Follow the [flutter_vless 1.1.9+1 online guide](https://tfox.dev/flutter-vless/docs/)
to run the bundled example in VPN or proxy-only mode on Android, iOS, macOS, or
Windows.

```dart
import 'package:flutter/foundation.dart';
import 'package:flutter_vless/flutter_vless.dart';

final flutterVless = FlutterVless(
  onStatusChanged: (status) {
    debugPrint(
      'status=${status.state} connection=${status.connectionState.name} '
      'duration=${status.duration}s',
    );
  },
);

Future<void> connect(String shareLink) async {
  final parsed = FlutterVless.parse(shareLink);
  final config = parsed.getFullConfiguration();

  await flutterVless.initializeVless(
    providerBundleIdentifier: 'com.example.myapp',
    groupIdentifier: 'group.com.example.myapp',
  );

  if (await flutterVless.requestPermission()) {
    await flutterVless.startVless(
      remark: parsed.remark,
      config: config,
    );
  }
}
```

### Choose a connection mode

The default is `VlessMode.vpn`. For an embedded browser or another client with
its own proxy configuration, start a local proxy after initialization.

```dart
final capabilities = await flutterVless.getCapabilities();
if (capabilities.supportedModes.contains(VlessMode.localProxy)) {
  await flutterVless.startVless(
    remark: parsed.remark,
    config: parsed.getFullConfiguration(),
    mode: VlessMode.localProxy,
  );
}
```

After `CONNECTED`, call `await flutterVless.getLocalProxy()` and configure the
client with the returned `host`, `port` and `protocol`. Local mode leaves OS
proxy settings unchanged. On macOS and Windows, `VlessMode.systemProxy` also
sets the OS proxy for applications that honor it. Both proxy modes skip VPN
permission and leave traffic outside the proxy uncaptured. Stop the current
session before switching modes.

The deprecated `proxyOnly: true` keeps the original behavior of local proxy on
Android and iOS, system proxy on macOS and Windows. See the [API guide](doc/api.md#connection-modes)
for migration and listener selection.

`startVless()` and `getServerDelay()` validate that the provided config is a
well-formed Xray JSON object before the native layer sees it.

Got your first connection working with `flutter_vless`? Give it a
[like on pub.dev](https://pub.dev/packages/flutter_vless) or a
[star on GitHub](https://github.com/XIIIFOX/flutter_vless) to help other Flutter
developers discover the package.

## Supported Inputs

`FlutterVless.parse()` and `FlutterVless.parseMany()` support:

- `vmess://`
- `vless://`
- `trojan://`
- `ss://`
- `socks://`
- `hysteria2://`
- `hy2://`
- raw Xray JSON
- base64 subscription payloads
- Clash YAML
- sing-box JSON

Clash YAML and sing-box JSON imports also cover supported Xray profile objects
such as WireGuard and Hysteria2.

Use `parse()` for a single share link or a raw config, and `parseMany()` when you want to keep every supported profile from a subscription payload.

## Advanced Usage

Use `XrayProfile.build()` to compose proxy nodes, balancers and ordered
routing rules. Use `XrayProfile.fromJson()` to import a full JSON or JSONC
profile, and `edit()` to create an independent copy. `CorePath` and the draft's
`setRaw()` and `removeRaw()` methods edit Xray fields by exact JSON path.
Pass `profile.toCoreJson()` to `startVless()`.
See the [profile contract](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/xray-profile-api-design.md)
and [profile examples](https://github.com/XIIIFOX/flutter_vless/blob/main/example/xray_profile/README.md).

Read the [configuration guide](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/configuration.md)
for how native startup prepares the resulting profile.

## Example App

The bundled app demonstrates clipboard import, routing edits, a mode picker,
local proxy details and status tracking. Its balancer entry point accepts multiple share
links or an HTTPS subscription and uses the same connection controls.

- [Run the Example app](https://github.com/XIIIFOX/flutter_vless/blob/main/example/README.md)
- [Run the balancer Example](https://github.com/XIIIFOX/flutter_vless/blob/main/example/xray_profile/README.md#run-the-balancer-in-example)

## Platform Setup

- [Android](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/android.md)
- [iOS](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/ios.md)
- [macOS](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/macos.md)
- [Windows](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/windows.md)

## Package Docs

- [Docs index](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/README.md)
- [Getting Started](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/getting-started.md)
- [API Contract](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/api.md)
- [Examples](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/examples.md)
- [Configuration Guide](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/configuration.md)
- [Compatibility](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/compatibility.md)
- [Security](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/security.md)
- [Architecture Notes](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/architecture.md)
- [Troubleshooting](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/troubleshooting.md)
- [Release history](https://github.com/XIIIFOX/flutter_vless/blob/main/CHANGELOG.md)

## Contributing

Read [CONTRIBUTING.md](https://github.com/XIIIFOX/flutter_vless/blob/main/CONTRIBUTING.md) before opening a pull request.

## Authorship And Trademarks

`flutter_vless` is maintained by 13FOX Studio / tfox.dev. See
[AUTHORS](https://github.com/XIIIFOX/flutter_vless/blob/main/AUTHORS), [NOTICE](https://github.com/XIIIFOX/flutter_vless/blob/main/NOTICE), and [TRADEMARKS.md](https://github.com/XIIIFOX/flutter_vless/blob/main/TRADEMARKS.md) for
attribution and brand-use notes.

## License

[MIT License](https://github.com/XIIIFOX/flutter_vless/blob/main/LICENSE)
