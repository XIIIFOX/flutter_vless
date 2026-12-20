#!/usr/bin/env bash
# Rebuild the ordinary SwiftPM dependency from immutable Git objects. An
# optional existing recursive checkout is only read, never rebuilt in place.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:?pass a new output directory}"
mkdir "$out"
out="$(cd "$out" && pwd)"
rev=00c7eb9ad7ca381b0f1fee880abc1077fe9b93be
repo="${2:-$out/upstream}"
if [[ $# == 1 ]]; then
    git init -q "$repo"
    git -C "$repo" fetch --depth=1 https://github.com/heiher/hev-socks5-tunnel.git "$rev"
    git -C "$repo" checkout -q --detach "$rev"
    git -C "$repo" submodule update --init --recursive
fi
src="$out/source"
patches="$root/third_party/hev-macos-candidate"
mkdir "$src"
git -C "$repo" archive "$rev" | tar xf - -C "$src"
for part in src/core third-part/{hev-task-system,lwip,yaml}; do
    pin=$(git -C "$repo" rev-parse "$rev:$part")
    git -C "$repo/$part" archive "$pin" | tar xf - -C "$src/$part"
done
# Isolate git apply from the parent checkout, including for nested sources.
git init -q "$src"
printf '%s\n' "${rev:0:12}" > "$src/.rev-id"
git -C "$src" apply "$patches"/hev-{tunnel,mtu4000-capability,stats-atomic}.patch
git -C "$src" apply --directory=src/core "$patches/hev-socks5-core.patch"
git -C "$src" apply "$patches"/hev-{session-buffers,tcp-nodelay,udp-interrupted,udp-mapdns,apple-udp-recovery}.patch
bash "$root/tool/fixtures/hev-udp/run.sh" "$src" --ordinary
mkdir "$out/Headers"
cp "$src/src/hev-main.h" "$out/Headers/hev-socks5-tunnel.h"
# Xcode may place other static libraries' headers in the same directory.
# Own only the HEV header, never the entire shared search path.
sed 's/umbrella header/header/' "$patches/module.modulemap" > "$out/Headers/module.modulemap"
for license in LICENSE src/core/LICENSE third-part/hev-task-system/LICENSE third-part/lwip/LICENSE third-part/yaml/License; do
    [[ "$license" == LICENSE ]] || printf '\n'
    printf 'hev-socks5-tunnel/%s\n\n' "$license"
    sed -e 's/[[:space:]]*$//' "$src/$license"
done > "$out/HEV-NOTICES.txt"

export ZERO_AR_DATE=1
lib=libhev-socks5-tunnel.a
build_slice() {
    local sdk="$1" target="$2" tmp="$out/$2"
    mkdir "$tmp"
    make -C "$src" clean >/dev/null
    make -C "$src" -j6 PP="xcrun --sdk $sdk clang" CC="xcrun --sdk $sdk clang" \
        CFLAGS="-target $target -ffile-prefix-map=$src=." static >"$tmp/build.log" 2>&1 || {
        tail -40 "$tmp/build.log" >&2; return 1
    }
    xcrun libtool -static -o "$tmp/$lib" "$src/bin/$lib" "$src/third-part/lwip/bin/liblwip.a" \
        "$src/third-part/yaml/bin/libyaml.a" "$src/third-part/hev-task-system/bin/libhev-task-system.a"
    [[ "$(xcrun lipo -archs "$tmp/$lib")" == "${target%%-*}" ]]
    xcrun nm -gjU "$tmp/$lib" | grep -Fx '_hev_socks5_tunnel_flutter_vless_udp_recovery' >/dev/null
    xcrun nm -mgU "$tmp/$lib" >"$tmp/definitions"
    if [[ "$sdk" == macosx ]]; then
        ! grep -F '_flv_udp_receiver_v1' "$tmp/definitions" >/dev/null || return 1
    else
        grep -F 'weak external _flv_udp_receiver_v1' "$tmp/definitions" >/dev/null
    fi
    echo "Verified $target"
}
for arch in arm64 x86_64; do
    build_slice macosx "$arch-apple-macos13.0"
done
# Apply only to the iOS slices. The macOS sources and SDK stay unchanged.
cp "$root/third_party/xray-ios-udp/flv_udp_receiver.h" "$src/src/core/include/"
git -C "$src" apply "$patches/hev-ios-udp-channel.patch"
bash "$root/tool/fixtures/ios-udp-channel/test-hev.sh" "$src"
for arch in arm64 x86_64; do
    build_slice iphonesimulator "$arch-apple-ios15.0-simulator"
done
build_slice iphoneos arm64-apple-ios15.0
mkdir -p "$out"/{simulator,ios,macos}
xcrun lipo -create "$out"/*-apple-macos13.0/"$lib" -output "$out/macos/$lib"
xcrun lipo -create "$out"/*-apple-ios15.0-simulator/"$lib" -output "$out/simulator/$lib"
for os in macos ios; do
    args=()
    if [[ "$os" == macos ]]; then
        args=(-library "$out/macos/$lib" -headers "$out/Headers")
    else
        args=(-library "$out/arm64-apple-ios15.0/$lib" -headers "$out/Headers"
              -library "$out/simulator/$lib" -headers "$out/Headers")
    fi
    xcodebuild -create-xcframework "${args[@]}" -output "$out/$os/HevSocks5Tunnel.xcframework"
    cp "$out/HEV-NOTICES.txt" "$out/$os/"
    (cd "$out/$os" && shasum -a 256 HEV-NOTICES.txt HevSocks5Tunnel.xcframework/{Info.plist,*/*.a,*/Headers/*} > HEV-SHA256SUMS)
done
