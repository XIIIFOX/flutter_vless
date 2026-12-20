# Xray-core Setup for macOS

The plugin runs Xray-core `v26.11.9` through the verified `XRay.xcframework`. Both the app and
Packet Tunnel link the native library; a standalone `xray` executable is not
required for normal plugin operation.

## Native runtime

The universal framework supports Apple Silicon and Intel on macOS 13 or newer.
SwiftPM and CocoaPods use the bundled framework when present, otherwise they
download the pinned [macOS native release](https://github.com/XIIIFOX/flutter_vless/releases/tag/xray-macos-v26.11.9-r2)
and verify its SHA-256 checksum. Keep the release tag and checksum in
`flutter_vless_macos/Package.swift` and `flutter_vless_macos.podspec` together.

The release ZIP has SHA-256
`697de12072a0d7e623eec836fca5dace991d9597c1848c99b862f6cd73da9a96`
and uses Core commit `676eaf66f8f05d4d558ee7a74b4736623d3feeb9`.
The complete tracked `XRay.xcframework` tree matches those public bytes. Replace
that tree along with the manifests, since an existing local framework takes
precedence over downloading. The canonical producer uses Go 1.27.3. The
release includes private balancer diagnostics and the desktop memory policy
for both architectures. The app and provider start with a 192 MiB Go soft
limit, raise it up to 384 MiB under pressure and lower it gradually afterwards.

Build the framework from the pinned vendored Go wrapper:

```bash
XRAY_BALANCER_DIAGNOSTICS=1 ./packages/flutter_vless_macos/macos/build_xray_macos.sh
```

The build selects Go 1.27.3 and the wrapper's pinned mobile tooling. It preserves
private startup and asset-location bridges and caps HTTP/2 upload scratch buffers
at 128 KiB using an isolated toolchain copy. Older toolchains are refused for
root CA filtering. Canonical builds also retain routing capability 1, mandatory
Darwin interface binding and the Classic DNS/XHTTP HTTP/3 lifetime fixes from
the qualified previews. The manual Apple runtime workflow verifies both
platforms without publishing; exact consumer URL/checksum updates follow public
asset verification. No Flutter package is released by this build.

## Packet Tunnel integration

The SwiftPM tunnel-support product uses the bundled universal HEV 2.15.0
archive even when the host app uses CocoaPods. It includes the
[r2 session fixes](https://github.com/XIIIFOX/flutter_vless/blob/main/doc/release/hev-macos-v2.15.0-r2.md)
and bounded UDP recovery. Check the files from
`flutter_vless_macos/Vendor` with `shasum -a 256 -c HEV-SHA256SUMS`.
The provider checks both recovery and the 4000-byte MTU capability at startup.
Set `FLUTTER_VLESS_MACOS_HARDENED_HEV=1` only to test a local
`flutter_vless_macos/CandidateHEV/HevSocks5Tunnel.xcframework`.
Setting it to `0` selects Tun2SocksKit 5.15.0 with MTU 1500.

Configure the extension, shared App Group and signing with the package's
`setup_macos_vpn` tool. The app and extension must use matching plugin support
sources and the same framework. Set `geoAssetsDirectory` to an extension-readable
directory containing the data files actually referenced by the configuration.
Custom-only or asset-free directories are supported by the verified 26.11.9
runtime; older published frameworks require both standard GeoDAT files.
Certificate/key lookup uses Core's separate certificate root.

## Standalone manual checks

The example also includes the upstream Apple Silicon executable for manual
checks. It is separate from the framework used by the plugin:

```bash
./example/macos/Runner/xray/xray version
# Xray 26.11.9 ... 676eaf6
```

For an Intel standalone executable, use the matching archive from the
[upstream v26.11.9 release](https://github.com/XTLS/Xray-core/releases/tag/v26.11.9).
