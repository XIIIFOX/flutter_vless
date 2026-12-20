# Build XRay.xcframework

The iOS plugin uses `XRay.xcframework`, generated with `gomobile bind` from
`third_party/xray-mobile`.

- Xray-core: `v26.11.9`, commit `676eaf66f8f05d4d558ee7a74b4736623d3feeb9`
- Runtime tag: `xray-ios-v26.11.9-r2`
- [Archive](https://github.com/XIIIFOX/flutter_vless/releases/download/xray-ios-v26.11.9-r2/XRay.xcframework.zip)
- SHA-256: `21c204b77d1315a73137c273edcfc13c0fe77c20c825907280dbabba50d5fb0f`

The download pins above still select the published SDK. This checkout
contains an **unpublished iOS candidate** for Example 165. Both CocoaPods
and SwiftPM prefer the local SDK. Its packet tunnel uses the
[bounded UDP reply path](../third_party/xray-ios-udp/README.md) with the
bundled HEV library. If no local SDK is present, SwiftPM downloads r2.
For a local CocoaPods plugin dependency, [stage the verified r2 SDK](../doc/platform/ios.md#using-the-prebuilt-xray-framework)
before the build. The r2 SDK retains the standard UDP path.

The packager identifies this build as r3-candidate. Keep the r2 archive
immutable. A future release needs a new reviewed tag, new checksum pins
in both manifests and an updated SwiftPM capability check for that remote
checksum. Verify a clean Example built without either local SDK directory
before publishing the plugin.

Verify the extension in the built Example from the repository root.
Use `python3 tool/fixtures/ios-udp-channel/check-extension.py <Runner.app>`
for the candidate. Add `--published` to check the r2 build instead.
The script inspects the final linked executable.

Retain `XRayStartPrivate`, `XRaySetAssetLocation` and the routing/interface/managed
service capability exports. App and extension entry points use private startup
and asset selection; an older framework must not bypass those requirements.
The runtime disables raw access/error output and secret-bearing debug files.
The runtime releases the XHTTP listener after invalid server `h2Params`.

Requirements:

- Full Xcode with `iphoneos` and `iphonesimulator` SDKs selected.
- Go 1.27.3, selected by default through `GOTOOLCHAIN`.
- The script installs pinned `gomobile` and `gobind` in its isolated build directory.

```bash
cd ios
XRAY_BALANCER_DIAGNOSTICS=1 ./build_xray_ios.sh
```

If Command Line Tools are selected, set Xcode for this build:

```bash
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer XRAY_BALANCER_DIAGNOSTICS=1 ./build_xray_ios.sh
```

Source and deployment overrides:

```bash
XRAY_MOBILE_DIR=../third_party/xray-mobile XRAY_CORE_REF=676eaf66f8f05d4d558ee7a74b4736623d3feeb9 IOS_VERSION=15.0 ./build_xray_ios.sh
```

The script copies the wrapper into `ios/build_xray_ios/xray-mobile` before
updating Go dependencies, preserving the tracked source. Unsupported toolchain
versions or stdlib layouts fail explicitly. Test a rebuilt SDK with a signed
Packet Tunnel host as described in the [iOS guide](../doc/platform/ios.md).

## H2BUF scratch-buffer patch

Before binding, the script copies GOROOT into
`ios/build_xray_ios/goroot-patched` and limits the HTTP/2 per-stream upload
scratch buffer to **128 KiB**. The system Go installation is not modified.
Keep this safeguard when rebuilding: it reduces Network Extension memory
pressure during concurrent XHTTP uploads.

See [release preparation](../doc/release/README.md) for archive qualification and
consumer pin updates. Native SDK and Flutter package versions are independent.
