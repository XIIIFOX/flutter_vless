#!/usr/bin/env python3
"""Run the hosted Darwin TCP fixture through one owned VLESS REALITY/Vision peer."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile

import test_protocol_runtime_matrix as fixture


ROOT = Path(__file__).resolve().parents[1]
DESTINATION = '192.0.2.1'
HEAP_DOMAINS = 770_000
PRESERVE = ('CI', 'GITHUB_ACTIONS', 'GITHUB_REF', 'GITHUB_EVENT_NAME', 'RUNNER_ENVIRONMENT',
            'RUNNER_OS', 'RUNNER_ARCH')


def configurations(core, pressure, certificate_lifetime='1h'):
    used = set()
    origin, socks, server_port, decoy_port = [fixture.unused_port(socket.SOCK_STREAM, used) for _ in range(4)]
    cert, pin = fixture.certificate(core, lifetime=certificate_lifetime)
    case = next(case for case in fixture.CASES if case.name == 'vless-raw-reality-vision')
    server, client = fixture.peers(core, case, server_port, socks, origin, cert, pin, decoy_port)
    allow = {'type': 'field', 'ip': [f'{DESTINATION}/32'], 'port': '80', 'network': 'tcp'}
    server['outbounds'][0]['tag'] = 'owned-origin'
    server['outbounds'].insert(0, {'protocol': 'blackhole', 'tag': 'deny'})
    server['routing'] = {'rules': [dict(allow, outboundTag='owned-origin')]}
    server['log'] = {'loglevel': 'warning', 'access': ''}

    client['log'] = {'loglevel': 'none'}
    client['inbounds'] = [{
        'listen': fixture.LOOPBACK, 'port': socks, 'protocol': 'socks',
        'settings': {'auth': 'password', 'accounts': [{'user': 'soak-user', 'pass': 'soak-password'}]},
    }]
    client['outbounds'][0]['tag'] = 'owned-vision'
    client['outbounds'].insert(0, {'protocol': 'blackhole', 'tag': 'deny'})
    rules = [dict(allow, outboundTag='owned-vision')]
    if pressure:
        rules.append({'type': 'field', 'outboundTag': 'deny', 'domain': [
            f'full:entry-{i:06d}.gc-workload.fixture.invalid' for i in range(HEAP_DOMAINS)
        ]})
    client['routing'] = {'domainStrategy': 'AsIs', 'rules': rules}

    decoy = {'log': {'loglevel': 'warning'}, 'inbounds': [{
        'listen': fixture.LOOPBACK, 'port': decoy_port, 'protocol': 'http',
        'streamSettings': fixture.transport('raw', {}, {'certificates': [cert]}, ['h2']),
    }], 'outbounds': [{'protocol': 'blackhole'}]}
    return (origin, socks), client, server, decoy


def verify_runner():
    expected = {'CI': 'true', 'GITHUB_ACTIONS': 'true', 'GITHUB_EVENT_NAME': 'workflow_dispatch',
                'RUNNER_ENVIRONMENT': 'github-hosted', 'RUNNER_OS': 'macOS',
                'GITHUB_JOB': 'macos-intel-desktop-vpn-soak',
                'GITHUB_REF': 'refs/heads/fr/macos-connected-progress-cpu'}
    arches = {'X64': 'x86_64', 'ARM64': 'arm64'}
    if (any(os.environ.get(key) != value for key, value in expected.items()) or
            arches.get(os.environ.get('RUNNER_ARCH')) != os.uname().machine or os.geteuid() == 0):
        raise SystemExit('Run from the dedicated GitHub-hosted macOS Vision job')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--core', type=Path, required=True)
    parser.add_argument('--probe', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--profile', choices=('normal', 'pressure'), required=True)
    parser.add_argument('--shipped-runtime', action='store_true', help='Use the explicitly compiled published runtime fixture')
    parser.add_argument('--long-shipped-normal', action='store_true', help='Run one hour of the published normal profile')
    args = parser.parse_args()
    if args.long_shipped_normal and not args.shipped_runtime:
        parser.error('The long normal profile requires the published runtime fixture')
    verify_runner()
    core, probe, output = (path.resolve() for path in (args.core, args.probe, args.output))
    if f'Xray {fixture.VERSION} ' not in fixture.command(core, 'version'):
        raise SystemExit('The owned peer requires the pinned Xray')
    output.mkdir(mode=0o700)
    pressure = args.profile == 'pressure'
    long_normal = args.long_shipped_normal and not pressure
    if long_normal:
        duration, reconnect, deadline = 3600, 10, 3700
    elif args.shipped_runtime:
        duration, reconnect, deadline = (90, 10, 180) if pressure else (600, 10, 700)
    else:
        duration, reconnect, deadline = (2700, 10, 2800) if pressure else (30, 5, 90)

    with tempfile.TemporaryDirectory(prefix='macos-native-vision-') as scratch, ExitStack() as stack:
        private = Path(scratch)
        (origin, socks), client, server, decoy = configurations(core, pressure, '3h' if long_normal else '1h')
        client_path = private / 'client.json'
        with client_path.open('x') as stream:
            json.dump(client, stream, separators=(',', ':'))
        del client
        stack.enter_context(fixture.core_process(core, private, 'decoy', decoy))
        peer, _, _ = stack.enter_context(fixture.core_process(core, private, 'peer', server))
        command = ['sudo', '-n', '--preserve-env=' + ','.join(PRESERVE), '/usr/bin/python3',
                   str(ROOT / 'tool/run_apple_runtime_probe.py'), '--timeout', str(deadline), '--',
                   str(probe), '--owned-vision', str(client_path), str(origin), str(socks), args.profile]
        if long_normal:
            command.append('--long-shipped-normal')
        with (output / 'native-tcp-utun.log').open('xb') as log, subprocess.Popen(
                command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT) as child:
            for line in child.stdout:
                log.write(line)
                log.flush()
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
            probe_status = child.wait()
        peer_log = (private / 'peer.log').read_text(errors='replace')
        acceptances = len(re.findall(r'\baccepted tcp:192\.0\.2\.1:80(?=\s|$)', peer_log))
        peer_receipt = {'transport': 'vless-raw-reality-vision', 'inner_tls': False, 'profile': args.profile,
                        'synthetic_heap_domains': HEAP_DOMAINS if pressure else 0,
                        'owned_peer_verified_acceptances': acceptances, 'peer_alive_at_probe_exit': peer.poll() is None}
        (output / 'vision-peer.json').write_text(json.dumps(peer_receipt, indent=2) + '\n')
    runner_source = output.parent / 'runner.txt'
    (output / 'runner.txt').write_text(runner_source.read_text())
    summarize = [sys.executable, str(ROOT / 'tool/summarize_macos_native_tcp_utun.py'), str(output),
                 str(probe_status), str(duration), str(reconnect), '--vision', args.profile]
    if args.shipped_runtime:
        summarize.append('--shipped-runtime')
    if long_normal:
        summarize.append('--long-shipped-normal')
    subprocess.run(summarize, check=True)


if __name__ == '__main__':
    main()
