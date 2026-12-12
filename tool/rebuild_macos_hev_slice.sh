#!/usr/bin/env bash
# Only rebuild a prepared candidate, never the public framework.
set -euo pipefail
base="${1:?pass an isolated HEV build directory}"
src="$base/source"
slice="$base/slice"
[[ -f "$slice/Headers/module.modulemap" && -f "$base/build-info.txt" ]]
[[ "$(git -C "$src" rev-parse HEAD)" == 00c7eb9ad7ca381b0f1fee880abc1077fe9b93be ]]
[[ "$(git -C "$src/third-part/hev-task-system" rev-parse HEAD)" == 8d83bbbf79557138726c8ee5a5fae99cbb978d61 ]]
# Upstream uses ar csq, which appends same-named objects on Darwin.
make -C "$src" clean
make -C "$src" -j4 PP='xcrun --sdk macosx clang' CC='xcrun --sdk macosx clang' \
  CFLAGS="-arch $(uname -m) -mmacosx-version-min=12.0" static
xcrun libtool -static -o "$slice/libhev-socks5-tunnel.a" \
  "$src/bin/libhev-socks5-tunnel.a" "$src/third-part/lwip/bin/liblwip.a" \
  "$src/third-part/yaml/bin/libyaml.a" "$src/third-part/hev-task-system/bin/libhev-task-system.a"
cp "$src/src/hev-main.h" "$slice/Headers/hev-socks5-tunnel.h"
for lib in "$src/bin/libhev-socks5-tunnel.a" "$src/third-part/hev-task-system/bin/libhev-task-system.a"; do
  if [[ -n "$(ar -t "$lib" | sort | uniq -d)" ]]; then
    echo "Duplicate object in $lib" >&2
    exit 1
  fi
done
