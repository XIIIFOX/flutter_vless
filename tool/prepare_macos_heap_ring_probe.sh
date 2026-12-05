#!/usr/bin/env bash
# Benchmark exactly the proposed producer, alongside the released r1 binary.
set -euo pipefail
dir="$PWD/build/default-runtime"
candidate="$PWD/build/hev-producer"
consumer="$PWD/build/consumer"
[[ "$(git -C "$candidate" rev-parse HEAD)" == "$HEV_PRODUCER" ]]
sha_file="$candidate/third_party/hev-macos-candidate/hev-session-buffers.patch"
test -s "$sha_file"
release="$dir/HevSocks5Tunnel.xcframework/macos-arm64_x86_64"
xray="$dir/XRay.xcframework/macos-arm64_x86_64"
bridge="$consumer/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift"
# Use the complete immutable candidate recipe. Prior runs retain r1 and
# the independent Nagle comparison for both architectures.
bash "$candidate/tool/build_macos_hev_candidate.sh" "$dir/hev-heap" "$release/Headers"
bash tool/test_macos_packet_bridge.sh "$dir/hev-heap/slice" --compile-native-tcp-utun "$xray" "$dir/tcp-heap" "$bridge"
xcrun lipo "$release/libhev-socks5-tunnel.a" -thin "$(uname -m)" -output "$dir/hev-original.a"
mkdir "$dir/objects-original" "$dir/objects-heap"
candidate_lib="$dir/hev-heap/slice/libhev-socks5-tunnel.a"
for v in original heap; do
    lib="$candidate_lib"; if [[ "$v" == original ]]; then lib="$dir/hev-original.a"; fi
    (cd "$dir/objects-$v"; ar -x "$lib" hev-socks5-session-tcp.o)
    if [[ "$(uname -m)" == x86_64 ]]; then
        xcrun llvm-objdump -dr --no-show-raw-insn "$dir/objects-$v/hev-socks5-session-tcp.o" > "$dir/objects-$v/disasm"
    fi
done
python3 - "$dir" "$sha_file" "$candidate_lib" "$HEV_PRODUCER" <<'PY'
import hashlib,json,platform,re,sys
from pathlib import Path
d,patch,lib=map(Path,sys.argv[1:4])
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
hashes={'published_lib':digest(d/'hev-original.a'),'heap_lib':digest(lib),'heap_patch':digest(patch),
        'published_probe':digest(d/'tcp/probe'),'heap_probe':digest(d/'tcp-heap/probe')}
assert hashes['published_lib']!=hashes['heap_lib'] and hashes['published_probe']!=hashes['heap_probe']
info={'sha256':hashes,'producer':sys.argv[4],'bridge_source':'release consumer','arch':platform.machine()}
if platform.machine()=='x86_64':
    checks={}
    for mode in ('original','heap'):
        text=(d/('objects-'+mode)/'disasm').read_text()
        body=re.search(r'<_hev_socks5_session_tcp_splice>:\n([\s\S]*?)(?=\n[0-9a-f]+ <|\Z)',text)
        assert body is not None,mode
        checks[mode]='____chkstk_darwin' in body.group(1)
    assert checks=={'original':True,'heap':False},checks
    info['tcp_splice_calls_darwin_stack_probe']=checks
(d/'heap-build.json').write_text(json.dumps(info,indent=2)+'\n')
PY
