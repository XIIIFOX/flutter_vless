"""Check if an unrelated slow reader interferes with Windows UDP forwarding.

The local origin sends one small reply on a separate synthetic IPv4 flow.
The checked IPv6 traffic keeps its own socket, address, reader and schedule.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import os
import socket
import threading
import time


SOURCE = "10.0.85.2"
TARGET = "203.0.113.71"
PORT = 45671
# Interleave immediate reads with controlled delays around the suspected
# head-of-line interval. No driver resource or service thread is suspended.
HOLDS_MS = (0, 250, 1703, 1766, 2100, 0)
PLAN = [(10 + 13 * i, protocol, delay) for i, (protocol, delay) in enumerate(
    (p, ms) for ms in HOLDS_MS for p in ("tcp", "udp"))]
# With a diagnostic 1 MiB ring, a sustained 950 ms hold can exhaust
# the wait budget. Leave a quiet tail to verify resumption separately.
PROBE = [(10, "tcp", 500), (30, "udp", 950), (50, "tcp", 950),
         (80, "tcp", 500), (110, "tcp", 950), (140, "tcp", 500)]


def schedule(seconds, worker=None):
    """Keep the original pilot identical and repeat it after tunnel warm-up."""
    if seconds == 180 and worker == "probe":
        return PROBE
    if seconds not in (180, 3600) or worker == "probe":
        raise ValueError("Unsupported slow-peer interval")
    return [(start + t, p, ms) for start in range(0, seconds, 180) for t, p, ms in PLAN]


def exact_stream(sock, count):
    received = b""
    while len(received) < count:
        chunk = sock.recv(count - len(received))
        if not chunk:
            raise RuntimeError("Premature end of side stream")
        received += chunk
    return received


def one_reply(listener, protocol, delay_ms, start, cancel, source=SOURCE, target=(TARGET, PORT)):
    tcp = protocol == "tcp"
    # 40 + 31 or 28 + 43 = 71 bytes without optional headers. Count actual
    # sizes at the Wintun boundary independently of this nominal size.
    token = os.urandom(31 if tcp else 43)
    with ExitStack() as stack:
        client = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM))
        client.settimeout(4)
        client.bind((source, 0))
        client.connect(target)
        if client.getsockname()[0] != source:
            raise AssertionError("Unexpected side-flow source")
        client.sendall(token)
        if tcp:
            peer, address = listener.accept()
            stack.enter_context(peer)
            peer.settimeout(4)
            request = exact_stream(peer, len(token))
        else:
            request, address = listener.recvfrom(1024)
        if address[0] != listener.getsockname()[0] or request != token:
            raise AssertionError("Unexpected side-flow peer or challenge")
        sent = time.perf_counter()
        if tcp:
            peer.sendall(token)
        elif listener.sendto(token, address) != len(token):
            raise AssertionError("Incomplete side reply")
        if cancel.wait(delay_ms / 1000):
            return None
        read = time.perf_counter()
        response = exact_stream(client, len(token)) if tcp else client.recv(1024)
        if response != token:
            raise AssertionError("Side reply mismatch")
        return dict(protocol=protocol, delay_ms=delay_ms, sent_s=sent - start, read_s=read - start,
                    done_s=time.perf_counter() - start, verified=len(response))


class SideFlow:
    def __init__(self, stack, address, config):
        self.listeners = {}
        self.stop = threading.Event()
        self.work = None
        for protocol, kind in (("tcp", socket.SOCK_STREAM), ("udp", socket.SOCK_DGRAM)):
            listener = stack.enter_context(socket.socket(socket.AF_INET, kind))
            listener.bind((address, 0))
            listener.settimeout(4)
            if protocol == "tcp":
                listener.listen(1)
            self.listeners[protocol] = listener
            tag = "side-" + protocol
            config["outbounds"].append(dict(
                protocol="freedom", tag=tag, settings=dict(redirect=f"{address}:{listener.getsockname()[1]}")))
            config["routing"]["rules"].insert(0, dict(
                type="field", network=protocol, port=str(PORT), ip=[TARGET + "/32"], outboundTag=tag))
        self.pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        stack.callback(self.stop.set)

    def start(self, start, report):
        report["side_replies"] = []

        def run():
            for second, protocol, delay in schedule(report["seconds"], report["tun_build"]):
                if self.stop.wait(max(0, start + second - time.perf_counter())):
                    return
                result = one_reply(self.listeners[protocol], protocol, delay, start, self.stop)
                if result is None:
                    return
                report["side_replies"].append(result)
        self.work = self.pool.submit(run)

    def finish(self, report):
        self.work.result(timeout=5)
        if not complete(report["side_replies"], report["seconds"], report["tun_build"]):
            raise AssertionError("Missing or mistimed side-flow challenge")


def complete(replies, seconds=180, worker=None):
    plan = schedule(seconds, worker)
    return (len(replies) == len(plan) and all(
        row["protocol"] == protocol and row["delay_ms"] == ms
        and row["verified"] == (31 if protocol == "tcp" else 43)
        and second <= row["sent_s"] < second + 4
        and row["sent_s"] + ms / 1000 - 0.001 <= row["read_s"] <= row["done_s"] < second + 12
        for row, (second, protocol, ms) in zip(replies, plan)))
