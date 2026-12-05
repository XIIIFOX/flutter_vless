#!/usr/bin/env bash
# Only change the accepted lwIP session PCB. Keep the binary selected by the Example intact.
set -euo pipefail
dir="$PWD/build/default-runtime"
consumer="$PWD/build/consumer"
recipe="$dir/candidate-producer"
published="$(find "$dir/packages/artifacts" -path '*/HevSocks5Tunnel.xcframework/macos-arm64_x86_64' -type d)"
test -d "$published"
mkdir -p "$recipe/tool" "$recipe/third_party/hev-macos-candidate"
python3 - "$consumer" "$recipe" "$dir/hev-macos-v2.15.0-r1.json" <<'PY'
import hashlib, json, shutil, sys
from pathlib import Path
repo, scratch, manifest = map(Path, sys.argv[1:])
inputs = json.loads(manifest.read_text())['source_sha256']
for name in ['tool/build_macos_hev_candidate.sh',*['third_party/hev-macos-candidate/'+p for p in
             ('hev-tunnel.patch','hev-socks5-core.patch','hev-stats-atomic.patch','hev-mtu4000-capability.patch')]]:
    source = repo / name
    assert hashlib.sha256(source.read_bytes()).hexdigest() == inputs[name], name
    shutil.copyfile(source, scratch / name)
PY
patch=tool/fixtures/macos_hev_nagle_disable.patch
cat "$patch" >> "$recipe/third_party/hev-macos-candidate/hev-tunnel.patch"
bash "$recipe/tool/build_macos_hev_candidate.sh" "$dir/hev-nodelay" "$published/Headers"
grep -Fx '    tcp_nagle_disable (pcb);' "$dir/hev-nodelay/source/src/hev-socks5-session-tcp.c"
baseline="$dir/hev-published.a"
xcrun lipo "$published/libhev-socks5-tunnel.a" -thin "$(uname -m)" -output "$baseline"
if cmp -s "$baseline" "$dir/hev-nodelay/slice/libhev-socks5-tunnel.a"; then
    echo "The control and candidate HEV archive unexpectedly match" >&2
    exit 1
fi
plugin="$consumer/packages/flutter_vless_macos/macos"
bash tool/test_macos_packet_bridge.sh "$dir/hev-nodelay/slice" --compile-native-tcp-utun \
    "$plugin/XRay.xcframework/macos-arm64_x86_64" "$dir/tcp-nodelay" \
    "$plugin/flutter_vless_macos/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift"
python3 - "$dir" "$patch" <<'PY'
from pathlib import Path
import hashlib,json,sys
d,patch=map(Path,sys.argv[1:])
files={'candidate_patch':patch,'published_hev_slice':d/'hev-published.a','candidate_hev_slice':d/'hev-nodelay/slice/libhev-socks5-tunnel.a',
       'published_probe':d/'tcp/probe','candidate_probe':d/'tcp-nodelay/probe'}
(d/'hev-nagle-provenance.json').write_text(json.dumps({s:hashlib.sha256(p.read_bytes()).hexdigest() for s,p in files.items()},indent=2)+'\n')
PY
