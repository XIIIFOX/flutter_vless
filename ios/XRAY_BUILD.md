# Build XRay.xcframework

The iOS plugin uses `XRay.xcframework`, generated with `gomobile bind` from
`third_party/xray-mobile`.

- Xray-core: `v26.12.22`, commit `cb0b20ee851d7fd68a903756b0c6ae3cd6486349`
- Runtime tag: `xray-ios-v26.12.22-r1`
- [Archive](https://github.com/XIIIFOX/flutter_vless/releases/download/xray-ios-v26.12.22-r1/XRay.xcframework.zip)
- SHA-256: `c27965bf3b899bbaeb3873dcd6d982f3e615391d8088d073c0a4f003c6ff589c`

The checked-in XCFramework is a byte-for-byte copy of the GitHub Release.
SwiftPM verifies the pinned archive when neither local path is present.
For a local CocoaPods plugin, [stage the same verified SDK](../doc/platform/ios.md#using-the-prebuilt-xray-framework)
before building. Both paths use the [bounded UDP reply channel](../third_party/xray-ios-udp/README.md)
with the bundled HEV library in the packet tunnel.

Run `python3 tool/fixtures/ios-udp-channel/check-extension.py <Runner.app> --published`
after building Example. This checks strong linkage and calls from the final
provider executable for the packet tunnel UDP and memory controls.

Retain `XRayStartPrivate`, `XRaySetAssetLocation` and the routing/interface/managed
service capability exports. App and extension entry points use private startup
and asset selection; an older framework must not bypass those requirements.
The runtime disables raw access/error output and secret-bearing debug files.
The runtime releases the XHTTP listener after invalid server `h2Params`.

Requirements:

- Full Xcode with `iphoneos` and `iphonesimulator` SDKs selected.
- Go 1.27.5, selected by default through `GOTOOLCHAIN`.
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
XRAY_MOBILE_DIR=../third_party/xray-mobile XRAY_CORE_REF=cb0b20ee851d7fd68a903756b0c6ae3cd6486349 IOS_VERSION=15.0 ./build_xray_ios.sh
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
