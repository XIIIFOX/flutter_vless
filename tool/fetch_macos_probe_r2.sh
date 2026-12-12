#!/usr/bin/env bash
# Sourced only by isolated macOS fixtures. Verify both the pin and the downloaded bytes.
plugin="$PWD/build/consumer/packages/flutter_vless_macos/macos/flutter_vless_macos"
bridge="$plugin/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift"
mkdir -p "$out"
{ uname -m; sw_vers; xcodebuild -version; echo "$CONSUMER"; shasum -a 256 "$bridge"; } > "$out/inputs.txt"
fetch() {
  local tag="$1" name="$2" sha="$3"
  grep -Fq "$tag" "$plugin/Package.swift"
  grep -Fq "$sha" "$plugin/Package.swift"
  curl -fsSL --retry 3 "https://github.com/XIIIFOX/flutter_vless/releases/download/$tag/$name.zip" -o "$out/$name.zip"
  printf '%s  %s\n' "$sha" "$out/$name.zip" | shasum -a 256 --check
  echo "$tag $sha" >> "$out/inputs.txt"
  unzip -q "$out/$name.zip" -d "$out"
}
fetch hev-macos-v2.15.0-r2 HevSocks5Tunnel.xcframework 4ea5f5c0e654ad0071ae8db8278f0d1c441dc80d6a1d4b296e1a2fab9e5a9dfb
fetch xray-macos-v26.11.9-r2 XRay.xcframework 697de12072a0d7e623eec836fca5dace991d9597c1848c99b862f6cd73da9a96

hev="$out/HevSocks5Tunnel.xcframework/macos-arm64_x86_64"
xray="$out/XRay.xcframework/macos-arm64_x86_64"
src="$out/base/source"
slice="$out/base/slice"

build_r2() {
  bash build/consumer/tool/build_macos_hev_candidate.sh "$out/base" "$hev/Headers"
  cp "$out/base/build-info.txt" "$out/base-info.txt"
}

rebuild_hev() {
  make -C "$src" -j4 PP='xcrun --sdk macosx clang' CC='xcrun --sdk macosx clang' \
    CFLAGS="-arch $(uname -m) -mmacosx-version-min=12.0" static
  xcrun libtool -static -o "$slice/libhev-socks5-tunnel.a" \
    "$src/bin/libhev-socks5-tunnel.a" "$src/third-part/lwip/bin/liblwip.a" \
    "$src/third-part/yaml/bin/libyaml.a" "$src/third-part/hev-task-system/bin/libhev-task-system.a"
  cp "$src/src/hev-main.h" "$slice/Headers/hev-socks5-tunnel.h"
  shasum -a 256 "$slice/libhev-socks5-tunnel.a" >> "$out/inputs.txt"
}
