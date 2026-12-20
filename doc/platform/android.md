# Android

Android supports both VPN mode and proxy-only mode.

## Quick Run The Example

Use the example app when you want to confirm that the native Android pieces are
working before wiring the plugin into your own app.

```bash
cd example
flutter pub get
flutter run -d android
```

The Android runtime AAR includes both device and emulator ABIs, so the example
can run on Android devices and emulators with the main Android dependency.

## What You Need

Run `dart run flutter_vless:setup --platform android --vpn` to prepare a
standard Flutter app. Use `--proxy` for proxy-only mode. See
[Project setup](../project-setup.md#android) for the verification command.

- Flutter package dependency
- Android project configured for the plugin
- `minSdkVersion` of at least 23
- Gradle native-library extraction enabled when required by your packaging setup
- Access to `raw.githubusercontent.com` for the pinned runtime and the usual Google and Maven Central repositories for other dependencies

## Native Library Packaging

Use the Android Gradle plugin packaging DSL for native-library extraction.
Do not configure this directly in `AndroidManifest.xml`.

Kotlin DSL:

```kotlin
android {
    packaging {
        jniLibs {
            useLegacyPackaging = true
        }
    }
}
```

Groovy DSL:

```groovy
android {
    packaging {
        jniLibs {
            useLegacyPackaging = true
        }
    }
}
```

The bundled example uses this setting in:

```text
example/android/app/build.gradle.kts
```

## Gradle Settings

Make sure your app target can run the plugin:

```kotlin
android {
    defaultConfig {
        minSdk = 23
        targetSdk = flutter.targetSdkVersion
    }
}
```

If your app already uses Flutter's generated values, check what
`flutter.minSdkVersion` resolves to before relying on it.

## Runtime AAR

### Android runtime repository

The plugin resolves one signed AAR from a fixed Maven repository.

```text
dev.tfox.fluttervless:xray-android:26.11.9-protect3
```

The [repository](https://raw.githubusercontent.com/XIIIFOX/flutter_vless/f5c5004a7f947434e377aa93d79ad2874ede03c2/dev/tfox/fluttervless/xray-android/26.11.9-protect3/xray-android-26.11.9-protect3.pom) uses a fixed Git commit. Maven Central
blocked publication of this version because the organization reached its
monthly release size limit. The plugin registers the repository only for
this group, artifact and version. The ordinary Example needs no repository
or version override. The AAR includes Xray, tun2socks and both GeoDAT
files for the four supported ABIs.

If the host selects `RepositoriesMode.PREFER_SETTINGS`, add this block
inside `dependencyResolutionManagement.repositories` in
`android/settings.gradle.kts`. Keep the existing Google, Flutter and
Maven Central repositories for other packages.

```kotlin
exclusiveContent {
    forRepository {
        maven {
            name = "FlutterVlessSignedRuntime"
            url = uri("https://raw.githubusercontent.com/XIIIFOX/flutter_vless/f5c5004a7f947434e377aa93d79ad2874ede03c2/")
            metadataSources {
                mavenPom()
                ignoreGradleMetadataRedirection()
            }
        }
    }
    filter {
        includeVersion("dev.tfox.fluttervless", "xray-android", "26.11.9-protect3")
    }
}
```

For strict verification, merge the `dev.tfox.fluttervless` component from
[the Example metadata](../../example/android/gradle/verification-metadata.xml)
into your app's `android/gradle/verification-metadata.xml`. Keep your
existing trust policy for other dependencies. The plugin cannot install
root-level verification settings for a consuming app.

The release workflow builds Xray from pinned source and packages it with the
tun2socks binaries and geodata from `android_runtime/xray_android/src/main`.
The Android wrapper consumes the published AAR. Its Pub.dev package excludes
the native libraries and geodata.

For quick reconnects on recently closed TCP ports, use the matching
wrapper and runtime together. The Android service sets mode 0600 on its
private SOCKS configuration before handing the VPN descriptor to the
forwarder. The new worker rejects an overly permissive configuration.

Runtime maintainers can follow the [Maven release guide](../release/android-runtime-maven-central.md).

## Runtime Notes

- `blockedApps` is supported on Android.
- `requestPermission()` is relevant for VPN mode.
- `proxyOnly: true` starts the local proxy path without installing the VPN route.

## Suggested Setup Flow

1. Run the example on a device or emulator.
2. Add the dependency to your own app.
3. Enable Gradle native-library extraction with `useLegacyPackaging = true` when your app packaging requires extracted native executables.
4. Set `minSdk` to 23 or newer.
5. Initialize the plugin and start proxy-only mode or VPN mode.

## Common Pitfalls

- Using too low a `minSdkVersion`
- Forgetting the Gradle native-library extraction setting when needed
- Copying iOS or macOS tunnel steps into an Android project

## Session protection and local proxy access

The VPN service owns its session, native credentials and workers. Internal Xray,
tun2socks, FD transfer or connectivity failures retain an already established
TUN and report `CONNECTING`; retries use capped backoff. A replacement config is
validated before switching workers. Late callbacks from earlier workers cannot
own the current session. `CONNECTED` requires an authenticated data request and
the captured packet path; process existence and upload counters are insufficient.

Explicit stop disarms library restoration and frees the session. A system start
with no app command restores only the authorized profile encrypted with an
Android Keystore key in the app's no-backup directory. Missing data or lost keys
produce a safe diagnostic failure. Killing the entire service loses its old FD:
continuous blocking across process death requires Android's **Always-on VPN**
with **Block connections without VPN**. The library cannot disable administrator
or user OS policy. Permission revocation terminates the session.

VPN sessions add a private loopback SOCKS adapter with fresh native credentials.
Imported listeners, their authentication, sniffing and inbound routing tags remain
intact. Private SOCKS and StatsService ports/tags avoid collisions with profile
listeners, including numeric ranges. StatsService remains on loopback.
Connected delay executes in the owning service process; no global Java
Authenticator or shared plaintext password is used. Xray and tun2socks configs
are private no-backup session files; argv contains only config paths.

Proxy-only mode retains its separately configured authentication/noauth behavior
and has no system VPN isolation promise. The plugin does not exclude its own UID
from the VPN. User-requested `blockedApps` and Xray `direct` rules remain supported.

## Explicit DNS policy

Default `AndroidDnsPolicy.config` retains the supplied root DNS settings. The
VPN advertises `10.0.85.53`; its private adapter sends A queries to Core's DNS
client, including caller hosts, per-domain servers and tags. Missing/localhost
DNS uses the existing physical-Network resolver protection. Both A and AAAA
queries retain the caller's query strategy: `UseIPv4` intentionally produces
AAAA NODATA. Other record types are refused by the managed system resolver.
Compatible FakeDNS pools are preserved and restored on the managed input;
conflicting pools/private addresses fail preparation. Proxy-only operation does
not install this bridge. IPv6 payload capture is enabled, while IPv6-only
underlay, NAT64 and handover need separate network qualification.

Choose an intentional proxy DNS override explicitly:

```dart
await flutterVless.startVless(
  remark: parsed.remark,
  config: parsed.getFullConfiguration(),
  androidDnsPolicy: AndroidDnsPolicy.proxy,
  // Optional when several proxy outbounds are present:
  androidDnsProxyOutboundTag: 'proxy',
);
```

The explicit proxy mode advertises `10.0.85.53` as system DNS and forwards its queries
over TCP through the selected proxy. A suitable `proxy` tag or a unique supported
outbound is selected; ambiguity and reserved-tag/virtual-address conflicts fail
before changing a working session. Service DNS rules precede user `UDP -> direct`
rules while other direct routing is preserved. Physical-network bootstrap resolves
only the remote transport endpoints; it is not a fallback for user queries.

This policy protects the virtual system resolver. It does not override intentional
direct rules to other DNS/DoH destinations or encrypt a plaintext remote proxy
transport. Unsupported/older native backends reject the explicit option.

Use root Gradle dependency verification as described in
[the runtime release guide](../release/android-runtime-maven-central.md).
Published library metadata alone does not enable verification in consuming apps.

### Cold-start readiness

Completion of `startVless` confirms acceptance of the request. Wait for
`CONNECTED`, which follows SOCKS authorization, TUN descriptor transfer, and a
real forwarding check through the TUN. A VPN network appearing in
ConnectivityManager does not establish readiness: initial traffic may still use
the previous physical route during startup. Blocking before the VPN starts and
after the entire service dies requires Android's always-on/lockdown policy.
An established TUN is retained during internal worker recovery.
