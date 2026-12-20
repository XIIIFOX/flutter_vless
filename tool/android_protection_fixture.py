#!/usr/bin/env python3
"""Loopback-only SOCKS fixture for native Android UID/FD regression tests.

It never connects to a requested destination. The emulator accesses the host
loopback as 10.0.2.2; all host-UID requests target unroutable documentation IPs.
"""
import socket
import socketserver
import threading
import time
import select
import struct
import ipaddress
import argparse
import collections
import json
import re
from urllib.parse import parse_qs, urlsplit

RELAY_READINESS = False
SOAK_PAYLOAD = None

MARKER = b"flutter-vless-protected-host"
DIRECT_EVENTS = collections.deque(maxlen=512)
DIRECT_LOCK = threading.Lock()

def exact(sock, count):
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise EOFError()
        data += chunk
    return data

def send_sustained(sock, duration, payload, *, token=None, on_progress=None):
    total = duration * 5 * len(payload)
    witness = b"" if token is None else b"X-Fixture-Token: " + token.encode("ascii") + b"\r\n"
    sock.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: " +
                 str(total).encode() + b"\r\n" + witness + b"\r\n")
    start = time.monotonic()
    for index in range(1, duration * 5 + 1):
        time.sleep(max(0, start + index / 5 - time.monotonic()))
        try:
            sock.sendall(payload)
        except OSError as error:
            if token is not None:
                # A failed sendall may have sent a partial block.
                sent = (index - 1) * len(payload)
                elapsed = time.monotonic() - start
                print(f"SUSTAINED SEND FAILED completeBytes={sent} elapsedSeconds={elapsed:.3f} "
                      f"error={type(error).__name__} errno={error.errno}", flush=True)
            raise
        if on_progress is not None:
            on_progress(index * len(payload))
        if index % 50 == 0:
            print("SUSTAINED SENT bytes=" + str(index * len(payload)), flush=True)

class Socks(socketserver.BaseRequestHandler):
    def handle(self):
        sock = self.request
        sock.settimeout(30)
        try:
            version, count = exact(sock, 2)
            assert version == 5
            exact(sock, count)
            sock.sendall(b"\x05\x00")
            version, command, _, atyp = exact(sock, 4)
            size = {1: 4, 4: 16}.get(atyp)
            if atyp == 3:
                size = exact(sock, 1)[0]
            raw_address = exact(sock, size)
            port = int.from_bytes(exact(sock, 2), "big")
            destination = raw_address.decode() if atyp == 3 else str(ipaddress.ip_address(raw_address))
            sock.sendall(b"\x05\x00\x00\x01\x0a\x00\x02\x02" + (18082).to_bytes(2, "big"))
            if command == 3:
                while sock.recv(1024):
                    pass
            elif command == 1:
                if RELAY_READINESS and port == 53:
                    query = exact(sock, int.from_bytes(exact(sock, 2), "big"))
                    answer = dns_answer(query)
                    sock.sendall(len(answer).to_bytes(2, "big") + answer)
                    return
                if RELAY_READINESS and destination != "192.0.2.99" and not (destination in ("10.0.2.2", "proxy-site.invalid") and port == 18083):
                    with socket.create_connection((destination, port), 10) as upstream:
                        while True:
                            readable, _, _ = select.select([sock, upstream], [], [], 20)
                            if not readable:
                                return
                            for source in readable:
                                chunk = source.recv(16384)
                                if not chunk:
                                    return
                                (upstream if source is sock else sock).sendall(chunk)
                    return
                data = b""
                while b"\r\n\r\n" not in data and len(data) < 8192:
                    chunk = sock.recv(1024)
                    if not chunk:
                        return
                    data += chunk
                if SOAK_PAYLOAD is not None and destination == "10.0.2.2" and port == 18083:
                    request_line = data.split(b"\r\n", 1)[0]
                    match = re.fullmatch(rb"GET /bulkstream/([0-9]{2,3}) HTTP/1.1", request_line)
                    if match and 10 <= (duration := int(match[1])) <= 600:
                        send_sustained(sock, duration, SOAK_PAYLOAD)
                        return
                sock.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: " + str(len(MARKER)).encode() + b"\r\n\r\n" + MARKER)
                print("TCP proxied host request", flush=True)
        except (EOFError, OSError):
            pass

def dns_answer(query):
    offset = 12
    labels = []
    while query[offset]:
        size = query[offset]
        labels.append(query[offset + 1:offset + 1 + size].decode("ascii"))
        offset += size + 1
    offset += 1
    kind, cls = struct.unpack("!HH", query[offset:offset + 4])
    question = query[12:offset + 4]
    values = []
    if kind in (1, 28):
        family = socket.AF_INET if kind == 1 else socket.AF_INET6
        try:
            values = list(dict.fromkeys(row[4][0] for row in socket.getaddrinfo(".".join(labels), None, family, socket.SOCK_STREAM)))
        except OSError:
            pass
    answers = b""
    for value in values:
        packed = ipaddress.ip_address(value).packed
        answers += b"\xc0\x0c" + struct.pack("!HHIH", kind, cls, 30, len(packed)) + packed
    return query[:2] + struct.pack("!HHHHH", 0x8180, 1, len(values), 0, 0) + question + answers


def udp():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 18082))
        while True:
            data, peer = sock.recvfrom(65535)
            if data[:3] == b"\0\0\0":
                if RELAY_READINESS:
                    size = {1: 4, 4: 16}.get(data[3])
                    offset = 4
                    if data[3] == 3:
                        size = data[4]
                        offset = 5
                    header_length = offset + size + 2
                    if int.from_bytes(data[header_length - 2:header_length], "big") == 53:
                        data = data[:header_length] + dns_answer(data[header_length:])
                sock.sendto(data, peer)
                print("UDP proxied host request", flush=True)

class DirectProbe(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        try:
            request = b''
            while b'\r\n\r\n' not in request:
                chunk = self.request.recv(1024)
                if not chunk:
                    return
                request += chunk
                if len(request) > 8192:
                    return
            lines = request.split(b'\r\n')
            method, path, _ = lines[0].decode('ascii').split(' ')
            if method not in ('GET', 'HEAD') or len(path) > 2048:
                return
            hosts = [line.split(b':', 1)[1].strip().decode('ascii') for line in lines[1:] if line.lower().startswith(b'host:')]
            if len(hosts) != 1:
                return
            parsed = urlsplit(path)
            run = parse_qs(parsed.query).get('run', [''])[0]
            controlled = bool(re.fullmatch('[a-f0-9]{12}', run))
            body = b'flutter-vless-direct-bypass'
            content_type = b'text/plain'
            if method == 'GET' and parsed.path == '/native-tun' and controlled:
                value = dict(event='native-tun-http', host=hosts[0], path=path, run=run)
                with DIRECT_LOCK:
                    DIRECT_EVENTS.append(value)
                print(json.dumps(value, sort_keys=True), flush=True)
                body = ('<!doctype html><html><body>flutter-vless-direct-bypass '
                        'NATIVE_TUN_BROWSER_' + run + '</body></html>').encode('ascii')
                content_type = b'text/html; charset=utf-8'
            elif method == 'GET' and parsed.path == '/native-tun-events' and controlled:
                with DIRECT_LOCK:
                    body = json.dumps([row for row in DIRECT_EVENTS if row['run'] == run]).encode('ascii')
                content_type = b'application/json'
            self.request.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: ' + str(len(body)).encode('ascii') +
                                 b'\r\nContent-Type: ' + content_type + b'\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n' +
                                 (body if method == 'GET' else b''))
        except (OSError, UnicodeError, ValueError):
            pass

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--relay-readiness", action="store_true", help="Relay non-sentinel readiness traffic through host networking (host VPN stays enabled)")
    parser.add_argument("--soak", action="store_true", help="Serve the bounded 5 MiB/s VPN test stream")
    args = parser.parse_args()
    RELAY_READINESS = args.relay_readiness
    if args.soak:
        SOAK_PAYLOAD = bytes((index * 17 + index // 257) & 255 for index in range(1024 * 1024))
    threading.Thread(target=udp, daemon=True).start()
    direct = Server(("127.0.0.1", 18083), DirectProbe)
    threading.Thread(target=direct.serve_forever, daemon=True).start()
    with Server(("127.0.0.1", 18080), Socks) as server:
        print("Native SOCKS fixture ready: TCP 18080 / UDP 18082", flush=True)
        server.serve_forever()
