#!/usr/bin/env python3
"""Reproduce the temporary test app delegate. Never build, sign or install it."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
HISTORY = 'b07c2e312953e4d4ddf2e4baa667a80fb6491ded'
APP = 'example/ios/Runner/AppDelegate.swift'
PROFILE = 'ios/flutter_vless/Sources/flutter_vless_privacy/OwnedPerformanceProfile.swift'
PATCHES = ('142', '146-delta', '154-udp-delta', '154-go-delta', '156-attribution-delta',
           '157-flows-delta', '159-sender-delta', '161-sender')
HOST = 'e75292af1c486475718db0a82a6f8e6785a00cb3d293cf1885e6948f4650322a'
MULTI = '1377bf774fd8bcde93199a4c08d4a93f826229b6a479c26993cd8c561ad3b27c'


def historical(path):
    return subprocess.check_output(['git', 'show', HISTORY + ':' + path], cwd=ROOT)


def build(tcp_controls):
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        if ROOT in work.resolve().parents:
            raise ValueError('Use a temporary directory outside the checkout')
        (work / APP).parent.mkdir(parents=True)
        (work / APP).write_bytes(historical(APP))

        def patch(data, *allowed):
            subprocess.run(['git', 'apply', '--whitespace=nowarn',
                            *['--include=' + path for path in allowed], '-'],
                           input=data, cwd=work, check=True)

        for step in PATCHES:
            patch(historical(f'tool/fixtures/ios-owned-profile-{step}.patch'), APP, PROFILE)
        # Retain the historical profile types. The measurement uses only
        # the 161 sender. No internal sampler or provider overlay is applied.
        patch(historical('tool/fixtures/ios-owned-profile-161-sampling.patch'), PROFILE)
        output = work / 'AppDelegate.swift'
        output.write_bytes((work / APP).read_bytes() + b'\n' + (work / PROFILE).read_bytes())
        patch((HERE / 'release-driver.patch').read_bytes(), output.name)
        data = output.read_bytes()
        if tcp_controls:
            data = data.replace(b'guard phase == .loopbackUDP, let localServer = peer,',
                                b'guard [.loopbackUDP, .loopbackSmoke, .loopbackReconnect, '
                                b'.loopbackBalancer].contains(phase), let localServer = peer,')
        if hashlib.sha256(data).hexdigest() != (MULTI if tcp_controls else HOST):
            raise ValueError('Unexpected device fixture source')
        return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--tcp-controls', action='store_true')
    args = parser.parse_args()
    data = build(args.tcp_controls)
    with args.destination.open('xb') as handle:
        handle.write(data)
