import argparse
import contextlib
import http.server
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

parser = argparse.ArgumentParser(description='Verify the test-only iPhone loopback configurations using local pinned Xray')
parser.add_argument('--xray', required=True, type=Path)
parser.add_argument('--source-root', required=True, type=Path, help='Checkout after applying the 142 overlay and 146 delta')
args = parser.parse_args()
binary = args.xray.resolve(strict=True)
fixture = Path(__file__).resolve().parent
provisioner = fixture / 'prepare_owned_tls.py'
profile = args.source_root / 'ios/flutter_vless/Sources/flutter_vless_privacy/OwnedPerformanceProfile.swift'
os.umask(0o077)


class Sink(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def do_GET(self):
        self.server.requests += 1
        data = (self.server.node * 4096).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(data)
    def log_message(self, *_):
        pass


@contextlib.contextmanager
def start_origin(port, node):
    with http.server.ThreadingHTTPServer(('127.0.0.1', port), Sink) as server:
        server.node = node
        server.requests = 0
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def unused_port():
    with socket.socket() as reserve:
        reserve.bind(('127.0.0.1', 0))
        return reserve.getsockname()[1]


@contextlib.contextmanager
def core(config, listen):
    check = subprocess.run([binary, 'run', '-test', '-config', config], capture_output=True, timeout=6)
    if check.returncode: raise RuntimeError(f'{config.name}: {check.stdout[-800:]!r}')
    with subprocess.Popen([binary, 'run', '-config', config], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
        try:
            deadline = time.monotonic() + 4
            while True:
                if child.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError(f'{config.name}: could not start')
                try:
                    with socket.create_connection(('127.0.0.1', listen), timeout=.25):
                        break
                except OSError:
                    time.sleep(.04)
            yield
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def fetch(port, destination='198.18.0.10', target_port=18080):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=3) as conn, conn.makefile('rb') as reply:
            conn.sendall(b'\x05\x01\x00')
            assert reply.read(2) == b'\x05\x00'
            conn.sendall(b'\x05\x01\x00\x01' + ipaddress.IPv4Address(destination).packed + target_port.to_bytes(2, 'big'))
            initial = reply.read(4)
            if len(initial) != 4 or initial[1] != 0:
                return b''
            address_size = 4 if initial[3] == 1 else 16 if initial[3] == 4 else reply.read(1)[0]
            reply.read(address_size + 2)
            conn.sendall(b'GET /fv HTTP/1.1\r\nHost: 198.18.0.10:18080\r\nConnection: close\r\n\r\n')
            state = reply.readline()
            if b' 200 ' not in state:
                return b''
            while (line := reply.readline()) not in (b'\r\n', b''):
                pass
            return reply.read(8192)
    except (OSError, EOFError):
        return b''


def protocol_case(temp, mode, a, b):
    peer = temp / (mode + '.peer.json')
    client = temp / (mode + '.client.json')
    denied = temp / (mode + '.negative.json')
    socks = unused_port()
    for config in (client, denied):
        if config.is_file():
            obj = json.loads(config.read_text())
            obj['inbounds'][0]['port'] = socks
            config.write_text(json.dumps(obj))
    original_peer = json.loads(peer.read_text())
    listen_ports = {}
    used = {socks, a.server_port, b.server_port}
    for inbound in original_peer['inbounds']:
        assert inbound['listen'] == '127.0.0.1'
        port = unused_port()
        while port in used:
            port = unused_port()
        used.add(port)
        listen_ports[inbound['port']] = port
        inbound['port'] = port
    origin_ports = {'54830': a.server_port, '54832': b.server_port}
    for outbound in original_peer['outbounds']:
        if outbound['protocol'] != 'freedom':
            continue
        settings = outbound['settings']
        host, port = settings['redirect'].split(':')
        assert host == '127.0.0.1' and port == settings['finalRules'][0]['port']
        settings['redirect'] = f'{host}:{origin_ports[port]}'
        settings['finalRules'][0]['port'] = str(origin_ports[port])
    peer.write_text(json.dumps(original_peer))
    for config in (client, denied):
        if not config.is_file():
            continue
        obj = json.loads(config.read_text())
        for outbound in obj['outbounds']:
            if outbound['protocol'] == 'vless':
                endpoint, = outbound['settings']['vnext']
                assert endpoint['address'] == '127.0.0.1'
                endpoint['port'] = listen_ports[endpoint['port']]
        config.write_text(json.dumps(obj))
    with core(peer, listen_ports[54829]):
        with core(client, socks):
            successes = [fetch(socks) for _ in range(2 if mode.endswith('balancer') else 1)]
            expected = {b'a' * 4096, b'b' * 4096} if mode.endswith('balancer') else {b'a' * 4096}
            assert set(successes) == expected, (mode, list(map(len, successes)))
            count = a.requests + b.requests
            assert not fetch(socks, target_port=18081), mode
            assert not fetch(socks, destination='198.18.0.11'), mode
            assert a.requests + b.requests == count, mode
        if denied.is_file():
            count = a.requests + b.requests
            with core(denied, socks):
                assert not fetch(socks), mode
            assert a.requests + b.requests == count, mode
    print(mode, 'exact body/node(s), routing negatives blocked', ', wrong pin blocked' if denied.is_file() else '')


with tempfile.TemporaryDirectory() as work:
    temp = Path(work)
    generator = temp / 'loopback-configs'
    subprocess.run(['xcrun', 'swiftc', '-D', 'FLUTTER_VLESS_IOS_LOOPBACK_FIXTURE', str(profile),
                    str(fixture / 'loopback_tls_configs.swift'), '-o', str(generator)], check=True, timeout=30)
    subprocess.run([sys.executable, provisioner, binary, temp / 'temporary-tls-input.json'], check=True, stdout=subprocess.DEVNULL)
    subprocess.run([generator, temp], check=True)
    with start_origin(0, 'a') as first, start_origin(0, 'b') as second:
        for transport in ('raw', 'ws', 'xhttp', 'vision-tls', 'ws-tls', 'xhttp-h2-tls', 'vision-tls-balancer'):
            protocol_case(temp, transport, first, second)
