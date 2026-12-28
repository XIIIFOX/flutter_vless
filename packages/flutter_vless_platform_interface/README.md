# flutter_vless_platform_interface

A common platform interface for the [`flutter_vless`](https://pub.dev/packages/flutter_vless) plugin.

This package defines the platform interface used by the Android, macOS, and Windows implementations and the iOS implementation in the main package.

## Usage

This package is not intended to be used directly by end-users. Instead, use the main [`flutter_vless`](https://pub.dev/packages/flutter_vless) package.

## Connection modes

Pass the optional `VlessMode? mode` through both startup methods if you
override them. Native implementations advertise `supportedModes` using enum
names. Without that field the shared adapter rejects explicit proxy modes
before starting. The legacy `proxy_only` wire flag stays available for old
callers. A backend can implement `getLocalProxy` by returning a map with
`host`, `port` and `protocol` from its active proxy listener, or null.

## Platform Implementations

- Android: [`flutter_vless_android`](https://pub.dev/packages/flutter_vless_android)
- iOS: Implemented directly in the main package.
- macOS: [`flutter_vless_macos`](https://pub.dev/packages/flutter_vless_macos)
- Windows: [`flutter_vless_windows`](https://pub.dev/packages/flutter_vless_windows)
