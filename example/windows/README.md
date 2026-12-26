# Windows Example Setup

This directory contains the Windows-specific files for the flutter_vless example.

## Xray Setup

Use the [managed Core 26.11.9-r2 archive](https://github.com/XIIIFOX/flutter_vless/releases/tag/xray-windows-v26.11.9-r2)
for native routing and XDRIVE/GeoDAT services. The archive SHA-256 is
`925e94228279c9dc4735160cf551277737e45ae845a8916c9368d7e2ba3caf12`.
Its AMD64 `xray.exe` SHA-256 is
`09e0fdcbf410abb9a0707be8f8ccbbe280a16e1b68a9fae4ab8eba6a914d72b8`.

Ordinary profiles without managed-service requirements can also use the
[official Xray-core 26.12.22 archive](https://github.com/XTLS/Xray-core/releases/tag/v26.12.22).
Official archive SHA-256: `911102b2e68f91e38c44a54081657c25c586a1f4119a809b68e24c2e382a369d`.
This is a different artifact from the managed companion.

On Windows x64, building or running this Example prepares the managed Core
and VPN helpers during CMake configuration. The first build downloads Xray
and Wintun. This checkout supplies the [updated tun2socks helper](../../third_party/tun2socks-windows/README.md)
and notices through the same setup command as a consumer app. Later builds
reuse verified files. The installer recognizes the previous managed r1
Core, the previous pinned helper and its license.

The managed helper at `windows/.flutter_vless/runtime/x64/tun2socks.exe`
and the copy in the built app's `xray` directory have SHA-256
`964c3899315147ee3cd653f426c898bf9beefce7888fbb328abb6d5a8c5d8330`.
The older standalone file in the source `windows/xray` folder is used by
the release comparison. Its presence alone does not select a custom build.

If you supply `example/windows/xray/xray.exe`, it preserves your custom
runtime. In that case, stage all matching files and notices together.

```text
example/windows/xray/
  xray.exe
  tun2socks.exe
  wintun.dll
  geoip.dat
  geosite.dat
```

Datasets are required when referenced by the profile. The upstream GeoIP file is
lite; country rules such as `geoip:us` may require the project's compatible full
datasets or an explicit caller asset root. Keep `wintun.dll` beside tun2socks.
For manual builds, copy the runtime/helper files into the built Runner's `xray/`
directory. Runtime discovery is relative to the application, not CWD or AppData.

## Running the Example

```bash
cd example
flutter pub get
flutter run -d windows
# Or: flutter build windows
```

Run the application as Administrator for VPN mode. Proxy-only mode does not use
Wintun or machine-wide VPN protection.

## Notes

- Runtime files are downloaded at build time. The running app does not download executables.
- Confirm both upload/download counters and real traffic after connecting.
- Test caller routing and DNS policy, then await Stop and verify cleanup.

## Troubleshooting

If `xray.exe` is not found, check its name and the built app's runtime directory.
For permission errors, confirm elevation and that security software permits the
chosen executable. For connection errors, inspect bounded diagnostics and
verify the configuration and remote endpoint. See the
[Windows platform guide](../../doc/platform/windows.md) for protection and recovery.
