#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUTPUT="${1:?Pass a new build directory}"
HEADERS="${2:?Pass the published HEV Headers directory}"
[[ $# -eq 2 ]] || { echo 'Usage: build_macos_hev_candidate.sh OUTPUT HEADERS' >&2; exit 2; }
[[ -f "$HEADERS/module.modulemap" ]] || { echo 'Missing HEV module map' >&2; exit 2; }
mkdir "$OUTPUT"
OUTPUT="$(cd "$OUTPUT" && pwd)"
SOURCE="$OUTPUT/source"
SLICE="$OUTPUT/slice"
PATCHES="$ROOT/third_party/hev-macos-candidate"
HEV_REVISION=00c7eb9ad7ca381b0f1fee880abc1077fe9b93be
CORE_REVISION=ee0f24505d344f14b14624fa2249e6ccfaed138b
ARCH="$(uname -m)"
case "$ARCH" in arm64|x86_64) ;; *) echo "Unsupported architecture: $ARCH" >&2; exit 2 ;; esac

git init -q "$SOURCE"
git -C "$SOURCE" fetch -q --depth=1 https://github.com/heiher/hev-socks5-tunnel.git "$HEV_REVISION"
git -C "$SOURCE" checkout -q --detach FETCH_HEAD
[[ "$(git -C "$SOURCE" rev-parse HEAD)" == "$HEV_REVISION" ]]
git -C "$SOURCE" submodule update --init --recursive
[[ "$(git -C "$SOURCE/src/core" rev-parse HEAD)" == "$CORE_REVISION" ]]
git -C "$SOURCE" apply --check "$PATCHES/hev-tunnel.patch" "$PATCHES/hev-mtu4000-capability.patch" "$PATCHES/hev-stats-atomic.patch"
git -C "$SOURCE/src/core" apply --check "$PATCHES/hev-socks5-core.patch"
git -C "$SOURCE" apply "$PATCHES/hev-tunnel.patch" "$PATCHES/hev-mtu4000-capability.patch" "$PATCHES/hev-stats-atomic.patch"
git -C "$SOURCE/src/core" apply "$PATCHES/hev-socks5-core.patch"
git -C "$SOURCE" apply --check "$PATCHES/hev-session-buffers.patch"
git -C "$SOURCE" apply "$PATCHES/hev-session-buffers.patch"
git -C "$SOURCE" apply --check "$PATCHES/hev-tcp-nodelay.patch"
git -C "$SOURCE" apply "$PATCHES/hev-tcp-nodelay.patch"

mkdir -p "$SLICE/Headers"
make -C "$SOURCE" -j4 PP='xcrun --sdk macosx clang' CC='xcrun --sdk macosx clang' \
  CFLAGS="-arch $ARCH -mmacosx-version-min=12.0" static 2>&1 | tee "$OUTPUT/build.log"
xcrun libtool -static -o "$SLICE/libhev-socks5-tunnel.a" \
  "$SOURCE/bin/libhev-socks5-tunnel.a" \
  "$SOURCE/third-part/lwip/bin/liblwip.a" \
  "$SOURCE/third-part/yaml/bin/libyaml.a" \
  "$SOURCE/third-part/hev-task-system/bin/libhev-task-system.a"
ARCHIVE_ARCH="$(xcrun lipo -archs "$SLICE/libhev-socks5-tunnel.a")"
[[ "$ARCHIVE_ARCH" == "$ARCH" ]] || { echo "Expected $ARCH HEV archive, found $ARCHIVE_ARCH" >&2; exit 1; }
xcrun nm -gjU "$SLICE/libhev-socks5-tunnel.a" | grep -Fx '_hev_socks5_tunnel_flutter_vless_max_mtu' >/dev/null
cp "$SOURCE/src/hev-main.h" "$SLICE/Headers/hev-socks5-tunnel.h"
cp "$HEADERS/module.modulemap" "$SLICE/Headers/module.modulemap"

{
  for license in LICENSE src/core/LICENSE third-part/hev-task-system/LICENSE third-part/lwip/LICENSE third-part/yaml/License; do
    printf 'hev-socks5-tunnel/%s\n\n' "$license"
    cat "$SOURCE/$license"
    printf '\n'
  done
} > "$OUTPUT/THIRD_PARTY_NOTICES.txt"
{
  git -C "$ROOT" rev-parse HEAD
  printf 'HEV %s\n' "$HEV_REVISION"
  git -C "$SOURCE" submodule status --recursive
  xcrun --sdk macosx clang --version
  printf '%s\n' "$ARCHIVE_ARCH"
  (cd "$PATCHES" && shasum -a 256 hev-tunnel.patch hev-socks5-core.patch hev-mtu4000-capability.patch hev-stats-atomic.patch hev-session-buffers.patch hev-tcp-nodelay.patch)
  (cd "$OUTPUT" && shasum -a 256 THIRD_PARTY_NOTICES.txt slice/Headers/* slice/libhev-socks5-tunnel.a)
} > "$OUTPUT/build-info.txt"
