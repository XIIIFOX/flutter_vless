#!/usr/bin/env bash
# Only compile a native research probe. Ordinary Example builds ran independently on both architectures.
set -euo pipefail
dir="$PWD/build/default-runtime"
consumer="$PWD/build/consumer"
plugin="$consumer/packages/flutter_vless_macos/macos"
bridge="$plugin/flutter_vless_macos/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift"
[[ "$(git -C "$consumer" rev-parse HEAD)" == "$CONSUMER" ]]
case "$(uname -m)" in
    x86_64) peer_asset=Xray-macos-64.zip; peer_sha=488963e676e06f5e48547f9dd38116aaca8de4234959b4272ae8f284e658dfd0 ;;
    arm64) peer_asset=Xray-macos-arm64-v8a.zip; peer_sha=233f0c66681cd0726f81a6b2b6ed6a5710869e312047b522e46ed53035bebd26 ;;
    *) exit 2 ;;
esac
mkdir -p "$dir"
for pair in hev-macos-v2.15.0-r1/HevSocks5Tunnel.xcframework xray-macos-v26.11.9-r2/XRay.xcframework; do
    tag="${pair%/*}"
    name="${pair#*/}"
    curl --retry 3 -fsSL "https://github.com/XIIIFOX/flutter_vless/releases/download/$tag/$name.zip" -o "$dir/$name.zip"
    expected=697de12072a0d7e623eec836fca5dace991d9597c1848c99b862f6cd73da9a96
    if [[ "$tag" == hev-* ]]; then expected=61a15c6b1569e54f9657221c26c37051f2cf690d50c9252b0eff680dcfee3d71; fi
    grep -F "$expected" "$plugin/flutter_vless_macos/Package.swift" >/dev/null
    printf '%s  %s\n' "$expected" "$dir/$name.zip" | shasum -a 256 --check --status
    unzip -q "$dir/$name.zip" -d "$dir"
done
{ uname -m; sw_vers; xcodebuild -version; sysctl hw.model hw.ncpu hw.memsize; echo "$CONSUMER"; } > "$dir/runner.txt"
bash tool/test_macos_packet_bridge.sh "$dir/HevSocks5Tunnel.xcframework/macos-arm64_x86_64" --compile-native-tcp-utun \
    "$dir/XRay.xcframework/macos-arm64_x86_64" "$dir/tcp" "$bridge"
curl --retry 3 -fsSL "https://github.com/XTLS/Xray-core/releases/download/v26.11.9/$peer_asset" -o "$dir/peer.zip"
printf '%s  %s\n' "$peer_sha" "$dir/peer.zip" | shasum -a 256 --check --status
unzip -p "$dir/peer.zip" xray > "$dir/peer"
chmod 755 "$dir/peer"
shasum -a 256 "$dir/tcp/probe" "$bridge" | sed 's@  .*/@  @' > "$dir/lldb-build.txt"
xcrun dwarfdump --uuid "$dir/tcp/probe" | cut -d' ' -f1-3 >> "$dir/lldb-build.txt"
