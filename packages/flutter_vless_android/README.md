# flutter_vless_android

The Android implementation of the [`flutter_vless`](https://pub.dev/packages/flutter_vless) plugin.
Use this package through the main `flutter_vless` dependency.

## Runtime

Native libraries and geodata resolve through the pinned Maven AAR
`dev.tfox.fluttervless:xray-android:26.11.9-protect3`, keeping the Dart package
small while providing the complete runtime in the Android app.

The plugin registers a [fixed GitHub revision](https://raw.githubusercontent.com/XIIIFOX/flutter_vless/f5c5004a7f947434e377aa93d79ad2874ede03c2/dev/tfox/fluttervless/xray-android/26.11.9-protect3/xray-android-26.11.9-protect3.pom) for this
version only. Central blocked publication because of the monthly release
size limit. Allow HTTPS access to `raw.githubusercontent.com` for builds.
See the [repository and checksum instructions](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/android.md#android-runtime-repository)
if your app manages repositories in settings.

## Emulator Support

The runtime includes `armeabi-v7a`, `arm64-v8a`, `x86` and `x86_64`, with 16 KiB
page alignment for both device and emulator builds.

See the [Android platform guide](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/platform/android.md)
for VPN permission, packaging and system-control setup.
