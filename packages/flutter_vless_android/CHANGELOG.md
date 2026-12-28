## 1.1.9+1

* Show how to check for Quick Settings tile support before offering the system dialog.
* Keep the signed Android runtime at `26.12.22-protect1`.

## 1.1.9

* Migrate the plugin to Android Gradle Plugin 9 built-in Kotlin and JVM 17. Flutter 3.44 or later supplies compatibility for apps that disable built-in Kotlin.
* Preserve the supplied VLESS settings when starting the Android worker. Flat profiles no longer gain a duplicate `vnext` entry that breaks newer Xray versions.
* Resolve the signed `26.12.22-protect1` AAR from GitHub Releases. Verify its SHA-256 and include TCP port reuse recovery on all four ABIs.
* Create the worker configuration with owner-only permissions before writing credentials.
* Recover an unresponsive VPN worker while keeping traffic protected and keep socket protection responsive during DNS lookups.

## 1.1.8

* Pin the Xray-core `26.11.9-protect1` Maven runtime.
* Inspect Core capabilities and validate a profile without starting or replacing the VPN. Keep validation files independent of abandoned session cleanup.
* Expose opt-in, session-local balancer selection diagnostics with a compatible Core.
* Support project configuration through the main package's `setup` and `doctor` commands, including checks for the minimum SDK and native library extraction.

## 1.1.7+1

* Use the pinned Maven runtime `26.10.31-protect2` for all four device/emulator ABIs with 16 KiB alignment.
* Add Quick Tile, notification options, capability discovery, bounded reconnect and Android Always-on/lockdown handling.
* Preserve full profiles, caller DNS/routing, IPv6 payload, imported APIs and explicitly disabled statistics; restore missing private counter defaults.
* Add per-session VPN routing, preparation reports and separate data/certificate roots.
* Fix first-install GeoDAT preparation and retain caller datasets through managed updates and recovery.
* Cancel obsolete starts/actions and bound native I/O and managed-service cleanup, including rejected XHTTP startup.

## 1.1.7

* Update the runtime to `dev.tfox.fluttervless:xray-android:26.10.17-protect1`, based on Xray-core `v26.10.17` (upstream pre-release).
* Rebuild armeabi-v7a, arm64-v8a, x86 and x86_64 binaries with 16 KiB page alignment.
* Adapt the socket-protection overlay to upstream dialer changes, preserving protected DNS, fallback sockets and failure propagation.

## 1.1.6

* In protected proxy DNS mode, return AAAA NODATA to match the VPN service's IPv6 blocking. Preserve proxy transport endpoint resolution and IPv4 DNS relay.

* Chain protected DNS with `streamSettings.sockopt.dialerProxy`, replacing the `proxySettings` field removed in Xray-core v26.9.9.

* Show the VPN Diagnostics button in the Android example, including release builds.

* Check readiness through an owned local packet path independent of public-site routing, avoid FakeDNS probe collisions, and restore opening the app from its VPN notification.

* Authenticate service-owned local SOCKS, avoid an unsolicited HTTP listener, and measure delay in the owning process.
* Preserve TUN on worker failures; coordinate bounded recovery and encrypted authorized-profile restoration.
* Add explicit proxy DNS policy, safe diagnostic events and native artifact verification examples.

* Updated the Android runtime dependency to `dev.tfox.fluttervless:xray-android:26.9.9-protect1`.
* Rebuilt Android `libxray.so` binaries for `armeabi-v7a`, `arm64-v8a`, `x86`, and `x86_64` against Xray-core `v26.9.9`.
* Added bounded, cross-process Xray/tun2socks diagnostics through
  `getProviderDebugSnapshot`.

* Kept host-application traffic inside the VPN and protected only runtime
  transport/bootstrap sockets through the native descriptor bridge. Explicitly
  blocked applications retain their bypass behavior.
* Required socket protection failures reject runtime startup or socket use.

## 1.1.5

* Updated the Android runtime dependency to `dev.tfox.fluttervless:xray-android:26.7.11`.
* Rebuilt Android `libxray.so` binaries for `armeabi-v7a`, `arm64-v8a`, `x86`, and `x86_64` against Xray-core `v26.7.11`.
* Fixed Android VPN app routing: all configured blocked apps are now applied to `VpnService.Builder` as disallowed applications and bypass the Xray VPN tunnel.

## 1.1.4

* Updated the Android runtime dependency to `dev.tfox.fluttervless:xray-android:26.6.27.1`.
* Rebuilt Android `libxray.so` binaries for `armeabi-v7a`, `arm64-v8a`, `x86`, and `x86_64` against Xray-core `v26.6.27`.

## 1.1.3

* Updated the Android runtime dependency to `dev.tfox.fluttervless:xray-android:26.6.22`.
* Rebuilt Android `libxray.so` binaries for `armeabi-v7a`, `arm64-v8a`, `x86`, and `x86_64` against Xray-core `v26.6.22`.

## 1.1.2

* Clarified that Android device and emulator runtime binaries are delivered through the main Maven `xray-android` AAR.
* Kept the Android runtime dependency on `dev.tfox.fluttervless:xray-android:26.6.1.1`.

## 1.1.1

* Updated the Android device runtime `libxray.so` binaries to Xray-core `v26.6.1`.
* Kept Android 15+ 16KB page-size linker alignment for the rebuilt ARM binaries.
* Moved Android runtime binaries and geodata into the Maven `dev.tfox.fluttervless:xray-android:26.6.1.1` AAR dependency.
* Included device and emulator ABIs (`armeabi-v7a`, `arm64-v8a`, `x86`, `x86_64`) in the main Maven runtime AAR.
* Removed raw device `jniLibs` and geodata files from the Pub.dev wrapper package; the wrapper now resolves the runtime from Maven Central.

## 1.1.0

* Replaced Android Dart boilerplate with the shared `VlessMethodChannelAdapter`.
* Removed template `getPlatformVersion` scaffold files.
* Moved `flutter_lints` to `dev_dependencies`.
* Removed publish-time dependency overrides from `pubspec.yaml`.

## 1.0.2

* XRay version up

## 1.0.1

*   XRay version up

## 1.0.0

*   Initial release of the Android implementation for `flutter_vless`.
*   Supports VLESS/VMESS protocols using Xray core.
*   Implements `VlessPlatform` interface.
