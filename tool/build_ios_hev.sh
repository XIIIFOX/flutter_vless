#!/usr/bin/env bash
# Produce the same iOS archive on CI and development hosts. Compilation only.
set -euo pipefail

[[ $# == 1 ]] || { echo 'Usage: build_ios_hev.sh NEW_OUTPUT' >&2; exit 2; }
root="$(cd "$(dirname "$0")/.." && pwd)"
mkdir "$1"
out="$(cd "$1" && pwd)"
source="$out/source"
library=libhev-socks5-tunnel.a
patch="$root/third_party/hev-ios/hev-session-buffers.patch"
revision=00c7eb9ad7ca381b0f1fee880abc1077fe9b93be

git init -q "$source"
git -C "$source" fetch -q --depth=1 https://github.com/heiher/hev-socks5-tunnel.git "$revision"
git -C "$source" checkout -q --detach FETCH_HEAD
[[ "$(git -C "$source" rev-parse HEAD)" == "$revision" ]]
git -C "$source" submodule update --init --recursive
git -C "$source" submodule status --recursive > "$out/submodules.txt"
if grep -Eq '^[^ ]' "$out/submodules.txt"; then
  echo 'A submodule does not match the pinned HEV tree' >&2; exit 1
fi
stats_patch="$root/third_party/hev-macos-candidate/hev-stats-atomic.patch"
git -C "$source" apply --check "$patch" "$stats_patch"
git -C "$source" apply "$patch" "$stats_patch"

# ZERO_AR_DATE removes archive member and symbol-table timestamps.
export ZERO_AR_DATE=1
mkdir "$out/Headers"
cp "$root/third_party/hev-macos-candidate/module.modulemap" "$out/Headers/"
cp "$source/src/hev-main.h" "$out/Headers/hev-socks5-tunnel.h"
(
  cd "$source"
  for license in LICENSE src/core/LICENSE third-part/hev-task-system/LICENSE third-part/lwip/LICENSE third-part/yaml/License; do
    printf '%s\n\n' "$license"
    cat "$license"
    printf '\n'
  done
) > "$out/THIRD_PARTY_NOTICES.txt"

for target in arm64-apple-ios15.0 arm64-apple-ios15.0-simulator x86_64-apple-ios15.0-simulator; do
  sdk=iphoneos
  if [[ "$target" == *-simulator ]]; then sdk=iphonesimulator; fi
  arch="${target%%-*}"
  dir="$out/$target"
  mkdir "$dir"
  cc="xcrun --sdk $sdk clang"
  sdk_path="$(xcrun --sdk "$sdk" --show-sdk-path)"
  make -C "$source" clean > "$dir/build.log"
  make -C "$source" -j4 PP="$cc" CC="$cc" CFLAGS="-target $target -isysroot $sdk_path" static >> "$dir/build.log" || {
    tail -60 "$dir/build.log" >&2; exit 1;
  }
  xcrun libtool -static -o "$dir/$library" "$source/bin/$library" \
    "$source/third-part/lwip/bin/liblwip.a" "$source/third-part/yaml/bin/libyaml.a" \
    "$source/third-part/hev-task-system/bin/libhev-task-system.a"
  [[ "$(xcrun lipo -archs "$dir/$library")" == "$arch" ]]
  xcrun nm -gjU "$dir/$library" > "$dir/exports.txt"
  for name in hev_ring_buffer_new hev_socks5_tunnel_main_from_str hev_socks5_tunnel_quit hev_socks5_tunnel_stats hev_socks5_tunnel_flutter_vless_session_buffers_version; do
    grep -Fxq "_$name" "$dir/exports.txt"
  done

  (
    cd "$source"
    : > "$dir/stack.log"
    for unit in hev-socks5-session-tcp hev-socks5-session-udp core/src/hev-socks5-client; do
      name="${unit##*/}"
      xcrun ar -p "$dir/$library" "$name.o" | cmp - "build/$unit.o"
      xcrun nm -u "build/$unit.o" > "$dir/$name.symbols"
      if grep -Fq 'chkstk_darwin' "$dir/$name.symbols"; then echo "Unbounded session frame in $name" >&2; exit 1; fi
      xcrun --sdk "$sdk" clang -target "$target" -isysroot "$sdk_path" -O3 -DENABLE_LIBRARY \
        -Wall -Werror -Wvla -Wframe-larger-than=2048 -fstack-usage -Isrc -Isrc/misc \
        -Isrc/core/include -Ithird-part/yaml/include -Ithird-part/wintun/include \
        -Ithird-part/lwip/src/include -Ithird-part/lwip/src/ports/include \
        -Ithird-part/hev-task-system/include -c "src/$unit.c" -o "$dir/$name.o"
      awk -F '\t' -v label="$name" '
        NF != 3 || $2 !~ /^[0-9]+$/ || $2 > 2048 || $3 != "static" { bad = 1 }
        $2+0 > maximum { maximum=$2+0 }
        END { if (!NR || bad) exit 1; printf "%s maximum static frame %d bytes\n", label, maximum }
      ' "$dir/$name.su" >> "$dir/stack.log"
    done
    cat "$dir/stack.log"
  )
done

mkdir "$out/simulator"
xcrun lipo -create "$out/arm64-apple-ios15.0-simulator/$library" "$out/x86_64-apple-ios15.0-simulator/$library" -output "$out/simulator/$library"
xcodebuild -create-xcframework \
  -library "$out/arm64-apple-ios15.0/$library" -headers "$out/Headers" \
  -library "$out/simulator/$library" -headers "$out/Headers" \
  -output "$out/HevSocks5Tunnel.xcframework"
cp "$out/THIRD_PARTY_NOTICES.txt" "$out/HevSocks5Tunnel.xcframework/"
for arch in arm64 x86_64; do
  xcrun lipo "$out/HevSocks5Tunnel.xcframework/ios-arm64_x86_64-simulator/$library" -thin "$arch" -output "$out/simulator/$arch.a"
  cmp "$out/simulator/$arch.a" "$out/$arch-apple-ios15.0-simulator/$library"
done
cmp "$out/HevSocks5Tunnel.xcframework/ios-arm64/$library" "$out/arm64-apple-ios15.0/$library"
echo 'PASS iOS device and universal simulator use the inspected archives'
