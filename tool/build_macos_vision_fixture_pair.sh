#!/usr/bin/env bash
# Build the baseline and cursor variant from one prepared Xray 26.11.9 source tree.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
core="$(cd "${1:?Pass the Core prepared by the pinned Apple SDK builder}" && pwd)"
output="${2:?Pass a new output directory}"
[[ "$(go env GOVERSION)" == go1.27.3 ]]
mkdir -p "$(dirname "$output")"
mkdir "$output"
output="$(cd "$output" && pwd)"

# Both executables are built from disposable copies using identical flags.
for role in legacy cursor; do
    ditto "$core" "$output/$role"
done
patch_file="$root/third_party/xray-vision-record-cursor.patch"
(cd "$output/cursor" && patch --dry-run --batch -p1 < "$patch_file" && patch --batch -p1 < "$patch_file")

export GOWORK=off
unset GOFLAGS
(cd "$output/cursor" && go test -mod=readonly ./proxy -run '^TestIsCompleteRecord' -count=1 -v) | tee "$output/record-tests.log"
for role in legacy cursor; do
    (cd "$output/$role" && go build -mod=readonly -buildvcs=false -trimpath '-ldflags=-s -w' -gcflags=all=-l=4 \
        -o "$output/xray-$role" ./main)
    "$output/xray-$role" version | grep -Fx 'Xray 26.11.9 (Xray, Penetrates Everything.) 676eaf6 (go1.27.3 darwin/'"$(go env GOARCH)"')'
    go version -m "$output/xray-$role" > "$output/xray-$role-build.txt"
done
shasum -a 256 "$patch_file" "$output/xray-legacy" "$output/xray-cursor" | tee "$output/checksums.txt"
