# Getting Started

This guide is for developers who want to add `flutter_vless` to an app and get a working connection with the smallest possible amount of setup.

## Quick Run From The Example

The fastest way to verify your environment is to run the bundled example app
first, then copy the same setup shape into your project.

If you downloaded a source archive, rename the top-level folder to
`flutter_vless` before running the bundled example. Flutter's SwiftPM
integration derives the root plugin package identity from the path dependency
directory name.

```bash
cd example
flutter pub get
```

For iOS or macOS, prepare the generated SwiftPM package metadata before opening
Xcode if package resolution looks stale:

```bash
../tool/prepare_apple_swiftpm.sh
```

Then run the target you care about:

```bash
flutter run -d android
flutter run -d ios
flutter run -d windows
```

iOS VPN mode requires a signed build on a physical device. On macOS, configure
the Packet Tunnel and select a valid Apple Team for both targets before
running `flutter run -d macos`. On Windows x64 the first Example build downloads
and verifies the managed runtime and VPN helpers. For a custom runtime, follow
the [Windows Example setup guide](../example/windows/README.md).

## 1. Add The Dependency

Add the dependency to your `pubspec.yaml` and run `flutter pub get`:

```yaml
dependencies:
  flutter_vless: ^1.1.9+1
```

Prepare the platform and connection mode your app uses:

```bash
dart run flutter_vless:setup --platform macos --proxy
dart run flutter_vless:doctor --platform macos --proxy
```

Use `--vpn` for VPN support and `--platform android`, `--platform windows`,
or `--platform ios` for other targets. See [Project setup](project-setup.md)
for signing, Windows runtime packaging, and previewing changes.

## 2. Complete Platform Setup

Read the platform-specific guide that matches your target:

- [Android](platform/android.md)
- [iOS](platform/ios.md)
- [macOS](platform/macos.md)
- [Windows](platform/windows.md)

For version requirements, native binaries, and known platform limits, read
[Compatibility](compatibility.md).

## 3. Initialize The Plugin

The snippet below assumes these imports:

```dart
import 'package:flutter/foundation.dart';
import 'package:flutter_vless/flutter_vless.dart';
```

```dart
final flutterVless = FlutterVless(
  onStatusChanged: (status) {
    debugPrint(
      'state=${status.state} connection=${status.connectionState.name} '
      'download=${status.download}',
    );
  },
);

await flutterVless.initializeVless(
  providerBundleIdentifier: 'com.example.myapp',
  groupIdentifier: 'group.com.example.myapp',
);
```

## 4. Import A Share Link Or Subscription

```dart
final parsed = FlutterVless.parse(shareLink);
final config = parsed.getFullConfiguration();
```

Use `FlutterVless.parseMany(subscriptionText)` when you want every supported profile from a subscription payload.

## 5. Start The Connection

```dart
if (await flutterVless.requestPermission()) {
  await flutterVless.startVless(
    remark: parsed.remark,
    config: config,
  );
}
```

For a [local proxy](examples.md#1-start-a-local-proxy), skip VPN permission
and pass `mode: VlessMode.localProxy`. After `CONNECTED`, configure your client
with the result of `getLocalProxy()`. On macOS and Windows, the optional
`VlessMode.systemProxy` also changes the OS proxy preferences.

## 6. Stop The Connection

```dart
await flutterVless.stopVless();
```

## Connection flow

1. Parse user input into a `FlutterVlessURL`.
2. Turn that into a JSON Xray config.
3. Initialize the platform implementation.
4. Start proxy-only mode or VPN/tunnel mode.
5. Read status updates and delay metrics from the platform channel.

Next reads:

- [API Contract](api.md)
- [Examples](examples.md)
- [Security And Runtime Boundaries](security.md)
