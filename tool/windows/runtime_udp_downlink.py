"""One-way UDP over the real Wintun, tun2socks and Xray on a disposable runner.

The SOCKS peer is a test origin. It never forwards a datagram. It accepts a
single nonce-bearing setup packet for one documentation IP and sends numbered
replies to that same local client while its association is live.
"""
from collections import deque
from dataclasses import dataclass
import ipaddress
import math
import os
import socket
import struct
import threading
import time

import runtime_smoke as smoke


SIZE, RATE, SECONDS = 1280, 4096, 60
COUNT = RATE * SECONDS
BURST, GROUPS = 8, 32
DRAIN = 2
PORT = smoke.IPV6_PAYLOAD_PORT
TAIL = tuple(bytes((start + n * 31) & 255 for n in range(20, SIZE)) for start in range(256))


def admit(directory, transport, tcp_churn, inject_stalls):
    required = dict(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="workflow_dispatch",
                    GITHUB_REF="refs/heads/fr/macos-connected-progress-cpu",
                    RUNNER_ENVIRONMENT="github-hosted", RUNNER_ARCH="X64", RUNNER_OS="Windows",
                    VLESS_FIXTURE_RUNTIME_SOURCE="published", UDP_DOWNLINK="true")
    if (os.name != "nt" or not __debug__ or transport or tcp_churn or inject_stalls
            or any(os.environ.get(key) != value for key, value in required.items())
            or not (directory / "fixture-admitted").is_file()):
        raise RuntimeError("Requires the admitted, dedicated published Windows UDP workflow")


def payload(nonce, number):
    return struct.pack("!I", number) + nonce + TAIL[number & 255]


@dataclass
class Endpoint:
    target: str
    address: str
    relay: socket.socket
    control: smoke.IPv6PayloadState

    def header(self):
        target = ipaddress.ip_address(self.target)
        atyp = 1 if target.version == 4 else 4
        return bytes((0, 0, 0, atyp)) + target.packed + struct.pack("!H", PORT)

    def verify_peer(self, peer):
        with self.control.lock:
            if (self.control.closed or self.control.errors or peer[0] != self.address
                    or self.address not in self.control.controls.values()):
                raise AssertionError("UDP relay lacks its local SOCKS association")


def prepare(servers, config, address, family):
    target = {"udp-ipv4": smoke.PROFILE_TUN_TARGET, "udp-ipv6": smoke.IPV6_PAYLOAD_TARGET}[family]
    # Like the existing IPv6 smoke test, the outer peer must be reachable on
    # Xray's pinned underlay. No packet is forwarded to the documentation IP.
    proxy, relay = smoke.socks_datagram_pair(address, None)
    servers.enter_context(relay)
    proxy.verify_request = lambda request, source: source[0] == address
    control = proxy.ipv6_payload = smoke.IPv6PayloadState()
    smoke.start_profile_server(servers, proxy)
    servers.callback(control.close)
    config["outbounds"].append({"tag": "udp-origin", "protocol": "socks",
        "settings": {"servers": [{"address": address, "port": proxy.server_address[1]}]}})
    config["routing"]["rules"].insert(0, {"type": "field", "network": "udp", "port": str(PORT),
        "ip": [target + ("/32" if family == "udp-ipv4" else "/128")], "outboundTag": "udp-origin"})
    return Endpoint(target, address, relay.socket, control)


def qualify(client, endpoint, source, nonce):
    client.settimeout(5)
    client.connect((endpoint.target, PORT))
    if ipaddress.ip_address(client.getsockname()[0]) != ipaddress.ip_address(source):
        raise AssertionError("Client did not select the owned Wintun address")
    # Verify a full-size reply and exact SOCKS header before offering any load.
    challenge = payload(nonce, 0xffffffff)
    relay = endpoint.relay
    relay.settimeout(5)
    if client.send(challenge) != SIZE:
        raise AssertionError("Incomplete Wintun challenge")
    request, peer = relay.recvfrom(65535)
    endpoint.verify_peer(peer)
    if request != endpoint.header() + challenge:
        raise AssertionError("Unexpected SOCKS UDP destination, marker or fragmentation")
    if relay.sendto(request, peer) != len(request) or client.recv(65535) != challenge:
        raise AssertionError("Wintun challenge was not returned intact")
    return peer


class Sender:
    """Absolute deadlines and the same bounded catch-up as the Mac recovery run."""

    def __init__(self):
        self.sent = 0
        self.began = []
        self.end = None
        self.error = None
        self.cancel = threading.Event()

    def run(self, start, endpoint, peer, nonce):
        recent = deque(maxlen=GROUPS)
        header = endpoint.header()
        try:
            for base in range(0, COUNT, BURST):
                due = start + base / RATE
                if len(recent) == GROUPS:
                    due = max(due, recent[0] + GROUPS * BURST / (2 * RATE))
                while (remaining := due - time.perf_counter()) > 0:
                    time.sleep(remaining)
                endpoint.verify_peer(peer)
                now = time.perf_counter()
                if self.cancel.is_set() or now >= start + SECONDS:
                    break
                recent.append(now)
                self.began.append(now)
                for number in range(base, base + BURST):
                    packet = header + payload(nonce, number)
                    if endpoint.relay.sendto(packet, peer) != len(packet):
                        raise AssertionError("Short datagram send")
                    self.sent += 1
        except Exception as error:
            self.error = type(error).__name__
        finally:
            self.end = time.perf_counter()


class Receiver:
    def __init__(self, start):
        self.seen = bytearray(COUNT)
        self.received = self.duplicates = self.reordered = self.bad = 0
        self.last = start
        self.gap = 0
        self.highest = -1
        self.delays = []

    def accept(self, packet, nonce, now, begins):
        if len(packet) != SIZE:
            self.bad += 1
            return
        number, = struct.unpack_from("!I", packet)
        if number >= COUNT or packet != payload(nonce, number) or number // BURST >= len(begins):
            self.bad += 1
            return
        if self.seen[number]:
            self.duplicates += 1
            return
        self.seen[number] = 1
        self.received += 1
        self.reordered += number < self.highest
        self.highest = max(number, self.highest)
        self.gap = max(self.gap, now - self.last)
        self.last = now
        if number % BURST == 0:
            self.delays.append((now - begins[number // BURST]) * 1000)


def summarize(start, sender, rx, rows):
    # Differences between cumulative counts separate an unsent tail from
    # missing replies. Keep CPU windows synchronized across both workers.
    duration = max(SECONDS, rx.last - start, sender.end - start)
    delays = sorted(rx.delays)
    windows = []
    roles = ("tun2socks", "xray")
    for a, b in zip(rows, rows[1:]):
        seconds = b["seconds"] - a["seconds"]
        if seconds <= 0:
            raise AssertionError("Invalid worker sample duration")
        cpu = sum(b["processes"][name]["cpu_seconds"] - a["processes"][name]["cpu_seconds"]
                  for name in roles)
        windows.append(dict(seconds=seconds, end_s=b["seconds"], cpu_pct=cpu * 100 / seconds,
                            sent=b["sent"] - a["sent"], verified=(b["payload_bytes"] - a["payload_bytes"]) // SIZE))
    verified = rx.received
    missing = sender.sent - verified
    peak = max(row["cpu_pct"] for row in windows)
    gap = max(rx.gap, sender.end - rx.last)
    mbps = verified * SIZE * 8 / duration / 1e6
    checks = dict(sender=sender.error is None and sender.sent == COUNT,
                  integrity=not (missing or rx.duplicates or rx.bad or rx.reordered) and rx.highest < sender.sent,
                  speed=mbps >= 0.99 * RATE * SIZE * 8 / 1e6,
                  progress=gap < 1 and len(windows) == SECONDS // 5 and all(w["verified"] for w in windows),
                  cpu=peak < 50)
    return dict(planned=COUNT, sent=sender.sent, unsent=COUNT - sender.sent, sender_error=sender.error,
                verified=verified, missing=missing, duplicates=rx.duplicates, bad=rx.bad, reordered=rx.reordered,
                measured_s=duration, offered_mbps=sender.sent * SIZE * 8 / duration / 1e6, received_mbps=mbps,
                max_verification_gap_ms=gap * 1000,
                max_send_gap_ms=max((b - a for a, b in zip([start] + sender.began, sender.began)), default=0) * 1000,
                first_in_group_p99_ms=delays[math.ceil(0.99 * len(delays)) - 1] if delays else None,
                windows=windows, peak_cpu_pct=peak,
                mean_cpu_pct=sum(w["cpu_pct"] * w["seconds"] for w in windows) / (rows[-1]["seconds"] - rows[0]["seconds"]),
                peak_worker_rss_bytes=max(sum(r["processes"][name]["rss_bytes"] for name in roles) for r in rows),
                checks=checks)


def measure(report, endpoint, workers, sample):
    ipv6 = ":" in endpoint.target
    source = smoke.tunnel_ipv6_address() if ipv6 else "10.0.85.2"
    nonce = os.urandom(16)
    with socket.socket(socket.AF_INET6 if ipv6 else socket.AF_INET, socket.SOCK_DGRAM) as client:
        # Only the test sink receives extra headroom. Do not tune the workers.
        client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 * 1024 * 1024)
        report["client_receive_capacity"] = client.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        peer = qualify(client, endpoint, source, nonce)
        endpoint.relay.settimeout(0.5)
        client.settimeout(0.05)
        sender = Sender()
        rows = report["samples"]["udp"] = []
        epoch = time.monotonic()
        start = time.perf_counter()
        rx = Receiver(start)
        rows.append(dict(sample(workers, epoch, 0), sent=0))
        thread = threading.Thread(target=sender.run, args=(start, endpoint, peer, nonce), daemon=True)
        thread.start()
        try:
            while True:
                now = time.perf_counter()
                if len(rows) <= SECONDS // 5 and now >= start + len(rows) * 5:
                    rows.append(dict(sample(workers, epoch, rx.received * SIZE), sent=sender.sent))
                if now >= start + SECONDS + DRAIN + 1:
                    raise TimeoutError("UDP sender or receiver exceeded the fixture deadline")
                if sender.end is not None and now >= sender.end + DRAIN:
                    if len(rows) == 1:
                        rows.append(dict(sample(workers, epoch, rx.received * SIZE), sent=sender.sent))
                    break
                try:
                    packet = client.recv(65535)
                except socket.timeout:
                    continue
                rx.accept(packet, nonce, time.perf_counter(), sender.began)
        finally:
            sender.cancel.set()
            thread.join(2)
            if thread.is_alive():
                raise TimeoutError("UDP origin did not stop")
        report["payload_bytes"] = rx.received * SIZE
        report["udp"] = summarize(start, sender, rx, rows)
        endpoint.verify_peer(peer)
