#!/usr/bin/env bash
# One experimental HEV archive, both configured MTUs. Only owned loopback sockets.
set -euo pipefail
[[ "$#" == 4 && "${GITHUB_ACTIONS:-}" == true && "${RUNNER_OS:-}" == macOS ]] || {
  echo "Requires macOS Actions and HEV_SLICE XRAY_SLICE BRIDGE OUTPUT" >&2
  exit 2
}
slice=$1
xray=$2
bridge=$3
out=$4
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
mkdir -p "$out"
tmp="$(mktemp -d "${RUNNER_TEMP:-/tmp}/mtu-udp.XXXXXXXX")"
trap 'rm -rf "$tmp"' EXIT

# Keep the release probe and the TCP build unmodified. Use its exact UDP parser,
# loopback peer, authenticated SOCKS relay and worker lifecycle.
python3 - "$root/tool/fixtures/macos_embedded_udp_probe.swift" "$tmp/UDP.swift" "${UDP_BATCH:-10}" <<'PY'
from pathlib import Path
import os
import sys
src, target = map(Path, sys.argv[1:3])
text = src.read_text()
def replace(old, new):
    global text
    if text.count(old) != 1:
        raise ValueError(f"Unexpected UDP probe anchor: {old}")
    text = text.replace(old, new)

replace('let limit = family == AF_INET6 ? 3952 : 3972', r'''let maximum = hev_socks5_tunnel_flutter_vless_max_mtu()
        print("HEV_MAX_MTU=\(maximum)")
        guard maximum == 8000, let mtu = Int(ProcessInfo.processInfo.environment["FV_UDP_MTU"] ?? ""),
              mtu == 4000 || mtu == 8000 else { throw ProbeError("unexpected MTU capability or input") }
        let limit = mtu - (family == AF_INET6 ? 48 : 28)''')
replace('payload exceeds MTU 4000', 'payload exceeds configured MTU')
replace('MTU=4000 REQUEST=', r'MTU=\(mtu) REQUEST=')
replace('flow: flow, mtu: 4000', 'flow: flow, mtu: mtu')
replace('          mtu: 4000', r'          mtu: \(mtu)')
if sys.argv[3] == '5':
    replace('          task-stack-size: 86016', '          task-stack-size: 86016\n          udp-copy-buffer-nums: 5')
elif sys.argv[3] != '10':
    raise ValueError('Unexpected UDP batch size')
replace('try flow.send(udpPacket(from: source, to: target, payload: request), family: family)', r'''let packet = udpPacket(from: source, to: target, payload: request)
        let oversize = udpPacket(from: source, to: target, payload: request + [0])
        guard packet.count == mtu, oversize.count == mtu + 1,
              let frame = TunnelPacketBridge.encode(oversize, family: family, mtu: mtu + 1),
              TunnelPacketBridge.encode(oversize, family: family, mtu: mtu) == nil,
              TunnelPacketBridge.decode(frame, mtu: mtu) == nil else {
            throw ProbeError("bridge MTU boundary mismatch")
        }
        print("BRIDGE_REJECTED_BYTES=\(oversize.count)")
        try flow.send(packet, family: family)''')
replace('guard received == reply else', 'guard response.count == mtu, received == reply else')
if os.environ.get('UDP_TRAINS') == '1':
    anchor = '        print("PASS embedded UDP mode='
    train = (src.parent/'intel_attribution/mtu_train.swift').read_text()
    replace(anchor, train.rstrip() + '\n' + anchor)
target.write_text(text)
PY
xcrun swiftc -O -parse-as-library \
  -I "$slice/Headers" -L "$slice" -lhev-socks5-tunnel \
  -D MACOS_HEV_XRAY -D MACOS_HEV_DESKTOP_MEMORY -D MACOS_HEV_EMBEDDED_UDP_PROBE \
  -I "$root/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/CXRay/include" \
  -lresolv "$xray/libXRay.a" "$bridge" "$root/tool/fixtures/macos_packet_bridge_probe.swift" \
  "$tmp/UDP.swift" -o "$tmp/probe"

python3 - "$root" "$tmp/probe" "$out" "$slice" "$xray" "$bridge" <<'PY'
from pathlib import Path
import hashlib, json, os, subprocess, sys
root, probe, out, hev, xray, bridge = map(Path, sys.argv[1:])
paths = [hev/'libhev-socks5-tunnel.a', xray/'libXRay.a', bridge, probe]
rows = []
result = {'scope': 'one experimental HEV archive, loopback, synthetic packet flow',
          'udp_batch': int(os.environ.get('UDP_BATCH', '10')),
          'sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
          'expected_hev_max_mtu': 8000, 'cases': rows, 'passed': False}
trains = os.environ.get('UDP_TRAINS') == '1'
stem = f"mtu-udp-batch-{result['udp_batch']}" if trains else 'mtu-udp'
report = out/(stem+'.json')
for mtu in (4000, 8000):
    for mode in ('ipv4', 'ipv6', 'fakedns', 'fakedns6'):
        size = mtu - (48 if mode.endswith('6') else 28)
        log = out/f'{stem}-{mtu}-{mode}.log'
        run = subprocess.run([sys.executable, root/'tool/run_apple_runtime_probe.py', '--timeout', '30',
                              '--', probe, mode, str(size), str(size)],
                             env=dict(os.environ, FV_UDP_DESKTOP='1', FV_UDP_MTU=str(mtu)),
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        log.write_text(run.stdout)
        print(run.stdout, flush=True)
        checks = [f'CORE=26.11.9 MODE={mode} MTU={mtu} REQUEST={size} REPLY={size}',
                  'HEV_MAX_MTU=8000', 'UDP_POLICY=gogc=100 gomemlimit_bytes=201326592',
                  f'BRIDGE_REJECTED_BYTES={mtu+1}',
                  f'PASS embedded UDP mode={mode} exact request={size} exact reply={size} transport checksums and reverse tuple']
        missing = [line for line in checks if line not in run.stdout.splitlines()]
        measurements = {}
        if trains:
            records = [json.loads(line.split('=', 1)[1]) for line in run.stdout.splitlines()
                       if line.startswith('FV_UDP_TRAIN=')]
            if len(records) == 1:
                measurements = records[0]
            if (measurements.get('bursts') != 64 or measurements.get('sent') != 768 or
                    measurements.get('received') != 768 or measurements.get('bytes_each_direction') != 979200
                    or measurements.get('origin_received') != 768 or measurements.get('origin_sent') != 768
                    or measurements.get('seconds', 0) <= 0):
                missing.append('full UDP burst coverage')
        rows.append(dict(mode=mode, mtu=mtu, request_bytes=size, reply_bytes=size,
                         train=measurements,
                         log=log.name, status=run.returncode, missing=missing,
                         passed=run.returncode == 0 and not missing))
        result['passed'] = len(rows) == 8 and all(x['passed'] for x in rows)
        report.write_text(json.dumps(result, indent=2) + '\n')
sys.exit(0 if result['passed'] else 1)
PY
