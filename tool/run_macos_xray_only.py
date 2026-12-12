#!/usr/bin/env python3
"""Measure only the embedded Vision client, using the verified Darwin fixture assets."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / 'tool'))
import run_macos_native_vision as vision

fixture = vision.fixture
HOST = '127.0.0.1'
BLOCK = 65536
RATE = 80
WINDOW = 5 * RATE
TAIL = b'\x7b' * (BLOCK - 8)
CLOCK = time.monotonic


def require(condition, description):
    if not condition:
        raise RuntimeError(description)


def local_only(origin, socks, client, server, decoy):
    for config in (client, server, decoy):
        inbound, = config['inbounds']
        require(inbound['listen'] == HOST, 'non-local listener')
    deny, vision_out = client['outbounds']
    deny_server, freedom = server['outbounds']
    sink, = decoy['outbounds']
    inbound = server['inbounds'][0]
    target = inbound['streamSettings']['realitySettings']['target']
    require(all(o['protocol'] == 'blackhole' for o in (deny, deny_server, sink))
            and client['inbounds'][0]['port'] == socks and vision.DESTINATION == '192.0.2.1'
            and vision_out['settings']['address'] == HOST and vision_out['settings']['port'] == inbound['port']
            and target == f"{HOST}:{decoy['inbounds'][0]['port']}" and freedom['protocol'] == 'freedom'
            and freedom['settings']['redirect'] == f'{HOST}:{origin}'
            and freedom['settings']['finalRules'] == [
                dict(action='allow', ip=[HOST + '/32'], port=str(origin), network='tcp'),
                dict(action='block', delay=0)], 'unexpected external route')


@contextmanager
def embedded(probe, tmp):
    with subprocess.Popen([str(probe)], cwd=tmp, env=fixture.child_env(), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as child:
        watchdog = threading.Timer(55, child.kill)
        watchdog.start()

        def request(command, stage=None):
            print(command, file=child.stdin, flush=True)
            for line in child.stdout:
                if line.startswith('XRAY_ONLY='):
                    row = json.loads(line.partition('=')[2])
                    require(row.pop('stage') == (stage or command), 'out-of-order process sample')
                    return row
            raise RuntimeError('embedded Xray exited before replying to ' + command)

        try:
            yield request
            require(child.wait(timeout=5) == 0, 'embedded process failed')
        finally:
            watchdog.cancel()
            watchdog.join()
            if child.poll() is None:
                child.kill()


def exact(sock, length):
    data = bytearray()
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        require(chunk, 'premature EOF')
        data.extend(chunk)
    return data


def handshake(sock, port):
    sock.settimeout(5)
    sock.connect((HOST, port))
    sock.sendall(b'\x05\x01\x02')
    require(exact(sock, 2) == b'\x05\x02', 'expected password auth')
    sock.sendall(b'\x01\x09soak-user\x0dsoak-password')
    require(exact(sock, 2) == b'\x01\x00', 'auth failed')
    sock.sendall(b'\x05\x01\x00\x01' + socket.inet_aton(vision.DESTINATION) + b'\x00\x50')
    require(exact(sock, 4) == b'\x05\x00\x00\x01', 'expected IPv4 CONNECT success')
    exact(sock, 6)


def block(i):
    return i.to_bytes(8, 'big') + TAIL


def generate(sock, start):
    digest = hashlib.sha256()
    delay = 0
    with sock:
        for i in range(2 * WINDOW):
            due = start + i / RATE
            wait = due - CLOCK()
            if wait > 0:
                time.sleep(wait)
            data = block(i)
            delay = max(delay, CLOCK() - due)
            sock.sendall(data)
            digest.update(data)
    return digest.hexdigest(), delay


def interval(before, after, count):
    span = after['uptime_s'] - before['uptime_s']
    user = after['user_s'] - before['user_s']
    system = after['system_s'] - before['system_s']
    return dict(window_s=span, verified_bytes=count, mbit_s=count * 8 / 1e6 / span,
                cpu_one_core_percent=(user + system) * 100 / span,
                system_cpu_one_core_percent=system * 100 / span, rss_bytes=after['rss_bytes'])


def transfer(request, phase, listener, socks):
    start = CLOCK()
    ready = request('start', 'ready')
    require(ready['policy'] == 'gogc=100 gomemlimit_bytes=201326592'
            and ready['version'] == fixture.VERSION, 'wrong Xray runtime')
    started = CLOCK()
    nonce = ('owned-darwin-fixture-' + phase).encode()
    digest = hashlib.sha256()
    windows = []
    with socket.socket() as client, ThreadPoolExecutor(max_workers=1) as sender:
        handshake(client, socks)
        previous = CLOCK()
        client.sendall(nonce)
        origin, peer = listener.accept()
        with origin:
            origin.settimeout(5)
            require(peer[0] == HOST and exact(origin, len(nonce)) == nonce, 'wrong origin')
            samples = [request('sample')]
            bulk = CLOCK()
            future = sender.submit(generate, origin, bulk)
            gap = 0
            for i in range(2 * WINDOW):
                data = exact(client, BLOCK)
                require(data == block(i), f'payload mismatch at block {i}')
                digest.update(data)
                now = CLOCK()
                if i == 0:
                    first = now
                gap = max(gap, now - previous)
                previous = now
                if (i + 1) % WINDOW == 0:
                    samples.append(request('sample'))
                    windows.append(interval(samples[-2], samples[-1], WINDOW * BLOCK))
            eof = client.recv(1) == b''
            ended = CLOCK()
            expected, delay = future.result(timeout=5)
    request('stop', 'stopped')
    require(all(s['go_runtime']['gogc'] == 100 and s['go_runtime']['memory_limit_bytes'] == 192 * 1024**2
                for s in samples), 'unexpected memory policy')
    measurement = interval(samples[0], samples[-1], 2 * WINDOW * BLOCK)
    return dict(phase=phase, **ready, **measurement, windows=windows, samples=samples, eof=eof,
                origin_sha256=expected, client_sha256=digest.hexdigest(), max_origin_delay_s=delay,
                core_start_ms=(started - start) * 1000, phase_start_to_bulk_ms=(bulk - start) * 1000,
                phase_start_to_first_verified_block_ms=(first - start) * 1000,
                last_block_to_eof_ms=(ended - previous) * 1000, maximum_verified_progress_gap_s=gap,
                qualified=eof and expected == digest.hexdigest() and gap < 1
                and abs(measurement['mbit_s'] - 41.94304) <= 0.4194304)


def main(output):
    vision.verify_runner()
    require(os.environ['GITHUB_JOB'] == 'macos-released-default', 'wrong job')
    core = output / 'peer'
    require(f'Xray {fixture.VERSION} ' in fixture.command(core, 'version'), 'wrong peer')
    plugin = Path('packages/flutter_vless_macos/macos')
    framework = output / 'XRay.xcframework'
    if not framework.is_dir():
        framework = ROOT / 'build/consumer' / plugin / 'XRay.xcframework'
    lib = framework / 'macos-arm64_x86_64/libXRay.a'
    receipt = output / 'xray-only.json'
    report = dict(scope='embedded Xray only, external TCP generator and client, no HEV or utun',
                  runner_arch=os.uname().machine, lib_sha256=hashlib.sha256(lib.read_bytes()).hexdigest(),
                  peer_sha256=hashlib.sha256(core.read_bytes()).hexdigest(), phases=[], qualified=False)
    try:
        with tempfile.TemporaryDirectory(prefix='xray-only-') as name, socket.socket() as listener:
            private = Path(name)
            probe = private / 'probe'
            subprocess.run(['xcrun', 'swiftc', '-O', '-parse-as-library', '-I',
                            str(plugin / 'flutter_vless_macos/Sources/CXRay/include'), '-lresolv', str(lib),
                            str(Path(__file__).with_name('macos_xray_only.swift')), '-o', str(probe)], check=True)
            (origin, socks), client, server, decoy = vision.configurations(core, False)
            local_only(origin, socks, client, server, decoy)
            listener.settimeout(5)
            listener.bind((HOST, origin))
            listener.listen()
            (private / 'client.json').write_text(json.dumps(client, separators=(',', ':')))
            with fixture.core_process(core, private, 'decoy', decoy), \
                    fixture.core_process(core, private, 'peer', server) as (peer, _, _), \
                    embedded(probe, private) as request:
                for phase in ('first_connection', 'reconnected'):
                    row = transfer(request, phase, listener, socks)
                    report['phases'].append(row)
                    print(phase, json.dumps(row['windows']), flush=True)
                log = (private / 'peer.log').read_text(errors='replace')
                accepts = len(re.findall(r'\baccepted tcp:192\.0\.2\.1:80(?=\s|$)', log))
                report['owned_peer_verified_acceptances'] = accepts
                require(peer.poll() is None and accepts == 2, 'expected two owned Vision connections')
        require(all(row['qualified'] for row in report['phases']), 'transfer checks failed')
        report['qualified'] = True
    finally:
        receipt.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
