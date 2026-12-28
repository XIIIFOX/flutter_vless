## 1.1.9+1

* Show how to check whether the backend can report the active balancer selections.
* Keep Xray `26.12.22-r1` and the existing tunnel helper.

## 1.1.9

* Retry a silent TCP open or a missing first reply once during periodic VPN health checks. Recheck the interface, addresses, processes and traffic protection before the retry. Keep the 2.25-second deadline and the startup checks.
* Retry temporary sharing violations when removing the protected runtime after worker shutdown. The manager keeps its directory handle during the bounded retry.
* Use the root package's Windows VPN setup to install the updated tun2socks helper. Its SOCKS reader copies only received UDP data and its Wintun writer can wait for temporary space. Custom runtime owners supply their own helper.
* Use the managed Xray x64 `26.12.22-r1` release with one-shot leastPing cleanup and cancellation of pending WebSocket/TLS and routed TCP DNS work. The root setup command verifies hashes before upgrading an existing managed executable.

## 1.1.8

* Integrate with the managed Xray-core `26.11.9-r1` companion.
* Inspect Core capabilities and validate a profile without starting or replacing the VPN.
* Expose opt-in, session-local balancer selection diagnostics with a compatible Core.
* Start VPN sessions faster by preparing runtime files concurrently and overlapping Wintun setup with Xray startup. Preserve DNS, IPv4 and IPv6 packet-path checks, and Windows Filtering Platform protection.
* Support proxy and VPN project setup through `flutter_vless:setup` and readiness checks through `flutter_vless:doctor`. On x64, administrators can optionally stage the signed Wintun driver with `setup --stage-wintun` ahead of the first connection.
* Deliver status and operation results after Flutter attaches its host window. Fix initialization and Stop replies, and recognize a replaced Wintun adapter during reconnect.

## 1.1.7+1

* Support the managed `xray-windows-v26.10.31-r2` companion for native routing, XDRIVE/GeoDAT services and owned cleanup.
* Add tray actions, typed options, capability discovery, bounded reconnect and diagnostics while retaining WFP protection.
* Preserve full profiles, caller DNS/routing, imported APIs and disabled statistics; restore missing private counter defaults.
* Add per-session VPN routing, preparation reports and separate data/certificate roots.
* Carry IPv6 tunnel payload and admit finite numeric IPv6 TCP proxy endpoints with exact interface/address/port permissions.
* Cancel obsolete starts/actions and bound packet checks, statistics and helper/socket cleanup.

## 1.1.7

* Update the Windows runtime validation workflow and example runtime to Xray-core `v26.10.17` (upstream pre-release).
* Pin the setup guide to the matching official Windows release archive.

## 1.1.6

* Return AAAA NODATA from protected system DNS to match the IPv4-only VPN policy and prevent clients from choosing blocked IPv6 destinations.

* Chain protected DNS with `streamSettings.sockopt.dialerProxy`, replacing the `proxySettings` field removed in Xray-core v26.9.9.

* Update the verified Windows workflow runtime to Xray-core `v26.9.9`.

* Install mandatory Windows Filtering Platform protection before VPN setup. Keep it during native worker failure, recovery and application crashes; remove only this application's filters on explicit stop. A retained policy can be cleared by restarting the application as administrator and stopping VPN.
* Block physical IPv4/DNS fallback and IPv6 outside the tunnel, including newly attached adapters. Route virtual DNS through the selected proxy and bootstrap transport endpoints before protection starts.
* Authenticate the internal SOCKS proxy, bind outbound sockets to the available underlay, retry failed workers and require a private challenge-response through TUN, tun2socks and Xray before reporting `CONNECTED`.
* Preserve domain routing and support IPv4 `bypassSubnets` as direct rules inside Xray, below mandatory DNS and IPv6 rules. Reject extra VPN proxy listeners, ambiguous configuration fields and unsupported IPv6 endpoints.
* Launch bundled executables by absolute application-relative paths with explicit arguments, bounded output and owned child jobs. Remove CWD, PATH and AppData executable discovery and shell command construction.
* Keep the VPN's Xray executable and configuration files in an unpredictable Administrators/System-owned directory. Require an elevated Xray token for its WFP exception and restrict DHCP permission to the Windows DHCP service. Keep proxy-only temporary files owner/System-only; remove configuration files after startup. Suppress raw worker output, imported log destinations and runtime debug environment overrides.
* Serialize native operations, join outstanding work before plugin destruction, and restore the proxy preferences captured before the session.
* Add policy, private-process/file, failure-transaction and local routing regression tests. Keep the VPN Diagnostics button available in the Windows example.

## 1.1.1

* Added thread-safe, bounded Xray/tun2socks diagnostics through
  `getProviderDebugSnapshot`.

## 1.1.0

* Added the Windows implementation package for `flutter_vless`.
* Added support for Xray-backed proxy-only and tunnel flows.
* Added shared platform-channel integration through `flutter_vless_platform_interface`.
