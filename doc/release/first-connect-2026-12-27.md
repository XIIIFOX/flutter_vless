# First connection and network handover

A single Connect action should finish after the required system consent. The
client must not submit a second start to get there. A refusal, Stop, obsolete
request or unverifiable network must leave forwarding closed. A fresh user
action can try again. Timings below are individual observations, not latency
guarantees. No real Mac VPN was used for these tests.

## iPhone incident

The iPhone 13 Pro Max ran Release Example 1.1.8 (166), revision `87f922f4`.
Times are from one device clock. No profile contents, addresses or device
identifiers are needed to reproduce the ordering.

| Device time | Event |
| --- | --- |
| 18:03:13.970–13.992 | Existing profile saved successfully |
| 18:03:14.337 | First extension start |
| 18:03:14.357 | Five path evaluators started |
| 18:03:19.695 | `TunnelPhysicalPathObserver.Failure error 0` after 5.358 s. No Xray or HEV startup in this process |
| 18:03:22.762 | Second extension start |
| 18:03:25.836 | Network path updates, 11.499 s after the first extension start |
| 18:03:25.929–25.940 | Xray started and the HEV thread entered |
| 18:03:26.197 | Tunnel watchdog passed |
| 18:03:26.715 | Traffic counters showed 2,100 bytes up and 380 down |

The first attempt expired while waiting for a selectable physical interface.
The logs hide the path details. They cannot distinguish a delayed network
transition, incomplete monitor callbacks or an unavailable interface inventory.
They do establish that the profile existed and the first attempt failed before
the forwarding engines ran. The second process does not prove exactly when
the first process would have observed the path.

## What changed

* Example joins the current initialization before requesting consent or starting
  a proxy. A version query can finish later. Stop and configuration edits
  invalidate the old request. Rejected options cannot start a VPN.
* iOS and macOS retain one observer and one start through up to 15 seconds of
  network handover. Preparation still has at most 25 seconds and both stages
  together have at most 30. A usable path completes immediately. The observer
  still requires preference, all four scoped observations, verified interface
  identity, family support and exclusion of the owned tunnel. Only an unknown
  ownership inventory while a waiter is pending causes a bounded recheck,
  starting at 100 ms and backing off to 2 s. Stop cancels the wait. Slow
  recovery and timeout logs contain timings or counts and flags only.
* The Apple manager ties consent to its original owner, verifies the saved
  profile and starts the same manager without another cleanup inventory read.
  A denied first save cannot trigger another consent prompt through rollback.
  Simulator-only proxy runs no longer require unavailable NetworkExtension
  preferences IPC. VPN permission still fails closed there.
* Android sequences notifications and VPN consent, retains the request through
  activity recreation and rejects late grants after Stop or detach.
* Windows keeps the ordinary launcher at the caller's privilege level. For VPN,
  open `flutter_vless_example_vpn.exe` and accept UAC at launch. It uses the
  same app and plugin. Route discovery can wait up to 3 s for the first route.
  Stop interrupts startup. Restarting the status timer no longer overwrites a
  joinable thread. The proxy launcher does not need elevation.

## Measured starts

These are different test boundaries. Compare within a row. First and repeat
cells each show two elapsed times in milliseconds from the same event.

| Environment | Start event and observations | First | Repeat |
| --- | --- | ---: | ---: |
| Android API 35 arm64 Release, notifications declined | VPN approval or reconnect to TUN / verified reply | 480 / 1,560 | 338 / 1,485 |
| Android API 35 arm64 Release, notifications allowed | VPN approval or reconnect to TUN / verified reply | 951 / 2,497 | 538 / 1,486 |
| Android API 35 after explicit VPN refusal | New approval or reconnect to TUN / verified reply | 437 / 1,528 | 204 / 1,384 |
| iOS 26.5 simulator, iPhone 13 Pro Max, proxy only | UI tap to CONNECTED / local HTTP reply | 78 / 102 | 66 / 68 |
| Windows Server 2022 Release VPN launcher | Start to CONNECTED / HTTPS | 1,536 / 1,630 | 1,043 / 1,136 |
| Windows Server 2025 Release VPN launcher | Start to CONNECTED / HTTPS | 1,718 / 1,829 | 1,270 / 1,380 |
| Windows Server 2022 fresh consumer VPN | Start to CONNECTED / HTTPS | 1,516 / 1,565 | 1,026 / 1,076 |
| Windows Server 2025 fresh consumer VPN | Start to CONNECTED / HTTPS | 1,720 / 1,757 | 1,257 / 1,297 |
| Windows Server 2022 fresh consumer proxy | Start to CONNECTED / HTTPS | 720 / 779 | 704 / 754 |
| Windows Server 2025 fresh consumer proxy | Start to CONNECTED / HTTPS | 776 / 823 | 751 / 792 |

Android exercised the ordinary Release UI and actual system dialogs on a
dedicated emulator. Each of the six sessions verified 512 request bytes and
8,192 reply bytes through a loopback VLESS peer, plus CONNECTED and DISCONNECTED.
The shell UID route was checked before sending one request. Elapsed times
include ADB and observation overhead. Declining VPN consent left no tunnel.
Only a new tap after that intentional refusal requested permission again.

[Windows runtime](https://github.com/XIIIFOX/flutter_vless/actions/runs/52132237828)
tested the Release launcher, plugin and workers with a test Dart entry point
in an isolated copy. Both manifests were inspected. The original build was
archived before substitution. [Fresh Windows consumers](https://github.com/XIIIFOX/flutter_vless/actions/runs/52132244189)
also passed with and without prior Wintun staging. The table uses the controls
without staging. Repeat runs used reverse routing. IPv4 and IPv6 address loss
were exercised separately. Hosted agents already have administrator rights,
so a human declining the UAC dialog was not observed.

## Regression checks

The first native changes and the Android, Windows and Mac builds use
[`159bcd3f`](https://github.com/XIIIFOX/flutter_vless/commit/159bcd3f7e2b63a3442da347565c9cdb1d71b453).
[`2b8fe63f`](https://github.com/XIIIFOX/flutter_vless/commit/2b8fe63f9f8d5cdc9e8a26e990f944a3a96848b7)
adds the simulator fix, test drivers and handling of an unsupported option
on the separate permission button. The Connect path is unchanged in that follow-up.
See the [platform checks](https://github.com/XIIIFOX/flutter_vless/actions/runs/52132256847)
and [Intel Release](https://github.com/XIIIFOX/flutter_vless/actions/runs/52132231737).

The controlled 11.5-second path return passed in 11.601 s for the iOS helper
and 11.606 s for the macOS helper on the arm64 runner, and 11.609 s for the
macOS helper on Intel. These times include the injected wait. The standalone
Apple policy workflow allows 25 minutes for compilation and execution. Its
previous 12-minute CI limit expired during compilation of the second SwiftPM
package on Intel. Provider timeouts and test assertions are unchanged.

* The provider fixture `one-tap-late-physical-path` failed against both old
  providers. It now verifies exactly one path wait, runtime admission, Core
  start and HEV start. The real observer code received a simulated cellular
  path after an 11.5 s wait on each platform. It selected the original waiter
  once. Unknown ownership, missing scoped observations, Stop and late callbacks
  have separate tests. The Apple tests use controlled network and system
  preference inputs. They do not time a real installed VPN after the patch.
* Each Apple platform passed 27 manager cases, 12 request ownership cases,
  74 provider cases and 45 readiness checks. The iOS helper suite ran 335
  tests and macOS ran 360, each with one opt-in encrypted DNS smoke test
  skipped and zero failures. The signed iOS build, matching extension and
  published runtime bindings were checked without installing over the phone.
* Android ran 427 JVM tests including seven permission cases. Flutter ran
  187 Example tests and 474 root tests, with ten opt-in root tests skipped.
  Windows startup checks cover 11 wait and cancellation cases and four
  status and restart cases.

Run these from the repository root with local package overrides. Use a fresh
ordinary APK installation on a disposable English API 35 AVD for each Android
variant. Choose the serial and AVD explicitly. Use a dedicated booted iOS
simulator for the proxy test.

```sh
(cd example && flutter test test/widget_test.dart test/status_controls_regression_test.dart)
bash tool/test_ios_manager_policy.sh
bash tool/test_macos_manager_policy.sh
python3 tool/test_apple_start_owner.py
python3 tool/test_apple_cold_start_policy.py --receipts
python3 tool/test_apple_readiness_polling.py
bash tool/test_ios_tunnel_support.sh --filter TunnelUnderlayPathSelectionTests
bash tool/test_macos_tunnel_support.sh --filter TunnelUnderlayPathSelectionTests
(cd example && flutter test -d "$SIMULATOR_UDID" integration_test/ios_first_connect_test.dart --dart-define=IOS_SIMULATOR_FIRST_CONNECT=true)
python3 tool/test_android_first_connection.py --serial "$ANDROID_SERIAL" --avd "$AVD" --notifications deny
# Fresh install before each following run
python3 tool/test_android_first_connection.py --serial "$ANDROID_SERIAL" --avd "$AVD" --notifications allow
python3 tool/test_android_first_connection.py --serial "$ANDROID_SERIAL" --avd "$AVD" --notifications allow --deny-vpn-first
```

For a physical Apple check, use a spare device or a dedicated test profile
with no active work VPN. Verify first consent and an existing profile
separately. Require a single Connect, one accepted start, watchdog readiness
and two-way traffic. During a controlled network gap, return the physical path
after 11.5 seconds. Also verify that Stop or rejected consent cannot later
produce CONNECTED. Never delete a user's profile to simulate a clean install.
