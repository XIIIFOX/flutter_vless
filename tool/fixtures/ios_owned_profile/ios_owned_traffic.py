#!/usr/bin/env python3
"""A local one-client VLESS fixture for an explicitly authorized iPhone profile."""
import argparse
from contextlib import contextmanager
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import struct
import subprocess
import tempfile
import threading
import time
import uuid

TARGET = "198.18.0.10"
TARGET_PORT = 18080
TARGET_AUTHORITY = f"{TARGET}:{TARGET_PORT}"
BLOCK_SIZE = 65_536
BLOCKS_PER_SECOND = 80
BODY_SUFFIX = bytes((offset * 29 + 17) % 251 for offset in range(8, BLOCK_SIZE))
PHASES = {"smoke": (0, 10), "first": (1, 2700), "reconnect": (2, 10)}
PHASE_SEQUENCE = {"smoke": ("smoke",), "soak": ("first", "reconnect"), "reconnect": ("reconnect",)}
PRIVATE_SUBNETS = tuple(ipaddress.IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def check_underlay(host, client):
    host, client = map(ipaddress.IPv4Address, (host, client))
    if host == client or not any(host in scope and client in scope for scope in PRIVATE_SUBNETS):
        raise ValueError("Both endpoints must be distinct addresses in the same private IPv4 range")
    interface = subprocess.check_output(["/sbin/ifconfig", "en0"], text=True, timeout=5)
    if not re.search(r"^\s*status: active\s*$", interface, re.M):
        raise ValueError("The existing en0 interface must be active")
    for address, mask in re.findall(r"^\s*inet ([0-9.]+) netmask (0x[0-9a-f]+)\b", interface, re.M):
        if ipaddress.IPv4Address(address) == host:
            netmask = ipaddress.IPv4Address(int(mask, 16))
            subnet = ipaddress.IPv4Network(f"{host}/{netmask}", strict=False)
            if client in subnet and client not in (subnet.network_address, subnet.broadcast_address):
                return
    raise ValueError("The host must be assigned to en0 and the iPhone must be in its existing local subnet")


def payload(sequence):
    return struct.pack(">Q", sequence) + BODY_SUFFIX


def peer_config(phone, client, origin_port):
    return {
        "log": {"loglevel": "none"},
        "inbounds": [{
            "tag": "owned-iphone",
            "listen": phone["host"],
            "port": phone["port"],
            "protocol": "vless",
            "settings": {"decryption": "none", "clients": [{"id": phone["uuid"]}]},
        }],
        "outbounds": [
            {"protocol": "blackhole", "tag": "deny"},
            {"protocol": "freedom", "tag": "fixture-only", "settings": {
                "redirect": f"127.0.0.1:{origin_port}",
                "finalRules": [
                    {"action": "allow", "network": "tcp", "ip": ["127.0.0.1/32"], "port": str(origin_port)},
                    {"action": "block"},
                ],
            }},
        ],
        "routing": {"rules": [{
            "type": "field", "inboundTag": ["owned-iphone"], "source": [f"{client}/32"],
            "ip": [f"{TARGET}/32"], "port": str(TARGET_PORT), "network": "tcp",
            "outboundTag": "fixture-only",
        }]},
    }


def write_json_new(path, value):
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file)
        file.write("\n")


def prepare(args):
    check_underlay(args.host, args.client)
    if not 49152 <= args.port <= 65535:
        raise ValueError("Choose an unprivileged ephemeral-range port, 49152–65535")
    args.state_dir.mkdir(mode=0o700)
    phone = {"host": args.host, "port": args.port, "uuid": str(uuid.uuid4()), "bearer": secrets.token_hex(32)}
    write_json_new(args.state_dir / "phone-input.json", phone)
    write_json_new(args.state_dir / "underlay.json", {"client": args.client})
    print("prepared_private_phone_input=1", flush=True)


def private_json(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid() or stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise ValueError("Expected an owned 0600 configuration file")
    return json.loads(path.read_text(encoding="utf-8"))


class Origin(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.close_connection = True
        phase = self.path.removeprefix("/fv/") if self.path.startswith("/fv/") else ""
        bearer = self.headers.get("Authorization", "").encode("latin-1", errors="replace")
        if (phase not in self.server.phases or phase in self.server.completed
                or (phase == "reconnect" and "first" in self.server.phases and "first" not in self.server.completed)
                or self.headers.get("Host") != TARGET_AUTHORITY
                or not compare_digest(bearer, self.server.authorization.encode("ascii"))):
            self.send_error(404)
            return
        phase_id, seconds = PHASES[phase]
        offered = seconds * BLOCKS_PER_SECOND * BLOCK_SIZE
        started = previous = window_start = time.monotonic()
        sent, max_gap, status = 0, 0.0, 1
        window_gap = window_max_write = write_seconds = 0.0
        try:
            self.send_response(200)
            self.send_header("Connection", "close")
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(offered))
            self.send_header("X-FV-Phase", phase)
            self.end_headers()
            for sequence in range(seconds * BLOCKS_PER_SECOND):
                next_block = started + sequence / BLOCKS_PER_SECOND
                if self.server.stopping.wait(max(0, next_block - time.monotonic())):
                    status = 2
                    return
                block = payload(sequence)
                write_started = time.monotonic()
                self.wfile.write(block)
                now = time.monotonic()
                gap, write_duration = now - previous, now - write_started
                sent += BLOCK_SIZE
                max_gap = max(max_gap, gap)
                window_gap = max(window_gap, gap)
                window_max_write = max(window_max_write, write_duration)
                write_seconds += write_duration
                previous = now
                if (sequence + 1) % (5 * BLOCKS_PER_SECOND) == 0:
                    self.server.receipt({
                        "window_phase_id": phase_id, "total_written_bytes": sent,
                        "window_s": now - window_start, "elapsed_s": now - started,
                        "maximum_write_gap_s": window_gap, "maximum_write_call_s": window_max_write,
                        "write_calls_total_s": write_seconds, "wall_time_ms": time.time_ns() // 1_000_000,
                    })
                    window_start = now
                    window_gap = window_max_write = write_seconds = 0.0
            self.server.completed.add(phase)
            status = 0
        except OSError:
            pass
        finally:
            elapsed = time.monotonic() - started
            self.server.receipt({
                "phase_id": phase_id, "status": status, "offered_bytes": offered, "written_bytes": sent,
                "duration_s": elapsed, "mbit_s": 8 * sent / elapsed / 1e6,
                "maximum_write_gap_s": max_gap, "wall_time_ms": time.time_ns() // 1_000_000,
            })


class FixtureServer(HTTPServer):
    def __init__(self, mode, bearer, stopping, receipt):
        self.phases = set(PHASE_SEQUENCE[mode])
        self.completed = set()
        self.authorization = "Bearer " + bearer
        self.stopping = stopping
        self.receipt = receipt
        super().__init__(("127.0.0.1", 0), Origin)

    def handle_error(self, *_):
        self.receipt({"origin_request_error": 1})


def wait_for_peer(peer, host, port):
    end = time.monotonic() + 8
    while peer.poll() is None and time.monotonic() < end:
        owned = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-a", "-p", str(peer.pid), f"-i4TCP@{host}:{port}", "-sTCP:LISTEN", "-Fn"],
            capture_output=True, timeout=3, check=False, text=True,
        )
        if f"n{host}:{port}" in owned.stdout.splitlines():
            return
        time.sleep(0.10)
    raise RuntimeError("The owned peer did not bind the intended IPv4 address and port")


@contextmanager
def owned_peer(binary, config_path):
    peer = subprocess.Popen([str(binary), "run", "-config", str(config_path)],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield peer
    finally:
        if peer.poll() is None:
            peer.terminate()
            try:
                peer.wait(timeout=5)
            except subprocess.TimeoutExpired:
                peer.kill()
                peer.wait()


def serve(args):
    if args.state_dir.is_symlink() or not args.state_dir.is_dir() or args.state_dir.stat().st_uid != os.getuid() or stat.S_IMODE(args.state_dir.stat().st_mode) != 0o700:
        raise ValueError("Expected a dedicated owned 0700 state directory")
    phone = private_json(args.state_dir / "phone-input.json")
    client = private_json(args.state_dir / "underlay.json")["client"]
    if str(uuid.UUID(phone["uuid"], version=4)) != phone["uuid"] or not re.fullmatch(r"[a-f0-9]{64}", phone["bearer"]):
        raise ValueError("Expected newly generated credentials")
    if type(phone["port"]) is not int or not 49152 <= phone["port"] <= 65535:
        raise ValueError("Invalid fixture port")
    check_underlay(phone["host"], client)
    binary = args.xray.resolve(strict=True)
    stopping = threading.Event()
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signal_number, lambda *_: stopping.set())

    run_directory = Path(tempfile.mkdtemp(prefix=f"{args.mode}-", dir=args.state_dir))
    config_path = run_directory / "peer.json"
    receipts_path = run_directory / "receipts.jsonl"
    with receipts_path.open("x", encoding="utf-8", buffering=1) as receipt_file:
        def receipt(row):
            receipt_file.write(json.dumps(row, separators=(",", ":")) + "\n")

        with FixtureServer(args.mode, phone["bearer"], stopping, receipt) as origin:
            write_json_new(config_path, peer_config(phone, client, origin.server_port))
            worker = threading.Thread(target=origin.serve_forever)
            worker.start()
            try:
                with owned_peer(binary, config_path) as peer:
                    wait_for_peer(peer, phone["host"], phone["port"])
                    write_json_new(run_directory / "owned-pids.json", {"peer_pid": peer.pid, "supervisor_pid": os.getpid()})
                    receipt({"peer_ready": 1})
                    print(f"receipts={run_directory.name}/{receipts_path.name}", flush=True)
                    print("owned_peer_ready=1", flush=True)
                    deadline = time.monotonic() + (3300 if args.mode == "soak" else 300)
                    delivery_grace = None
                    while not stopping.wait(0.2):
                        if peer.poll() is not None:
                            raise RuntimeError("The owned peer exited during measurement")
                        now = time.monotonic()
                        if origin.phases == origin.completed:
                            # Origin writes do not prove that the iPhone received its final bytes.
                            if delivery_grace is None:
                                delivery_grace = now + 30
                            if now >= delivery_grace:
                                break
                        elif now >= deadline:
                            raise TimeoutError("The owned traffic fixture deadline expired")
                if origin.phases != origin.completed:
                    raise RuntimeError("The authorized phases did not complete")
            finally:
                stopping.set()
                origin.shutdown()
                worker.join()
                config_path.unlink(missing_ok=True)
                receipt({"fixture_stopped": 1})


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    setup = modes.add_parser("prepare", help="Check addresses and generate private inputs without opening sockets")
    setup.add_argument("--state-dir", required=True, type=Path)
    setup.add_argument("--host", required=True)
    setup.add_argument("--client", required=True)
    setup.add_argument("--port", type=int, default=54827)
    setup.set_defaults(action_callback=prepare)
    run = modes.add_parser("serve", help="Open only the authorized en0 peer and local loopback origin")
    run.add_argument("--state-dir", required=True, type=Path)
    run.add_argument("--xray", required=True, type=Path)
    run.add_argument("--mode", required=True, choices=tuple(PHASE_SEQUENCE))
    run.add_argument("--confirm-network", required=True, action="store_true")
    run.set_defaults(action_callback=serve)
    options = parser.parse_args()
    options.action_callback(options)


if __name__ == "__main__":
    main()
