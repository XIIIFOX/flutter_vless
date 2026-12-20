#!/usr/bin/env python3
"""Serve one local generated Android VLESS endurance profile on host loopback."""
import argparse
import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import socketserver
import ssl
import threading
import time
from tempfile import TemporaryDirectory

import android_protection_fixture as soak
import test_protocol_runtime_matrix as protocol
from android_vless_tcp_diagnostics import HostTcpDiagnostics
from android_churn_wire import PeerWire


VISION = "vless-raw-reality-vision"
TRANSPORTS = (VISION, "vless-websocket-tls", "vless-xhttp-h2-tls")
GUEST_HOST = "10.0.2.2"
DIRECT_PORT = 18083


CHURN_UP = 5120
CHURN_DOWN = 8192
CHURN_HOLD = 0.320


def churn_body(identifier, size):
    return identifier.to_bytes(4, "big") + bytes((identifier * 31 + index * 17 + index // 257) & 255 for index in range(4, size))


def serve_churn(connection, buffered, identifier, token):
    # The per-stream receipt follows complete verification of the uplink.
    if len(buffered) > CHURN_UP:
        return
    upload = buffered + soak.exact(connection, CHURN_UP - len(buffered))
    if upload != churn_body(identifier, CHURN_UP):
        return
    time.sleep(CHURN_HOLD)
    body = churn_body(identifier, CHURN_DOWN)
    header = (f"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: {CHURN_DOWN}\r\n"
              f"X-Fixture-Token: {token}\r\nX-Churn-Id: {identifier}\r\n\r\n").encode("ascii")
    connection.sendall(header + body)
    print(f"CHURN verified id={identifier} up={CHURN_UP} down={CHURN_DOWN}", flush=True)


class BulkOrigin(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        try:
            with self.server.tls.wrap_socket(self.request, server_side=True) as connection:
                data = b""
                while b"\r\n\r\n" not in data and len(data) < 4096:
                    chunk = connection.recv(1024)
                    if not chunk:
                        return
                    data += chunk
                if b"\r\n\r\n" not in data or len(data) > 4096:
                    return
                header, _, buffered = data.partition(b"\r\n\r\n")
                lines = header.split(b"\r\n")
                if f"Host: {GUEST_HOST}:{DIRECT_PORT}".encode("ascii") not in lines[1:]:
                    return
                if lines[0] == b"GET /bulk-health HTTP/1.1":
                    if self.server.diagnostics is not None:
                        self.server.diagnostics.capture("fresh_probe")
                    body = self.server.token.encode("ascii")
                    connection.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: " +
                                       str(len(body)).encode("ascii") + b"\r\n\r\n" + body)
                    print("SUSTAINED NEW STREAM probe sent", flush=True)
                    return
                churn = re.fullmatch(rb"POST /tcp-churn/(\d{1,4}) HTTP/1.1", lines[0])
                if churn and int(churn[1]) < 800 and f"Content-Length: {CHURN_UP}".encode() in lines[1:]:
                    serve_churn(connection, buffered, int(churn[1]), self.server.token)
                    return
                indexed = re.fullmatch(rb"GET /indexed/(10|3600) HTTP/1.1", lines[0])
                if indexed:
                    self.send_indexed(connection, int(indexed[1]))
                    return
                match = re.fullmatch(rb"GET /bulkstream/([0-9]{2,4}) HTTP/1.1", lines[0])
                if match is None:
                    return
                duration = int(match[1])
                if duration == 60 and b"X-Fixture-Wifi-Scan: 1" in lines[1:]:
                    connection.settimeout(20)
                if 10 <= duration <= 600 or duration == 2700:
                    self.send_body(connection, duration)
        except (OSError, EOFError):
            # The Android reader detects any truncation or stalled stream.
            return

    def send_indexed(self, connection, seconds):
        # Same pacing as send_sustained. The first four bytes identify each block.
        payload = bytearray(self.server.payload)
        count = seconds * 5
        connection.sendall((f"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: {len(payload) * count}\r\n"
                            f"X-Fixture-Token: {self.server.token}\r\n\r\n").encode("ascii"))
        start = time.monotonic_ns()
        for index in range(1, count + 1):
            payload[:4] = index.to_bytes(4, "big")
            deadline = start + index * 200_000_000
            time.sleep(max(0, deadline - time.monotonic_ns()) / 1e9)
            before = time.monotonic_ns()
            connection.sendall(payload)
            after = time.monotonic_ns()
            print(f"INDEXED block={index} late_us={(before - deadline) // 1000} "
                  f"send_us={(after - before) // 1000}", flush=True)

    def send_body(self, connection, duration):
        diagnostics = self.server.diagnostics
        if diagnostics is None:
            soak.send_sustained(connection, duration, self.server.payload, token=self.server.token)
            return
        transfer = diagnostics.begin(connection.getpeername()[1])
        try:
            soak.send_sustained(connection, duration, self.server.payload, token=self.server.token,
                               on_progress=lambda complete: diagnostics.progress(transfer, complete))
        except OSError:
            diagnostics.capture("origin_send_error", transfer)
            raise
        else:
            diagnostics.capture("origin_complete", transfer)
        finally:
            diagnostics.finish(transfer)


def serve(owned, server):
    owned.enter_context(server)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    owned.callback(worker.join, 2)
    owned.callback(server.shutdown)
    return server.server_address[1]


def create_fixture(owned, core, directory, transport, tcp_stall_diagnostics, churn_wire=None):
    case = next(case for case in protocol.CASES if case.name == transport)
    # Allow fresh connections after a full hour and cooldown.
    cert, pin = protocol.certificate(core, lifetime="2h")
    cert_pem = "\n".join(cert["certificate"]) + "\n"
    cert_path = directory / "origin.pem"
    key_path = directory / "origin-key.pem"
    cert_path.write_text(cert_pem, encoding="ascii")
    key_path.write_text("\n".join(cert["key"]).replace("RSA PRIVATE KEY", "PRIVATE KEY") + "\n",
                        encoding="ascii")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_3
    tls.load_cert_chain(cert_path, key_path)

    direct = soak.Server((protocol.LOOPBACK, DIRECT_PORT), soak.DirectProbe)
    serve(owned, direct)
    origin = soak.Server((protocol.LOOPBACK, 0), BulkOrigin)
    origin.tls, origin.token = tls, secrets.token_hex(16)
    origin.diagnostics = None
    origin.payload = bytes((index * 17 + index // 257) & 255 for index in range(1024 * 1024))
    origin_port = serve(owned, origin)

    reserved = {DIRECT_PORT, origin_port}
    reality_port = None
    if transport == VISION:
        reality_port = protocol.unused_port(socket.SOCK_STREAM, reserved)
        decoy = {"log": {"loglevel": "warning"}, "inbounds": [{
            "listen": protocol.LOOPBACK, "port": reality_port, "protocol": "http",
            "streamSettings": protocol.transport("raw", {}, {"certificates": [cert]}, ["h2"])}],
            "outbounds": [{"protocol": "blackhole"}]}
        owned.enter_context(protocol.core_process(core, directory, "android-decoy", decoy))
    peer_port = protocol.unused_port(socket.SOCK_STREAM, reserved)
    peer, client = protocol.peers(core, case, peer_port, 0, origin_port, cert, pin, reality_port)
    # The generated peer and origin remain on host loopback. Only the guest
    # sees the peer by the emulator-managed loopback alias.
    if churn_wire is not None:
        # Match the Mac/Wintun fixture: send FIN promptly when the controlled
        # origin finishes. Production client settings are unchanged.
        peer.setdefault("policy", {}).setdefault("levels", {}).setdefault("0", {})["uplinkOnly"] = 0
    owned.enter_context(protocol.core_process(core, directory, "android-peer", peer))
    if churn_wire is not None:
        owned.enter_context(PeerWire(peer_port, churn_wire))
    if tcp_stall_diagnostics:
        diagnostics = HostTcpDiagnostics.create(origin_port, peer_port)
        if diagnostics is not None:
            origin.diagnostics = owned.enter_context(diagnostics)
    outbound = client["outbounds"][0]
    outbound["settings"]["address"] = GUEST_HOST
    fixture = {"transport": transport, "outbound": outbound, "originPort": origin_port,
               "certificate": base64.b64encode(ssl.PEM_cert_to_DER_cert(cert_pem)).decode("ascii"),
               "token": origin.token}
    return fixture, origin.diagnostics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", type=Path, required=True, help="Local pinned desktop Xray executable")
    parser.add_argument("--transport", required=True, choices=TRANSPORTS)
    parser.add_argument("--manifest", type=Path, required=True, help="New private file for instrumentation input")
    parser.add_argument("--tcp-stall-diagnostics", action="store_true", help="Collect bounded owned Vision TCP evidence on Linux")
    parser.add_argument("--churn-wire", type=Path, help="Record aggregate TCP flow lifetimes for the short-session fixture")
    args = parser.parse_args()
    if args.tcp_stall_diagnostics and args.transport != VISION:
        parser.error("--tcp-stall-diagnostics requires the owned Vision transport")
    core = args.core.resolve(strict=True)
    with TemporaryDirectory(prefix="android-vless-soak-") as name, ExitStack() as owned:
        fixture, diagnostics = create_fixture(owned, core, Path(name), args.transport, args.tcp_stall_diagnostics, args.churn_wire)
        if args.tcp_stall_diagnostics:
            def capture_guest_failure(_signal, _frame):
                if diagnostics is not None:
                    diagnostics.request_capture()
            signal.signal(signal.SIGUSR1, capture_guest_failure)
        encoded = base64.urlsafe_b64encode(json.dumps(fixture, separators=(",", ":")).encode())
        # No credentials are emitted, and existing paths are never replaced.
        with os.fdopen(os.open(args.manifest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(encoded + b"\n")
        print(f"Android VLESS fixture ready: {args.transport}", flush=True)
        threading.Event().wait()


def stop_fixture(_signal, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_fixture)
    try:
        main()
    except KeyboardInterrupt:
        pass
