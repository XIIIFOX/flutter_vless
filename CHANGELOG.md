## Unreleased

* Add `VlessMode.vpn`, `localProxy` and `systemProxy` to both startup methods. Local mode leaves desktop proxy settings unchanged.
* Expose `VlessCapabilities.supportedModes` and `getLocalProxy()`. The example lists available modes and displays the connected proxy endpoint.
* Deprecate only the `proxyOnly` parameter. Existing calls keep their platform-specific behavior.

## 1.1.9+1

**Performance Update**

* Format the Dart API and command-line tools. Include usage examples in all four federated packages. VPN behavior and native runtime versions are unchanged.
* Require `flutter_vless_macos 1.1.9+2` or later within 1.x to avoid downloading Flutter test artifacts.
* Migrate Example to `material_ui` 1.14.0 and update its lockfile to `archive` 4.8.3. Keep Xray `26.12.22-protect1` on Android, `26.12.22-r1` on Apple platforms and Windows, and HEV `2.15.0` on Apple platforms.

## 1.1.9

**Performance Update**

* Make the first Connect in Example wait for plugin initialization and VPN consent. Ignore cancelled and superseded requests. See the [first connection tests and timings](doc/release/first-connect-2026-12-27.md).
* On iOS and macOS, keep the same startup request alive during network handover for up to 15 seconds within the existing 30-second preparation budget. Verify saved profiles and avoid prompting again after a rejected save.
* On Android, handle notification and VPN permission prompts in sequence and keep the pending request through activity recreation.
* On Windows, add a VPN launcher that requests administrator consent at launch, wait for a usable route and handle Stop and repeated starts without replacing a joinable status thread.
* Fix “Forget quick-access profile” on macOS. Clearing permission leaves the active tunnel running. Example handles unavailable native actions and older plugin builds.
* Refresh embedded CocoaPods frameworks on incremental Apple Example builds. Match the macOS control widget's signing identity to Runner when generating the target.
* Use built-in Kotlin on Android with AGP 9.3.2 and JVM 17. Require Flutter 3.44 and Dart 3.12 or later for the plugin. The sample requires Flutter 3.47 and Dart 3.13 or later. This addresses [#36](https://github.com/XIIIFOX/flutter_vless/issues/36).
* Pin the managed Xray 26.12.22 builds from GitHub Releases for Android, iOS, macOS and Windows. Published runtime selection is tracked in the [qualification table](doc/release/runtime-26.12.22.md).
* Correct TCP loss detection in the Windows tun2socks helper when multiple packets share a timestamp. Upgrade existing managed copies on setup.
* Require the platform interface and the Android, macOS and Windows implementation packages `1.1.9` or newer so existing app lockfiles pick up the updated runtime integrations.
* Restore the moving connected indicator in Example with a capped repaint rate and pause it when hidden or when reduced motion is enabled.
* Use Example build 166 for the updated libraries and check that the macOS app and tunnel have the same build number.
* On iOS and macOS, preserve DNS replies received before the collection deadline during VPN startup. Account for registration time in the caller’s deadline and measure TTL from receipt.
* On macOS, collect the provider diagnostic snapshot automatically at startup and keep full snapshots available on request.
* Restore inbound forwarding on macOS when the VPN provider replaces its HEV worker while a packet read is pending.
* Bundle HEV 2.15.0 with UDP recovery on iOS and macOS. A full outbound queue can recover on the original SOCKS association. The extension verifies the recovery capability at startup.
* Use Xray `26.12.22-r1` on Intel and Apple Silicon. The macOS packet tunnel uses a 4000-byte MTU. VPN, proxy and delay checks use a Go soft memory limit that adapts between 192 and 384 MiB.
* Move macOS HEV's TCP and UDP forwarding buffers off the session stack after an Intel tunnel-worker crash. Disable Nagle on the worker's accepted TCP connections to avoid holding small writes for an acknowledgement.
* Update iOS and Windows to Xray `26.12.22-r1`. The iOS, macOS and Windows builds close one-shot leastPing probes and cancel pending WebSocket/TLS and routed TCP DNS work during shutdown.
* Use the iOS packet tunnel UDP optimizations from build 161 together with queue recovery from 162. Batch verified loopback replies, resume after temporary pressure and isolate stale sessions. The iOS extension uses one Go scheduler worker. The downloaded SDK and the checked-in framework have the same UDP support.
* Keep the iOS Go soft limit at 30 MiB.
* Stage the verified Xray and VPN helpers on the first Windows x64 Example build. Setup upgrades known managed versions after checking their hashes, reuses matching files and preserves custom runtimes.
* Bundle a Windows x64 tun2socks helper that bounds SOCKS UDP reads and waits briefly for space in Wintun. Increasing each ring from 8 to 16 MiB gives UDP more room during concurrent TCP downloads and delayed reads. This adds 16 MiB of total ring capacity. Proxy mode does not start tun2socks.
* Retry transient Windows file sharing failures during private runtime cleanup while retaining the protected directory handle.
* Give a silent periodic Windows VPN health check one fresh TCP connection within its existing 2.25-second deadline. Explicit errors and failed challenges still trigger protected recovery.
* Link Apple extensions directly to the released Core functions for routing and diagnostics. On macOS, verify that both the app and its extension call the real Go memory functions even when CocoaPods and SwiftPM link different parts of the app.
* Add tests for sustained proxy traffic, forwarding recovery and desktop Go memory pressure.
* Restrict Android worker settings to their owner before writing credentials. Ship TCP port reuse recovery in the signed Android `26.12.22-protect1` AAR from GitHub Releases.
* Recover an unresponsive Android VPN Core or tun2socks worker while keeping traffic protected by the VPN.
* Keep Android socket protection responsive when the physical DNS resolver is busy.
* Coalesce iOS and macOS tunnel diagnostic writes while keeping new entries immediately visible in diagnostic snapshots.

The [incident report](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release/macos-hev-forwarding-and-cpu.md)
and [performance measurements](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release/vpn-forwarding-performance-regressions.md)
cover the affected configurations, reproduction steps, first connections and sustained transfers.

## 1.1.8+1

* Support XML 6.5.0 through 7.x in the Apple setup commands, including the latest XML 7.1.0, without raising the minimum Dart SDK version.

## 1.1.8

**Smart Routing Update**

### General

* Update the pinned Android, iOS, macOS and Windows runtimes to **Xray-core 26.11.9**.
* Build and edit immutable `XrayProfile` copies. Import JSON or JSONC while preserving unknown fields, explicit nulls and array order.
* Add typed node and group references, domain routing, and the `random`, `roundRobin`, `leastPing` and `leastLoad` balancing strategies.
* Edit Core fields by exact JSON path with `CorePath` and declare a minimum Xray version with `requireCoreAtLeast()`.
* Fetch profiles from an HTTPS URL with `FlutterVless.fetchSubscription()`. The Example builds a balancer from a subscription or multiple share links.
* Send DNS-over-HTTPS through the selected group in Example profiles generated with `leastPing` or `leastLoad`, so DNS can keep working when a subscription node is unavailable.
* Inspect the installed Core with `getCoreCapabilities()`. Check a typed profile or raw JSON with `validateProfile()` or `validateProfileJson()` without connecting on Android, iOS, macOS and Windows.
* Compose split DNS and combine IPv4/IPv6 CIDR, port and TCP/UDP conditions in typed routing rules.
* Refresh a subscription while retaining a uniquely matched selection and local edits. Review removed profiles and conflicting changes.
* Configure Freedom final rules and GeoDAT schedules in Dart. Update the XDRIVE templates for the TCP Mux behavior in Core 26.11.9.
* Inspect recent outbound choices in VPN Diagnostics. The opt-in history uses session-local numeric aliases and requires a Core build that reports `VlessCapabilities.balancerSelections`.
* Add `setup` and `doctor` commands for proxy and VPN projects on Android, iOS, macOS and Windows. Preview changes with `setup --dry-run` and check project readiness with `doctor`.

### iOS and macOS

* Speed up DNS preparation for profiles with many nodes by resolving more endpoints concurrently.
* Fix premature `getConnectedServerDelay()` timeouts during an active tunnel. The provider gets time to finish its bounded probe and return the result.

### iOS

* Use the reusable SwiftPM Packet Tunnel provider in projects configured with `setup --platform ios --vpn`. When upgrading an existing integration, update its `PacketTunnelProvider.swift` to subclass `FlutterVlessPacketTunnelProvider`.

### Android

* Keep standalone profile validation independent of abandoned VPN session file cleanup.

### Windows

* Start VPN sessions faster by overlapping tunnel setup with Xray startup while retaining DNS, leak protection and packet-path checks.
* Allow administrators to stage the signed Wintun driver on x64 with `setup --stage-wintun` ahead of the first VPN connection.
* Fix initialization and Stop in standard Flutter runners, and recognize a replaced Wintun adapter during reconnect.

## 1.1.7

**Control & Compatibility Update**

### General

* Update Xray-core to **26.10.31** with pinned native runtimes and managed resource cleanup.
* Add typed notification, quick access, reconnect, protection and diagnostics options with capability discovery and example settings persistence. Customize notification buttons, control labels/icons and diagnostic limits.
* Expose existing Kill Switch protection through explicit policies, with configurable automatic reconnect delays and attempt limits. Keep protection active during recovery and preserve explicit Stop.
* Add unlock/authentication checks for mobile quick actions and `clearQuickAccessProfile()` to revoke saved quick-control profiles.
* Add per-session `VpnRoutingOptions`, optional preparation reports and separate data/certificate asset directories.
* Preserve full Xray profiles with multiple or no imported listeners, caller API/services, DNS/routing, unknown fields and null/empty JSON structures. Accept Core-compatible port lists/ranges and environment-based addresses.
* Accept Core-style JSON comments and a leading BOM in configuration, subscription and routing imports.
* Forward IPv4/IPv6 VPN payload through caller DNS/routing policies and support compatible FakeDNS pools without colliding with private adapter addresses.
* Improve Reality link and subscription import, preserve explicit TLS SNI and avoid decoding credentials twice.
* Validate final native configurations before replacing an active session; rejected candidates leave the current session intact.
* Resolve custom GeoDAT files and relative TLS certificate/key paths through independent asset directories, retaining their meaning during recovery and reload.
* Restore traffic totals and speed when private statistics defaults are missing, while respecting caller APIs and disabled counters.
* Add XDRIVE S3/Google Drive and scheduled GeoDAT support with runtime capability checks, bounded cancellation and dataset preservation.
* Support gzip GeoDAT downloads with a 256 MiB decoded-data limit and atomic replacement; preserve existing datasets after corrupt or cancelled updates.
* Close XHTTP HTTP/3 transports after failed handshakes and release allocated HTTP/2 listeners when invalid `h2Params` rejects startup.
* Cancel superseded starts and quick actions; prevent stale callbacks from restoring a stopped or replaced session.
* Add examples for system controls, DNS/routing, managed data updates and `finalmask` migration; verify compatibility with XHTTP OPTIONS/H2, fragmented QUIC SNI routing and HTTP `100-continue`.

### iOS

* Speed up VPN startup and DNS admission while retaining late A/AAAA updates, TTL checks, path changes and sleep/wake ownership.
* Keep native forwarding readiness separate from remote-site reachability; allow connected delay checks against a caller-selected URL.
* Add Control Center extension templates with local authentication and configurable On Demand handling; explicit Stop disarms automatic reconnection.
* Support `tcp+local`, `https+local` and `h2c+local` DNS for finite numeric/static resolver destinations through interface-bound paths.
* When upgrading an existing host, update its copied `PacketTunnelProvider.swift` together with the Swift support package.

### Android

* Add Quick Settings Tile and notification customization, including Android 13+ add-tile requests and unlock-before-action support.
* Report OS Always-on/lockdown state, optionally require Always-on and restore required profiles on cold OS starts without silently changing system settings.
* Fix first-install GeoDAT preparation without overwriting caller-managed or downloaded datasets.
* Retain device/emulator ABIs and 16 KiB alignment; carry IPv6 payload and delegate system DNS to caller Core policy.

### macOS

* Add menu-bar actions and optional Control Center integration.
* Speed up VPN startup by avoiding unnecessary DNS collection waits after terminal DNS service failures, while preserving negative-answer and silent-query collection windows.
* Fix current-session readiness after startup recovery and expose bounded startup diagnostics.
* Preserve caller DNS/routing, IPv4/IPv6 forwarding and protected recovery with the `26.10.31-r2` runtime; support the same bounded local DNS modes as iOS.

### Windows

* Add tray actions, typed options and bounded reconnect while retaining WFP protection through worker failure.
* Support the managed `26.10.31-r2` runtime for native routing and XDRIVE/GeoDAT services.
* Carry IPv6 tunnel payload and admit finite numeric IPv6 TCP proxy endpoints with scoped permissions; retain physical IPv6 protection.
* Preserve full profiles, private statistics and owned process/socket/route cleanup.

## 1.1.6

**Security & Reliability Update**

### General

* Distinguish manual system VPN disconnects from failures on Apple platforms, including when the containing app is closed. Keep automatic recovery for failures and restore it on the next connection.

* Chain protected DNS with `streamSettings.sockopt.dialerProxy`, replacing the `proxySettings` field removed in Xray-core v26.9.9.

* Update native Xray-core to `v26.9.9` with pinned source revisions and verified release artifacts.

* Fix the example routing editor: restore applied selections, replace and clear its own rules, and avoid bypassing unrelated domains that share an IP address. Preserve imported routing and DNS settings, and retain QUIC sniffing.

* Extend mandatory desktop VPN protection, private diagnostics and local proxy authentication to macOS and Windows. Keep domain-based direct routing and document platform-specific subnet behavior.

* Align protected system DNS with IPv4-only VPN forwarding: return an empty successful AAAA response instead of advertising blocked IPv6 destinations, which could cause connection closures in dual-stack clients. Keep IPv4 DNS relay through the selected proxy.

* iOS and Android: authenticate internal local proxies and their clients with native session credentials. VPN mode rejects incompatible extra proxy listeners; explicit proxy-only authentication/noauth remains separate.
* Add explicit native capability checks for new security options, runtime checksum verification, and regression/runtime tests.
* Native local authentication uses supported SOCKS/HTTP runtime features. macOS additionally requires the private-startup runtime bridge described below.

* Added `getProviderDebugSnapshot()` across Android, iOS, macOS, and Windows,
  with bounded native diagnostics available after stop or failure.

### iOS

* Return AAAA NODATA from the packet tunnel's virtual DNS while IPv6 forwarding is blocked.

* Disable saved On Demand rules from the packet tunnel provider on a user-initiated stop. Rearm recovery when reconnecting from system controls, and prevent late health checks from reasserting a stopping tunnel. Bound preference operations and reject changes to replacement profiles.

* Ignore status notifications from temporary or unrelated iOS VPN connections to prevent recursive preference reads and repeated events.
* Match native Unicode JSON field aliases before enforcing local authentication; reject ambiguous aliases without changing remote credentials.
* shared Keychain persistent-reference reads and scoped deletion, and retry transient endpoint bootstrap before route installation.

* iOS: keep VPN configuration in a shared Keychain item, migrate legacy profiles transactionally, and retain traffic protection during native recovery. Configure shared Keychain access through an App Group or a dedicated Keychain group.
* **Integration required:** update copied `PacketTunnelProvider.swift` together with the plugin and shared support. Updating the Dart dependency alone does not update an application's extension source.

* Made iOS VPN traffic protection mandatory using the saved Network
  Extension routing and on-demand policy. Tunnels retain their routes and virtual
  DNS while retrying transports or restarting HEV/Xray workers; rejected runtime
  configurations keep forwarding blocked. On-demand requests a restart after
  termination of the entire provider. Recovery
  reports `CONNECTING`; iOS can defer restart after a process crash.
* Serialized start, stop, and permission operations. Explicit stop disables
  automatic recovery before stopping the tunnel; proxy-only startup waits for
  tunnel shutdown before reusing its ports. Provider replies have a deadline.
* Avoided signalling HEV again after its worker exits, which could otherwise hang
  shutdown, and required provider readiness before publishing `CONNECTED`.
* Domain rules with Xray `direct` remain supported. Non-empty system
  `bypassSubnets` are rejected before changing the current session. Starting from
  the app updates legacy VPN profiles; the provider rejects unprotected profiles.
* Routed tunnel DNS through the selected proxy without a physical DNS fallback,
  and captured IPv6 traffic for blocking when IPv6 forwarding is unavailable.
* Replaced raw native Xray diagnostics with bounded, structured messages that
  omit config credentials and imported log destinations. Kept HEV error logging
  bounded while preserving open append handles during rotation.
* Added dynamic `geoip.dat` and `geosite.dat` loading through
  `geoAssetsDirectory`. The Go bridge validates the files and supports restoring
  the default asset lookup; VPN mode uses an extension-readable App Group path.
* Published runtime revision `xray-ios-v26.9.9` with Xray-core `v26.9.9`,
  the asset and private logging bridges, and updated SwiftPM/CocoaPods checksums.
* Capped Go HTTP/2 upload scratch buffers at 128 KiB per stream to reduce memory
  pressure during concurrent XHTTP uploads. Builds require Go 1.27 or newer,
  patch an isolated `GOROOT`, and accept `H2BUF_CAP_KB` values from 16 to 512 KiB.
  The build fails if the expected standard-library patch anchor changes.
* Includes [Myo Thura](https://github.com/myothura)'s XHTTP upload-buffer fix in
  [PR #24](https://github.com/XIIIFOX/flutter_vless/pull/24), resolving
  [#23](https://github.com/XIIIFOX/flutter_vless/issues/23).

### Android

* Show the VPN Diagnostics button in the Android example, including release builds.

* Check VPN readiness through an authenticated local packet path independently of Internet sites and their routing rules. Restore opening the host app from the VPN notification.

* Android: retain TUN during worker recovery, restore authorized sessions from Keystore-encrypted storage, protect diagnostics, and add optional `AndroidDnsPolicy.proxy` system DNS routing.

* Kept the host application's traffic inside the VPN instead of excluding its
  entire UID. Only runtime transport and bootstrap sockets bypass the VPN through
  the native socket protection bridge; configured blocked applications still bypass it.
* Made required socket protection failures reject runtime startup or socket use.
* Published `dev.tfox.fluttervless:xray-android:26.9.9-protect1` with Xray-core
  `v26.9.9` for `armeabi-v7a`, `arm64-v8a`, `x86`, and `x86_64`.
* Added bounded cross-process Xray/tun2socks diagnostics.

### macOS

* Honor manual system VPN disconnects in the packet tunnel provider while preserving crash recovery. Rearm On Demand on system reconnect, and keep teardown out of the reasserting state even when health checks finish late.

* Bound and cancel transport endpoint DNS lookups during startup. If system DNS is unavailable, bootstrap public endpoint names over certificate-validated HTTPS before installing virtual DNS; keep tunnel traffic protection enabled.
* Make Packet Tunnel traffic protection mandatory and retain capture routes and virtual DNS while native workers recover. Report `CONNECTED` only after provider forwarding is ready.
* Protect system DNS through Xray without a physical resolver fallback. Capture and block IPv6 while forwarding remains IPv4-only; reject incompatible FakeDNS configurations.
* Authenticate the managed loopback proxy with native session credentials. Reject all additional listeners in VPN mode and remove imported management APIs while preserving explicit proxy-only authentication and traffic counters.
* Store VPN profiles as scoped Keychain persistent references and migrate legacy plaintext profiles transactionally. Serialize profile operations and disarm recovery before explicit stop.
* Preserve domain bypass rules and translate IPv4 `bypassSubnets` into Xray direct rules below DNS/IPv6 protection. Reject live configuration replacement until the current session is explicitly stopped.
* Connect HEV through the public `NEPacketTunnelFlow` read/write API and an owned datagram socket pair, without private descriptor lookup or descriptor scanning. Preserve one outstanding packet read across worker recovery and bound packet buffering.
* Preserve packet batches when the HEV socket is busy, size both socket directions for traffic bursts, and expose numeric bridge counters in diagnostics. Add bulk transfer and backpressure regression coverage for macOS throughput.
* Remove physical-interface reachability probes and replace raw native diagnostics with bounded private messages.
* Restore owned proxy settings on stop; preserve changes made by another application.
* Publish macOS runtime revision `xray-macos-v26.9.9`, adding private startup and asset-location bridges, pinned mobile build tooling, and the 128 KiB HTTP/2 upload scratch limit.

### Windows

* Update the verified Windows workflow runtime to Xray-core `v26.9.9`.

* Install mandatory Windows Filtering Platform protection before VPN setup. Keep it during native worker failure, recovery and application crashes; remove only this application's filters on explicit stop. A retained policy can be cleared by restarting the application as administrator and stopping VPN.
* Block physical IPv4/DNS fallback and IPv6 outside the tunnel, including newly attached adapters. Route virtual DNS through the selected proxy and bootstrap transport endpoints before protection starts.
* Authenticate the internal SOCKS proxy, bind outbound sockets to the available underlay, retry failed workers and require a private challenge-response through TUN, tun2socks and Xray before reporting `CONNECTED`.
* Preserve domain routing and support IPv4 `bypassSubnets` as direct rules inside Xray, below mandatory DNS and IPv6 rules. Reject extra VPN proxy listeners, ambiguous configuration fields and unsupported IPv6 endpoints.
* Launch bundled executables by absolute application-relative paths with explicit arguments, bounded output and owned child jobs. Remove CWD, PATH and AppData executable discovery and shell command construction.
* Keep the VPN's Xray executable and configuration files in an unpredictable Administrators/System-owned directory. Require an elevated Xray token for its WFP exception and restrict DHCP permission to the Windows DHCP service. Keep proxy-only temporary files owner/System-only; remove configuration files after startup. Suppress raw worker output, imported log destinations and runtime debug environment overrides.
* Serialize native operations, join outstanding work before plugin destruction, and restore the proxy preferences captured before the session.
* Add policy, private-process/file, failure-transaction and local routing regression tests. Keep the VPN Diagnostics button available in the Windows example.

## 1.1.5

* Updated bundled and packaged Xray runtimes to upstream Xray-core `v26.7.11` for Android, iOS, and macOS.
* Rebuilt the Android runtime AAR as `dev.tfox.fluttervless:xray-android:26.7.11` with Xray-core `v26.7.11` for device and emulator ABIs.
* Updated the default hosted Apple runtime release tags and checksums to `xray-ios-v26.7.11` and `xray-macos-v26.7.11`.
* Updated the vendored Go dependency pin, native runtime build scripts, release notes, package metadata, docs, and smoke tests for the `1.1.5` release train.
* Updated iOS and macOS Packet Tunnel support to Tun2SocksKit `5.15.0` / HEV `2.15.0`.
* Hardened long-running VPN sessions: the Packet Tunnel now detects unexpected HEV exits and repeated SOCKS/HTTP health-check failures, records the cause, and terminates the stale system VPN state instead of leaving a false connected status.
* Added periodic and post-wake/network-change tunnel health checks, orderly HEV shutdown handling, bounded App Group diagnostics, and error-level log rotation to avoid unbounded extension I/O and memory growth.
* Added the iOS/macOS example **VPN Diagnostics** action, including persisted provider/HEV log tails after the extension has stopped.
* Fixed first-run iOS builds from Xcode by using CocoaPods for the main Flutter plugin when Flutter's generated Swift package is pinned to iOS 13 despite the example's iOS 15 deployment target.
* Fixed Android VPN app routing: every configured blocked app is now added to `VpnService.Builder` as a disallowed application, so it correctly bypasses the Xray VPN tunnel. Thanks by [AbdulManan](https://github.com/AbdulManan-official) PR #18
* Removed the legacy `flutter_vless_android_emulator` package because emulator ABIs are included in the main Android Maven runtime AAR.

## 1.1.4

* Updated bundled and packaged Xray runtimes to upstream Xray-core `v26.6.27` for Android, iOS, and macOS.
* Rebuilt the Android runtime AAR as `dev.tfox.fluttervless:xray-android:26.6.27.1` with Xray-core `v26.6.27` and refreshed the legacy emulator `x86` / `x86_64` `libxray.so` copies.
* Updated the default hosted Apple runtime release tags and checksums to `xray-ios-v26.6.27` and `xray-macos-v26.6.27`.
* Made the local iOS and macOS SwiftPM manifests prefer checked-in `XRay.xcframework` artifacts during repository builds while keeping the hosted release fallback for published consumers.
* Refreshed release scripts, release notes, docs, package metadata, and smoke tests for the `1.1.4` release train.

## 1.1.3

* Update Android native library packaging instructions
* Updated bundled and packaged Xray runtimes to upstream Xray-core `v26.6.22` for Android, iOS, and macOS.
* Fixed macOS VPN mode for VLESS + XHTTP + TLS Packet Tunnel configs by matching the validated Apple route model: `tunnelRemoteAddress = 127.0.0.1`, `198.18.0.1/24` local TUN address, default route gateway `198.18.0.1`, explicit Packet Tunnel DNS, and no DNS host-route exclusions.
* Added macOS route/DNS diagnostics that distinguish a healthy Xray/SOCKS path from a broken app-side `utun` route, including raw TCP probes bound to the selected interface.
* Documented the working macOS Packet Tunnel invariants and golden log lines in `doc/macos_packet_tunnel_architecture.md` so future route/DNS changes do not regress the VLESS XHTTP path.
* Added subscription import coverage and documentation for WireGuard, Hysteria2 / `hy2`, HTTPUpgrade, and modern raw transport mappings.
* Fixed macOS SwiftPM builds by updating the macOS package dependency to the release that explicitly imports the `CXRay` shim.
* Fixed repeated macOS Packet Tunnel setup so existing Xcode and generated SwiftPM package references update their paths to versioned hosted package symlinks.
* Restored Xcode 15.x compatibility for the bundled iOS and macOS example projects by replacing newer synchronized project groups with legacy Xcode project groups.
* Hardened the macOS example SwiftPM preparation flow for copied repository checkouts by resolving the local macOS Swift package through the repository path instead of depending on the generated `Flutter/ephemeral/Packages/.packages/flutter_vless_macos` link, normalizing generated package paths, and clearing stale DerivedData package caches.
* Hardened `setup_macos_vpn` so newly configured apps resolve the real macOS Swift package directory from `package_config.json` and repair stale generated `.packages/flutter_vless_macos` references.
* Removed generated example SwiftPM `Package.resolved` files so older Xcode versions regenerate a compatible pins file instead of failing on newer `PinsStorage` formats.
* Fixed macOS CocoaPods fallback builds by exporting the `CXRay` Clang shim module to both the plugin pod target and the host app target.
* Added `setup_macos_vpn --prepare-only` for macOS apps that need only generated SwiftPM metadata and deployment-target repair before building proxy-only mode.

## 1.1.2

* Fixed macOS Packet Tunnel setup for hosted Pub packages whose generated SwiftPM symlink includes the package version.
* Added an iOS SwiftPM `FlutterFramework` fallback so direct local package references can resolve the tunnel support product.
* Documented the iOS 15.0 deployment target requirement and generated SwiftPM package path guidance for manual Xcode integration.
* Clarified that Android emulator binaries are included in the main Maven runtime AAR.
* Updated Android and macOS platform package constraints to the `1.1.2` release train.

## 1.1.1

* Updated the iOS XRay core target to upstream `v26.6.1`.
* Updated the default iOS SwiftPM/CocoaPods release tag to `xray-ios-v26.6.1`.
* Updated Android and macOS platform package constraints to the `1.1.1` release train.

## 1.1.0

**Major Release: Desktop Support (macOS & Windows)**

* **macOS Implementation**:
  * Added full support for `ProxyOnly` mode via macOS system proxy configuration (`networksetup`), intercepting TCP traffic across all network interfaces.
  * Implemented dynamic port allocation and robust XRay config injection for local HTTP and SOCKS inbounds.
  * Added `XRayQueryStats` C-bindings via an internal gRPC interceptor to support real-time upload/download speed monitoring directly from the XRay core.
  * Re-engineered the `XRay.xcframework` build pipeline to support dynamic linking for macOS native targets (Apple Silicon & Intel).
  * Implemented robust lifecycle management to ensure macOS system proxy settings are cleanly restored upon app termination, preventing orphan proxy configurations.
  * Added extensive in-code documentation explaining the limitations of macOS System Proxy (lack of UDP support) and how it affects QUIC/HTTP3 traffic fallback mechanisms in modern browsers.
  * Documented the macOS Packet Tunnel routing model, DNS invariants, Xray config
  normalization rules, provider health checks, golden logs, and regression
  checklist in `doc/macos_packet_tunnel_architecture.md`.

* **Windows Implementation**:
  * Added full support for `ProxyOnly` mode via Windows Registry modification to configure the system proxy.
  * Built robust background process management to start, monitor, and cleanly terminate the `XRay.exe` core.
  * Implemented real-time traffic statistics polling using XRay's gRPC Stats API.
  * Added automatic Windows system proxy cleanup on application exit to prevent network disconnection issues.

* **General / Architecture**:
  * Stabilized the federated plugin architecture (`flutter_vless_platform_interface`), ensuring seamless API consistency across Android, iOS, macOS, and Windows.
  * Fixed an issue where injecting XRay API routing rules without a corresponding `api` outbound would break the XRay internal dispatcher and cause connection drops.
  * Ensured `sniffing` is strictly enabled for injected HTTP/SOCKS proxies to support domain-based routing rules correctly across all platforms.
  * Updated dependencies and improved general codebase documentation for edge cases.
  * Added typed Xray configuration models and schema validation for generated and raw configs.
  * Hardened `startVless` and server-delay config validation beyond basic JSON parsing.
  * Shared the Dart MethodChannel/EventChannel implementation across platform packages.
  * Added robust `VlessStatus` parsing with typed connection states and value semantics.
  * Cleaned publish-time pubspec metadata and moved local path overrides out of package pubspecs.

## 1.0.5

* Fixed Android VPN startup with configs that already include custom SOCKS/HTTP inbounds.
* Added automatic port conflict handling for local SOCKS, HTTP, and Xray API inbounds.
* Added support for flat VLESS outbound configs by normalizing them to Xray `vnext/users` format.
* Fixed server IP exclusion parsing for flat VLESS configs to avoid VPN routing loops.
* Sanitized Android Xray log paths so desktop/macOS paths do not break startup.
* Improved Xray startup validation to avoid reporting connected state when the core exits immediately.
* Added a fallback notification icon for Android foreground service notifications.
* Updated the bundled XRay core version.
* Added Swift Package Manager support for the iOS implementation.
* Added automatic download and checksum validation for the prebuilt `XRay.xcframework`.
* Added a separate `flutter-vless-tunnel-support` SwiftPM product for iOS Packet Tunnel extensions.
* Reworked the iOS plugin source layout for SwiftPM and CocoaPods compatibility.
* Updated the iOS CocoaPods spec with proper package metadata, iOS 15 minimum target, and XRay release handling.
* Updated the example iOS project to use local Swift packages instead of manually embedded XRay and Tun2Socks frameworks.
* Updated iOS setup documentation with SwiftPM, Packet Tunnel, App Groups, and CocoaPods fallback instructions.
* Updated README examples to pass the base app bundle identifier; the plugin now appends `.XrayTunnel` internally.
* Excluded local `ios/XRay.xcframework` artifacts from the published package.
* Documented Xray VLESS Encryption handling for `mlkem768x25519plus...` values and why they cannot be inferred from bare `vless://` links.
* Added raw Xray JSON/JSON-array import support so Happ-style configs preserve server-provisioned `users[].encryption` values 1:1.
* Updated the example importer and real-device smoke test to use the universal parser for both share URLs and raw Xray JSON.
* Added Dart coverage for VLESS XHTTP/none, VLESS Encryption passthrough, raw Xray JSON import, SS/SOCKS compatibility formats, and iOS/Android MethodChannel arguments.
* Extracted iOS Packet Tunnel Xray JSON preparation into a Swift testable helper with coverage for log/DNS cleanup, XHTTP UDP/443 routing, proxy server parsing, and VLESS Encryption preservation.
* Added `FlutterVless.parseMany` subscription import support for base64 share-link lists, Clash YAML, and sing-box JSON for supported Xray protocols.
* Added Android native Kotlin unit tests for runtime Xray config injection, local port conflict handling, flat VLESS normalization, and log path sanitization.
* Added CI coverage for Flutter tests, Android native unit tests, Swift PacketTunnel helper tests, and an iOS no-codesign example build.
* Added a physical-device VPN matrix script/documentation for TCP/Reality, XHTTP/Reality, XHTTP/none with VLESS Encryption, Shadowsocks, Trojan, and VMess.
* Fixed universal parsing of single VLESS Reality share links so example clipboard import does not route them through subscription heuristics.
* Fixed Android server-delay probing to reuse the same runtime Xray config normalization as normal startup.
* Added iOS proxy-only startup through in-app Xray without starting the Packet Tunnel, and skipped VPN permission in the example when proxy-only mode is selected.
* Forced iOS CocoaPods generated targets to deployment target 15.0 and added an example reset script so integration tests cannot leave the app launching Flutter's test listener.

## 1.0.4

* feat: XRay version up

## 1.0.3

* fix: no such module 'XRay' 

* feat: code formatted

## 1.0.2

*   **Refactor**: Migrated to a Federated Plugin architecture.
    *   Split into `flutter_vless` (app-facing), `flutter_vless_platform_interface` (common), and `flutter_vless_android` (Android implementation).
    *   This structure improves maintainability.

*   **Android**:
    *   **Migration to Kotlin**: Complete rewrite of Android native code from Java to Kotlin.
    *   **16KB Page Size**: Added support for Android devices with 16KB page sizes (API 35+).

*   **Docs**: Added comprehensive documentation to Android native code.

## 1.0.1

* feat: upgrade xray version and update documentation

* refactor: modify V2rayCoreManager to use CoreController and improve lifecycle management

* fix: enhance error handling in V2rayProxyOnlyService and V2rayVPNService

* style: adjust spacing in main.dart for better UI layout

* docs: improve descriptions and comments in V2ray services for clarity

* chore: update pubspec.yaml with additional tags and improved description

## 1.0.0

* init
