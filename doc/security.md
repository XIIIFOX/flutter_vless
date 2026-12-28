# Security And Runtime Boundaries

`flutter_vless` starts local Xray-backed proxy or VPN/tunnel runtimes from a
Flutter app. This page documents what the package does locally and what remains
the app developer's responsibility.

## What The Package Does

- Parses supported proxy links, subscriptions, Clash YAML, sing-box JSON, and
  raw Xray JSON into Xray-compatible configuration.
- Starts local Xray-backed proxy-only or tunnel mode through native platform
  code.
- Requests platform permissions needed for VPN/tunnel mode.
- Emits runtime status, byte counters, and delay measurements through Dart.
- Cleans up platform runtime state where the backend controls it, such as local
  Xray processes, foreground services, tunnel state, or system proxy settings.

## Native Binaries

The package relies on native Xray artifacts.

Platform notes:

- Android device runtimes are packaged in the Maven Central `dev.tfox.fluttervless:xray-android` AAR.
- iOS and macOS use Xray framework artifacts through CocoaPods/Swift Package
  integration.
- Windows expects a local `xray.exe`; the plugin does not download it at
  runtime.

Treat native binary updates as release-sensitive work. Keep checksums, release
tags, and platform package versions aligned.

## User And Server Responsibility

The app or end user is responsible for the proxy server configuration being
legal, trusted, and operational.

The package can validate that a config is structurally usable as Xray JSON. It
cannot prove that:

- the remote server is trustworthy
- the subscription source is safe
- the server owner permits the intended usage
- the config is legal in the user's jurisdiction
- the network path is private against every attacker model

Do not treat successful startup as a security audit of the server.

## Permissions

VPN/tunnel mode may request sensitive operating-system permissions:

- Android VPN service and notification-related permission flows.
- iOS/macOS Network Extension profile and App Group access.
- Windows system proxy or routing changes, depending on mode.

Both proxy modes run without VPN capture. `localProxy` leaves OS proxy
settings alone. `systemProxy` and the deprecated `proxyOnly: true` on macOS
and Windows change proxy settings for applications that use them. A local
listener can be accessed by other apps if its authentication policy permits it.

## Config Handling

`startVless()` and `getServerDelay()` validate config structure before sending
the JSON to native code. This catches malformed JSON and missing outbound
sections early, but it is not a full semantic validator for every Xray protocol
combination.

Recommended app behavior:

- show the imported profile name and server host before connecting
- handle `ArgumentError` from invalid configs
- let users remove imported subscriptions and profiles
- avoid logging full configs when they contain credentials, UUIDs, keys, or
  server addresses

## Logging

The iOS runtime uses structured, bounded diagnostics instead of forwarding raw
Xray logs. Imported log destinations, credentials, endpoint values, and arbitrary
native error text are omitted from the provider snapshot. HEV retains bounded
error-level file logging. This policy also covers iOS proxy-only and delay probes.

Android also uses safe fixed events, native output draining, private no-backup
config files and versioned diagnostic migration. Current macOS collectors map
runtime callbacks to a closed safe vocabulary; Windows drains raw child output
and records fixed native events. Snapshot collection is bounded and configurable
through `DiagnosticsOptions`. Application-owned logs and older backend versions
have their own contracts; review support attachments before sharing them.

For support flows, prefer redacting:

- UUIDs
- passwords
- private keys
- subscription URLs
- server hostnames or IPs when the user asks for privacy

## Android Readiness

VPN readiness checks an owned local response through authenticated SOCKS and,
unless explicitly excluded, the host application's captured TUN path. User rules
that block an Internet health-check site therefore do not force recovery.
The internal probe uses an IPv4 address outside FakeDNS pools. Configurations
covering every usable IPv4 address with FakeDNS are rejected before replacing
the current session.

## iOS Traffic Protection

The example Packet Tunnel provider requires traffic protection
for VPN sessions. The saved profile enables `includeAllNetworks` and applies the
configured On Demand policy after successful preflight/network setup. The
provider keeps its routes and virtual DNS while
retrying a failed transport or restarting its HEV/Xray workers. Native runtime
failures after route installation keep forwarding blocked. Endpoint bootstrap is
retried before installing virtual DNS and routes; exhausted or invalid preparation
returns a startup error instead of creating a tunnel without a recoverable runtime.
On-demand rules request a restart after termination of the entire provider. iOS
controls when that restart occurs and can defer it after a process crash. The plugin cannot guarantee scheduling or continuous capture after the entire
extension is terminated; system behavior must be checked on the device.
`startVless()` can retry the connection, and
`stopVless()` explicitly releases protection. The Dart status remains
`CONNECTING` until the provider confirms forwarding readiness; the system VPN
icon alone does not establish this. Readiness checks the current packet worker
and authenticated managed listener within a cancellable deadline. A private-only
or default-blocked profile needs no fixed public-site exceptions. Use
`getConnectedServerDelay(url: ...)` to test a destination permitted by the caller;
it does not establish the health of every outbound in a custom config.

Xray `direct` rules intentionally send matching destinations through the physical
network from inside the provider. They remain compatible with this policy.
System route exclusions in `bypassSubnets` are incompatible with this policy.
Non-empty values are rejected before changing the current session; they never
automatically disable protection. Reconnect from the app to update an older saved
VPN profile. The provider rejects profiles without `includeAllNetworks`
before endpoint bootstrap or runtime startup.

An explicit `stopVless()` or switch to proxy-only mode disables on-demand
recovery and releases the VPN policy. Requesting VPN permission alone does not
enable recovery. Validation rejected before profile activation, or an operating
system failure to install the tunnel network settings, does not establish the
provider's routing and DNS protection. Apps should handle startup errors and
offer an explicit stop action.

This is a Network Extension policy, not an unconditional device-wide guarantee.
Apple reserves traffic needed to establish network connectivity and certain
system services; device/companion communication retains its system exception.
The plugin disables the configurable local-network, APNs, and cellular-service
exclusions where the iOS version supports them. Removing or disabling the profile
in system settings also releases its policy. See Apple's
[VPN routing documentation](https://developer.apple.com/documentation/networkextension/routing-your-vpn-network-traffic)
and [`includeAllNetworks`](https://developer.apple.com/documentation/networkextension/nevpnprotocol/includeallnetworks).

## Application integration

- Pin package versions in the app.
- Verify native binary checksums during release work.
- Test VPN/tunnel mode on real devices.
- Keep proxy-only and tunnel mode clearly separated in UI.
- Provide a user-visible disconnect action.
- Avoid silently importing unsupported protocols.
- Document what traffic the app routes and when the local runtime is active.

## Local access, secret storage and Android recovery

See the platform guides for current contracts and migration notes:
[iOS](platform/ios.md#keychain-profile-migration) and
[Android](platform/android.md#session-protection-and-local-proxy-access).
VPN adapter credentials are native session state; the exported
configuration remains deterministic and contains no generated session password.
Imported listeners keep their own explicit accounts/noauth policy in either
mode. Private adapter authentication does not change those imported access
policies. Local accounts and remote outbound credentials are separate.

The Android service retains TUN across internal worker recovery, but OS lockdown
is needed for blocking across whole-service death. Android's default config
policy uses caller Core DNS through the managed resolver; the explicit proxy
policy selects a proxy DNS override. Apple VPN also protects its managed
resolver. Neither
policy forbids intentional application `direct` rules or encrypts plaintext proxy
transports.

Verify these behaviors in the consuming app using the
[real-device test matrix](device_matrix.md#security-regression-observations).
