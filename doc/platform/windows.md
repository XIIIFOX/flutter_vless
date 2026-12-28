# Windows

The Windows backend supports local and system proxies and a VPN using Xray,
tun2socks and Wintun. VPN mode requires administrator privileges.

## Runtime files

The bundled Example on Windows x64 automatically prepares the pinned Core and
VPN helpers when you build or run it. The first build needs network access.

For a standard Flutter app,
[`setup --platform windows`](../project-setup.md#windows) verifies the pinned
runtime and configures CMake packaging. Choose `--vpn` to include the tunnel
helpers. The layout below also supports manual packaging.

Ship these files next to the application executable, or in its `xray` directory:

```text
app.exe
xray/
  xray.exe
  tun2socks.exe
  wintun.dll
  geoip.dat
  geosite.dat
```

The two data files are needed when the profile uses GeoIP/GeoSite rules. If
`windows/xray/xray.exe` exists in the app source, setup treats that directory
as a custom runtime. The plugin also supports
`data/flutter_assets/xray` and `data/flutter_assets/windows/xray` below the
application directory. It does not search the current working directory,
PATH or AppData for runtime executables. Keep `wintun.dll` beside tun2socks.

For XDRIVE S3/Google Drive or scheduled GeoDAT updates, use the
[managed Core 26.12.22-r1 companion](https://github.com/XIIIFOX/flutter_vless/releases/tag/xray-windows-v26.12.22-r1).
Extract its Core and full datasets into the same directory, retaining the
compatible tunnel helper and Wintun files. Its `native-services capabilities`
command returns bitmap `7` (GeoDAT, XDRIVE storage and idle worker ownership).
The companion closes one-shot leastPing probe connections and cancels pending
WebSocket handshakes and TCP DNS requests on shutdown. It supports opt-in
VPN balancer diagnostics. A stock external Core remains supported for ordinary
profiles. The plugin checks the selected executable's capabilities before startup.
The managed archive SHA-256 is
`925e94228279c9dc4735160cf551277737e45ae845a8916c9368d7e2ba3caf12`.
The executable SHA-256 is
`09e0fdcbf410abb9a0707be8f8ccbbe280a16e1b68a9fae4ab8eba6a914d72b8`.

## VPN behavior

VPN mode adds a separate authenticated loopback SOCKS adapter, virtual DNS and
traffic protection. Imported listeners and their authentication/routing remain
intact. Service ports and tags avoid collisions within the profile. Ambiguous
configuration fields are rejected. Finite numeric IPv6 TCP proxy endpoints
use the selected IPv6 interface and exact owned endpoint rules; other IPv6
endpoint transports still require separate qualification.

The owned tunnel captures IPv4 and IPv6 payloads. Physical IPv6 remains blocked
except for finite, explicitly admitted proxy endpoint permissions; a configured
direct IPv6 outbound is not a general physical-IPv6 bypass. Virtual system A/AAAA
queries use caller Core DNS and retain its query strategy. Missing/localhost DNS
uses the protected TCP proxy detour; failed remote DNS does not fall back to the
system resolver. Xray domain rules remain available; IPv4 `bypassSubnets` become
direct rules inside Xray below managed DNS protection. IPv6 bypass CIDRs are
unsupported. IPv6-only underlay, NAT64 and additional endpoint transports need
separate qualification.

`CONNECTED` requires the local TUN → tun2socks → authenticated SOCKS → Xray
packet path. It does not guarantee that a remote server or every Internet site
is reachable. A failed native path reports `CONNECTING` while recovery retains
traffic protection.

Call `stopVless()` for an explicit disconnect. Closing the application or
losing its native workers preserves the WFP traffic barrier. After an
application crash, reopen the app as administrator and explicitly stop VPN to
release its retained policy. A fresh hostname bootstrap may require this step
because the previous session's endpoint cache existed only in memory.

## Proxy-only behavior

Both proxy modes start Xray without Wintun or machine-wide traffic protection.
Use `getLocalProxy()` after `CONNECTED` for the SOCKS port selected at startup.
`VlessMode.localProxy` leaves Windows proxy preferences untouched.
`VlessMode.systemProxy` and legacy `proxyOnly: true` also set the Windows user
proxy. Applications that ignore system proxy settings can still connect
directly. Explicit Stop restores the settings saved by the system proxy session.

## Run the example

```bash
cd example
flutter pub get
dart run flutter_vless:setup --platform windows --vpn
flutter run -d windows
```

`flutter run` opens the standard launcher with the terminal's permissions.
For VPN testing either use an elevated terminal or build the Release bundle
with `flutter build windows --release`. On x64, open the appropriate launcher
from `build/windows/x64/runner/Release` inside the Example project.

- **VPN** — open `flutter_vless_example_vpn.exe`. Windows requests administrator
  consent at launch when needed. After accepting, import the profile and press
  **Connect** once. Cancelling the Windows prompt leaves the app closed.
- **Local Proxy** or **System Proxy** — open `flutter_vless_example.exe`,
  tap **VPN Mode** and select the desired proxy mode.
  This launcher inherits the caller's permissions.

Keep the complete trusted bundle together. The plugin's `requestPermission()`
checks the current process token. It cannot elevate an already running process.
The extra launcher belongs only to the Example. Consumer applications choose
their own [Windows execution level](https://learn.microsoft.com/en-us/windows/win32/sbscs/application-manifests#trustinfo).
The plugin does not download missing native binaries at runtime.
