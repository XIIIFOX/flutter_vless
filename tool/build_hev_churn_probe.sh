#!/usr/bin/env bash
# Build the release's native slice with TCP object and ring lifetime counters.
set -euo pipefail

[[ $# -ge 1 && $# -le 2 ]] || { echo "Usage: $0 NEW_OUTPUT [macosx|iphonesimulator]" >&2; exit 2; }
root="$(cd "$(dirname "$0")/.." && pwd)"
sdk="${2:-macosx}"
arch="$(uname -m)"
case "$arch" in arm64|x86_64) ;; *) echo "Unsupported CPU: $arch" >&2; exit 2;; esac
case "$sdk" in
    macosx) producer=09b80d5d79f0b16f477acd68da7f309782a0b1ed; target="$arch-apple-macos12.0";;
    iphonesimulator) producer=b12b151febf4697d13bcda21f501a9ae9065a0ae; target="$arch-apple-ios15.0-simulator";;
    *) echo "Unsupported SDK: $sdk" >&2; exit 2;;
esac
mkdir "$1"
out="$(cd "$1" && pwd)"
mkdir "$out/release-inputs" "$out/slice" "$out/slice/Headers"
inputs="$out/release-inputs"
src="$out/source"
slice="$out/slice"

# Use the release commit for every production input, including on shallow checkouts.
# Checksums come from the corresponding signed-off producer trees.
release_input() {
    local path="$1" digest="$2" base
    base="${path##*/}"
    if git -C "$root" cat-file -e "$producer:$path" 2>/dev/null; then
        git -C "$root" show "$producer:$path" > "$inputs/$base"
    else
        curl --fail --location --silent --show-error --retry 3 \
            "https://raw.githubusercontent.com/XIIIFOX/flutter_vless/$producer/$path" -o "$inputs/$base"
    fi
    printf '%s  %s\n' "$digest" "$base" >> "$inputs/SHA256SUMS"
}
mac=third_party/hev-macos-candidate
release_input "$mac/module.modulemap" 5d16fd2d860155958ff4aa4439334fa4b9449d136f76e276572456cc8105ca81
release_input "$mac/hev-stats-atomic.patch" 909fc5849cc05bbc88ebe7091f6e3feb0f12fd207fe0a9bb25df594eb210377c
if [[ "$sdk" == macosx ]]; then
    release_input "$mac/hev-tunnel.patch" 674a7490fa88a335ce3689fdc9e688ef10b4e2ad7f158fa30fabfde6211b1411
    release_input "$mac/hev-socks5-core.patch" 1af18cd6d255249b860ca875b71ba21ba800537343e99e1faf7432afe05f03fc
    release_input "$mac/hev-mtu4000-capability.patch" 15f5c1d2c0e38c0bd7f9854d9d9b87adb392da97f8c2d9a8101615b50cbda9ab
    release_input "$mac/hev-session-buffers.patch" 230577db36efbb12a722a42014b07d7cd192a6bd03eb74dacc4298148b24f950
    release_input "$mac/hev-tcp-nodelay.patch" 4d0b674c69c5ecfc3ec307a96e5c0d137eb57683d676d19e6d00d503725e7501
else
    release_input third_party/hev-ios/hev-session-buffers.patch 38974b5ce562670c854d1c83c9adfdb23613464825408d7b70faa3e6ae99181d
fi
(cd "$inputs" && shasum -a 256 -c SHA256SUMS)

revision=00c7eb9ad7ca381b0f1fee880abc1077fe9b93be
git init -q "$src"
git -C "$src" fetch -q --depth=1 https://github.com/heiher/hev-socks5-tunnel.git "$revision"
git -C "$src" checkout -q --detach FETCH_HEAD
[[ "$(git -C "$src" rev-parse HEAD)" == "$revision" ]]
git -C "$src" submodule update --init --recursive --jobs 4
git -C "$src" submodule status --recursive > "$out/submodules.txt"
if grep -Eq '^[^ ]' "$out/submodules.txt"; then echo 'Submodule revision mismatch' >&2; exit 1; fi
if [[ "$sdk" == macosx ]]; then
    git -C "$src" apply "$inputs/hev-tunnel.patch" "$inputs/hev-mtu4000-capability.patch" "$inputs/hev-stats-atomic.patch"
    git -C "$src/src/core" apply "$inputs/hev-socks5-core.patch"
    git -C "$src" apply "$inputs/hev-session-buffers.patch"
    git -C "$src" apply "$inputs/hev-tcp-nodelay.patch"
else
    git -C "$src" apply "$inputs/hev-session-buffers.patch" "$inputs/hev-stats-atomic.patch"
fi
probe_patch="$root/tool/fixtures/hev_tcp_churn_counters.patch"
git -C "$src" apply "$probe_patch"

cc="xcrun --sdk $sdk clang"
sdk_path="$(xcrun --sdk "$sdk" --show-sdk-path)"
export ZERO_AR_DATE=1
make -C "$src" -j4 PP="$cc" CC="$cc" CFLAGS="-target $target -isysroot $sdk_path" static > "$out/build.log" 2>&1 || {
    tail -60 "$out/build.log" >&2; exit 1;
}
library=libhev-socks5-tunnel.a
xcrun libtool -static -o "$slice/$library" "$src/bin/$library" "$src/third-part/lwip/bin/liblwip.a" \
    "$src/third-part/yaml/bin/libyaml.a" "$src/third-part/hev-task-system/bin/libhev-task-system.a"
[[ "$(xcrun lipo -archs "$slice/$library")" == "$arch" ]]
xcrun nm -gjU "$slice/$library" > "$out/exports.txt"
grep -Fxq _fv_hev_tcp_session_stats "$out/exports.txt"
if [[ "$sdk" == macosx ]]; then
    xcrun --sdk macosx clang -Wall -Wextra -Werror -I"$src/src" -I"$src/src/misc" -I"$src/src/core/include" \
        -I"$src/third-part/lwip/src/include" -I"$src/third-part/lwip/src/ports/include" \
        -I"$src/third-part/hev-task-system/include" "$root/tool/fixtures/hev_tcp_churn_counter_smoke.c" \
        "$slice/$library" -lresolv -o "$out/counter-smoke"
    "$out/counter-smoke"
fi
cp "$src/src/hev-main.h" "$slice/Headers/hev-socks5-tunnel.h"
cp "$inputs/module.modulemap" "$slice/Headers/"
{
    printf 'HEV %s\nproducer %s\ntarget %s\n' "$revision" "$producer" "$target"
    cat "$out/submodules.txt" "$inputs/SHA256SUMS"
    shasum -a 256 "$probe_patch" "$slice/$library"
} > "$out/build-info.txt"
