#!/usr/bin/env bash
# Offline local loopback A/B. The caller supplies the pinned Go toolchain,
# a file-only source of pre-cached modules and a fresh output directory.
set -euo pipefail
[[ $# == 3 ]] || { echo "usage: $0 GO_ROOT MODULE_DOWNLOAD_CACHE NEW_OUTPUT" >&2; exit 2; }
here="$(cd "$(dirname "$0")" && pwd -P)"
export GOROOT="$(cd "$1" && pwd -P)"
export PATH="$GOROOT/bin:$PATH"
export GOTOOLCHAIN=local GOTELEMETRY=off GOWORK=off GOENV=off GOSUMDB=off CGO_ENABLED=0
export GOPROXY="$(python3 -B -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve(strict=True).as_uri())' "$2")"
mkdir "$3"
cd "$3"
export GOCACHE="$PWD/cache" GOMODCACHE="$PWD/modules" TMPDIR="$PWD/tmp"
mkdir "$TMPDIR"
[[ "$(go version)" == 'go version go1.27.3 darwin/arm64' ]] || { echo 'Expected Go 1.27.3 darwin/arm64' >&2; exit 1; }
go version >build-info.txt
cp "$here/probe.go.in" probe.go
cp "$here/go.mod.in" go.mod
cp "$here/go.sum.in" go.sum
go mod download
cmp "$here/go.sum.in" go.sum
go mod verify
python3 -B "$here/prepare.py"
go build -mod=readonly -p 4 -o probe probe.go
shasum -a 256 probe.go go.mod go.sum utls/conn.go probe >>build-info.txt
for arm in 0 16384 16384 0 16384 0 0 16384; do
    ./probe "$arm" 10 | tee -a trials.jsonl
done
python3 -B "$here/report.py" trials.jsonl | tee summary.txt
