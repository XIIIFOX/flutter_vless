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
from tempfile import TemporaryDirectory

import android_protection_fixture as soak
import test_protocol_runtime_matrix as protocol


VISION = "vless-raw-reality-vision"
TRANSPORTS = (VISION, "vless-websocket-tls", "vless-xhttp-h2-tls")
GUEST_HOST = "10.0.2.2"
DIRECT_PORT = 18083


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
                lines = data.split(b"\r\n")
                if f"Host: {GUEST_HOST}:{DIRECT_PORT}".encode("ascii") not in lines[1:]:
                    return
                if lines[0] == b"GET /bulk-health HTTP/1.1":
                    body = self.server.token.encode("ascii")
                    connection.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: " +
                                       str(len(body)).encode("ascii") + b"\r\n\r\n" + body)
                    print("SUSTAINED NEW STREAM probe sent", flush=True)
                    return
                match = re.fullmatch(rb"GET /bulkstream/([0-9]{2,4}) HTTP/1.1", lines[0])
                if match is None:
                    return
                duration = int(match[1])
                if 10 <= duration <= 600 or duration == 2700:
                    soak.send_sustained(connection, duration, self.server.payload, token=self.server.token)
        except OSError:
            # The Android reader detects any truncation or stalled stream.
            return


def serve(owned, server):
    owned.enter_context(server)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    owned.callback(worker.join, 2)
    owned.callback(server.shutdown)
    return server.server_address[1]


def create_fixture(owned, core, directory, transport):
    case = next(case for case in protocol.CASES if case.name == transport)
    cert, pin = protocol.certificate(core)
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
    owned.enter_context(protocol.core_process(core, directory, "android-peer", peer))
    outbound = client["outbounds"][0]
    outbound["settings"]["address"] = GUEST_HOST
    return {"transport": transport, "outbound": outbound,
            "certificate": base64.b64encode(ssl.PEM_cert_to_DER_cert(cert_pem)).decode("ascii"),
            "token": origin.token}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", type=Path, required=True, help="Local pinned desktop Xray executable")
    parser.add_argument("--transport", required=True, choices=TRANSPORTS)
    parser.add_argument("--manifest", type=Path, required=True, help="New private file for instrumentation input")
    args = parser.parse_args()
    core = args.core.resolve(strict=True)
    with TemporaryDirectory(prefix="android-vless-soak-") as name, ExitStack() as owned:
        fixture = create_fixture(owned, core, Path(name), args.transport)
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
