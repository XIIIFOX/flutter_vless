#!/usr/bin/env python3
"""Check the iOS Example's linked provider without launching a VPN."""
import argparse
import hashlib
from pathlib import Path
import plistlib
import re
import subprocess


def check(app, published):
    extension = app / 'PlugIns/XrayTunnel.appex'
    builds = [plistlib.loads((directory / 'Info.plist').read_bytes())['CFBundleVersion']
              for directory in (app, extension)]
    if not builds[0] or builds[0] != builds[1]:
        raise ValueError('Example and extension build numbers differ')
    binary = extension / 'XrayTunnel.debug.dylib'
    if not binary.exists():
        binary = extension / 'XrayTunnel'
    symbols = subprocess.check_output(['xcrun', 'nm', '-m', binary], text=True).splitlines()
    enable = 'XRayEnablePacketTunnelUDPV1'
    required = ['XRaySetMemoryLimit', 'hev_socks5_tunnel_flutter_vless_udp_recovery', 'flv_udp_receiver_v1']
    if not published:
        required.append(enable)
    for name in required:
        matches = [line for line in symbols if line.endswith(' _' + name)]
        weak = published and name == 'flv_udp_receiver_v1'
        if len(matches) != 1 or '(__TEXT,__text)' not in matches[0] or ('weak' in matches[0]) != weak:
            raise ValueError('Unexpected packet tunnel binding for ' + name)
    # Gomobile may link every wrapper. Require a call from the actual provider.
    targets = set()
    with subprocess.Popen(['xcrun', 'otool', '-tvV', binary], stdout=subprocess.PIPE) as proc:
        for line in proc.stdout:
            m = re.search(rb'\sbl?\s+_(XRaySetMemoryLimit|XRayEnablePacketTunnelUDPV1)\s*$', line)
            if m:
                targets.add(m[1].decode())
        if proc.wait():
            raise ValueError('Could not inspect provider call sites')
    if 'XRaySetMemoryLimit' not in targets or (enable in targets) == published:
        raise ValueError('Provider did not select the expected runtime')
    print('PASS build', builds[0], 'published' if published else 'candidate',
          'provider SHA-256', hashlib.sha256(binary.read_bytes()).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path)
    parser.add_argument('--published', action='store_true')
    args = parser.parse_args()
    check(args.app, args.published)
