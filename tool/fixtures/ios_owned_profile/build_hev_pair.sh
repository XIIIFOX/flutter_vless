#!/usr/bin/env bash
# Offline, diagnostic builds only. Pass a local HEV Git checkout with the
# pinned submodule objects and a NEW output directory. Example:
# bash tool/fixtures/ios_owned_profile/build_hev_pair.sh \
#   build/hev-churn-local-ios/source build/dec16-udp/hev
set -euo pipefail

[[ $# == 2 ]] || { echo "usage: $0 HEV_CHECKOUT NEW_OUTPUT_DIR" >&2; exit 2; }
root="$(cd "$(dirname "$0")/../../.." && pwd -P)"
repo="$(cd "$1" && pwd -P)"
mkdir "$2"
out="$(cd "$2" && pwd -P)"
patches="$root/third_party/hev-macos-candidate"
fixtures="$root/tool/fixtures"
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL= GIT_NO_REPLACE_OBJECTS=1
export PYTHONDONTWRITEBYTECODE=1 ZERO_AR_DATE=1
export TMPDIR="$out/tmp" CLANG_MODULE_CACHE_PATH="$out/clang-cache"
mkdir "$TMPDIR" "$out/control" "$out/drain"
sdk="$(xcrun --sdk iphoneos --show-sdk-path)"
target=arm64-apple-ios12.0 # Same deployment target as the 5.15.0 arm64 slice.
rev=00c7eb9ad7ca381b0f1fee880abc1077fe9b93be
control="$out/control/source"
mkdir "$control"

# Never reuse the checkout's working files, generated objects or local patches.
export_tree() {
    local src="$1" sha="$2" dest="$3"
    [[ "$(git -C "$src" rev-parse --show-toplevel)" == "$src" ]]
    [[ "$(git -C "$src" rev-parse --verify "$sha^{commit}")" == "$sha" ]]
    git -C "$src" archive "$sha" | tar -xf - -C "$dest"
}
export_tree "$repo" "$rev" "$control"
echo "$rev HEV" > "$out/revisions.txt"
while read -r sha name; do
    [[ "$(git -C "$repo" rev-parse "$rev:$name")" == "$sha" ]]
    export_tree "$repo/$name" "$sha" "$control/$name"
    echo "$sha $name" >> "$out/revisions.txt"
done <<'REVS'
ee0f24505d344f14b14624fa2249e6ccfaed138b src/core
8d83bbbf79557138726c8ee5a5fae99cbb978d61 third-part/hev-task-system
8c69dfbe537835d5f2a5fd8c08c859f667b108ea third-part/lwip
efa36117a8646d26d12b58e05bac472d7854a70d third-part/yaml
REVS

# Mirror tool/build_macos_hev_candidate.sh --r2-udp. Keep git apply outside
# the enclosing worktree, including the nested src/core directory.
apply_patch_file() {
    local src="$1" patch="$patches/$2.patch"
    GIT_CEILING_DIRECTORIES="$out" git -C "$src" apply --no-index "$patch"
    (cd "$patches" && shasum -a 256 "$2.patch") >> "$out/inputs.sha256"
}
for p in hev-tunnel hev-mtu4000-capability hev-stats-atomic; do
    apply_patch_file "$control" "$p"
done
apply_patch_file "$control/src/core" hev-socks5-core
for p in hev-session-buffers hev-tcp-nodelay hev-udp-interrupted hev-udp-mapdns; do
    apply_patch_file "$control" "$p"
done
drain="$out/drain/source"
cp -R "$control" "$drain"
(cd "$fixtures/intel_attribution" && shasum -a 256 udp_drain.py instrument.py) >> "$out/inputs.sha256"
python3 -B "$fixtures/intel_attribution/udp_drain.py" "$drain"
diff -u "$control/src/hev-socks5-session-udp.c" "$drain/src/hev-socks5-session-udp.c" \
    > "$out/drain.diff" || [[ $? == 1 ]]
[[ -s "$out/drain.diff" ]]
diff -qr -x hev-socks5-session-udp.c "$control" "$drain"
bash "$fixtures/hev-udp/run.sh" "$control"
bash "$fixtures/hev-udp/run.sh" "$drain"
python3 -B "$fixtures/intel_attribution/test_udp_drain.py" "$drain"
{
    cat "$out/revisions.txt"
    xcrun --sdk iphoneos clang --version
    xcrun --sdk iphoneos --show-sdk-version
    echo "$target"
} > "$out/build-info.txt"

for arm in control drain; do
    folder="$out/$arm"
    src="$folder/source"
    lib="$folder/libhev-socks5-tunnel.a"
    cc='xcrun --sdk iphoneos clang'
    make -C "$src" -j4 REV_ID=00c7eb9 PP="$cc" CC="$cc" \
        CFLAGS="-target $target -isysroot $sdk" static > "$folder/build.log" 2>&1 ||
        { tail -40 "$folder/build.log" >&2; exit 1; }
    xcrun libtool -no_warning_for_no_symbols -static -o "$lib" "$src/bin/libhev-socks5-tunnel.a" \
        "$src/third-part/lwip/bin/liblwip.a" "$src/third-part/yaml/bin/libyaml.a" \
        "$src/third-part/hev-task-system/bin/libhev-task-system.a"
    file "$lib"
    [[ "$(xcrun lipo -archs "$lib")" == arm64 ]]
    xcrun nm -gjU "$lib" > "$folder/exports.txt"
    for symbol in _hev_socks5_tunnel_main_from_str _hev_socks5_tunnel_quit \
        _hev_socks5_tunnel_stats _hev_socks5_tunnel_flutter_vless_max_mtu; do
        grep -qx "$symbol" "$folder/exports.txt"
    done
    xcrun ar -t "$lib" | grep -v '^__\.SYMDEF' > "$folder/members.txt"
    xcrun otool -l "$lib" | awk -v n="$(wc -l < "$folder/members.txt")" '
        $1=="platform" && ($2==2 || $2=="IOS") { ios++ }
        $1=="minos" && $2=="12.0" { minos++ }
        END { print n+0, "objects,", ios+0, "iPhoneOS,", minos+0, "min 12.0"
              exit !(n && n == ios && n == minos) }'
    (cd "$src" && find . -name "*.o" -type f | LC_ALL=C sort | xargs shasum -a 256) > "$folder/objects.sha256"
done
cmp "$out/control/members.txt" "$out/drain/members.txt"
cmp "$out/control/exports.txt" "$out/drain/exports.txt"
for arm in control drain; do
    grep -v '  ./build/hev-socks5-session-udp.o$' "$out/$arm/objects.sha256" > "$out/$arm/common.sha256"
done
cmp "$out/control/common.sha256" "$out/drain/common.sha256"
! cmp -s "$control/build/hev-socks5-session-udp.o" "$drain/build/hev-socks5-session-udp.o" || exit 1
(cd "$out" && shasum -a 256 {control,drain}/libhev-socks5-tunnel.a | tee SHA256SUMS)
