"""Bounded TCP receipts for the owned Linux Vision fixture."""
from collections import deque
from dataclasses import dataclass, field
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Optional


RING_SAMPLES = 16
SAMPLE_SECONDS = 1
STALL_SECONDS = 3
LOOPBACK = "127.0.0.1"
TCP_STATES = {"ESTAB", "SYN-SENT", "SYN-RECV", "FIN-WAIT-1", "FIN-WAIT-2",
              "TIME-WAIT", "CLOSE", "CLOSE-WAIT", "LAST-ACK", "CLOSING"}
TCP_TIMERS = {"on", "keepalive", "timewait", "persist", "delack", "unknown"}
TCP_FIELDS = frozenset({
    "bytes_sent", "bytes_acked", "bytes_received", "bytes_retrans",
    "segs_in", "segs_out", "data_segs_in", "data_segs_out", "snd_wnd", "rcv_space",
    "unacked", "sacked", "lost", "notsent", "cwnd", "rto", "backoff",
    "lastsnd", "lastrcv", "lastack",
})


def loopback_port(endpoint):
    address, separator, port = endpoint.rpartition(":")
    if address == LOOPBACK and separator and re.fullmatch(r"[0-9]{1,5}", port):
        return int(port)
    return None


def parse_owned_sockets(text, origin_port, origin_client_port, peer_port, peer_identity):
    sockets, peers = {}, []
    for line in text.splitlines():
        fields = line.split()
        if fields and fields[0] == "tcp":
            fields = fields[1:]
        if len(fields) < 5 or fields[0] not in TCP_STATES:
            continue
        state, received, pending, local, remote = fields[:5]
        if not (received.isdecimal() and pending.isdecimal()):
            continue
        local, remote = loopback_port(local), loopback_port(remote)
        if local is None or remote is None:
            continue
        info = {"state": state, "recv_queue": int(received), "send_queue": int(pending)}
        cookie = None
        for field in fields[5:]:
            key, _, value = field.partition(":")
            if key in TCP_FIELDS and value.isdecimal():
                info[key] = int(value)
            elif key == "retrans" and (counts := re.fullmatch(r"([0-9]+)/([0-9]+)", value)):
                info["retrans_pending"], info["retrans_total"] = map(int, counts.groups())
            elif key == "timer" and (timer := re.fullmatch(r"\(([a-z]+),[^,]+,([0-9]+)\)", value)):
                if timer[1] in TCP_TIMERS:
                    info["timer"], info["timer_retrans"] = timer[1], int(timer[2])
            elif key == "sk" and re.fullmatch(r"[0-9a-f]+", value):
                cookie = value
        if (local, remote) == (origin_port, origin_client_port):
            sockets["origin_tx"] = info
        elif (local, remote) == (origin_client_port, origin_port):
            sockets["peer_from_origin"] = info
        elif local == peer_port and cookie:
            peers.append(((remote, cookie), info))
    if peer_identity is None and len(peers) == 1 and peers[0][1]["state"] == "ESTAB":
        peer_identity = peers[0][0]
    for identity, info in peers:
        if identity == peer_identity:
            sockets["peer_to_guest"] = info
            break
    return sockets, peer_identity


def clock_sample():
    return time.monotonic_ns() // 1_000_000, time.time_ns() // 1_000_000


@dataclass
class Transfer:
    origin_client_port: int
    started_ms: int
    last_progress_ms: int
    complete_bytes: int = 0
    finished: bool = False
    peer_identity: Optional[tuple[int, str]] = None
    samples: deque = field(default_factory=lambda: deque(maxlen=RING_SAMPLES))
    emitted: set = field(default_factory=set)


class HostTcpDiagnostics:
    @classmethod
    def create(cls, origin_port, peer_port):
        command = shutil.which("ss") if sys.platform == "linux" else None
        if command is None:
            print("SUSTAINED HOST TCP unavailable", flush=True)
            return None
        return cls(command, origin_port, peer_port)

    def __init__(self, ss, origin_port, peer_port):
        self.origin_port, self.peer_port = origin_port, peer_port
        self.command = [ss, "-4", "-H", "-n", "-t", "-i", "-o", "-e", "-O", "state", "all",
                        f"( sport = :{origin_port} or dport = :{origin_port} or sport = :{peer_port} )"]
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.transfer = None
        self.external_capture = False
        self.thread = threading.Thread(target=self.observe, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(2)
        if self.external_capture:
            self.capture("guest_failure")

    def begin(self, origin_client_port):
        now, _ = clock_sample()
        with self.lock:
            transfer = Transfer(origin_client_port, now, now)
            self.transfer = transfer
        return transfer

    def progress(self, transfer, complete_bytes):
        now, _ = clock_sample()
        with self.lock:
            transfer.last_progress_ms, transfer.complete_bytes = now, complete_bytes

    def finish(self, transfer):
        with self.lock:
            transfer.finished = True

    def request_capture(self):
        # A SIGUSR1 handler only sets this flag. The observer publishes it.
        self.external_capture = True

    def capture(self, reason, transfer=None):
        now, epoch = clock_sample()
        with self.lock:
            if transfer is None:
                transfer = self.transfer
            if transfer is None or self.transfer is not transfer or reason in transfer.emitted:
                return
            transfer.emitted.add(reason)
            data = {"reason": reason, "host_monotonic_ms": now, "host_epoch_ms": epoch,
                    "started_ms": transfer.started_ms, "last_progress_ms": transfer.last_progress_ms,
                    "complete_bytes": transfer.complete_bytes, "samples": list(transfer.samples)}
            if reason == "origin_complete":
                data["samples"] = data["samples"][-1:]
        print("SUSTAINED HOST TCP " + json.dumps(data, separators=(",", ":")), flush=True)

    def sample(self, transfer):
        began, _ = clock_sample()
        try:
            result = subprocess.run(self.command, check=True, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True, timeout=0.5)
        except (OSError, UnicodeError, subprocess.SubprocessError):
            text = None
        else:
            text = result.stdout if len(result.stdout) <= 32_768 else None
        now, epoch = clock_sample()
        info = {}
        if text is not None:
            info, transfer.peer_identity = parse_owned_sockets(
                text, self.origin_port, transfer.origin_client_port, self.peer_port, transfer.peer_identity)
        with self.lock:
            transfer.samples.append({
                "host_monotonic_ms": now, "host_epoch_ms": epoch,
                "query_ms": now - began,
                "last_progress_ms": transfer.last_progress_ms, "complete_bytes": transfer.complete_bytes,
                "available": text is not None, "sockets": info,
            })
            stalled = (self.transfer is transfer and not transfer.finished
                       and now - transfer.last_progress_ms >= STALL_SECONDS * 1000)
        if stalled:
            self.capture("origin_no_progress", transfer)

    def observe(self):
        while not self.stop.wait(SAMPLE_SECONDS):
            with self.lock:
                transfer = self.transfer
                active = transfer is not None and not transfer.finished
            if active:
                self.sample(transfer)
            if self.external_capture:
                self.external_capture = False
                self.capture("guest_failure")
