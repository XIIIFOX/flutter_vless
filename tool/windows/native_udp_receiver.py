"""A single-slot test receiver. No calls into Python on the packet path."""

import ctypes as c
from pathlib import Path
import socket
import time


class Progress(c.Structure):
    _fields_ = [(k, c.c_int32) for k in (
        "ready", "cancel", "verified", "corrupt", "duplicates", "reordered"
    )] + [(k, c.c_int64) for k in ("last", "gap", "gap_end", "longest_turn")]


def clock():
    """Pair QPC and perf_counter on this host without assuming a shared epoch."""
    system = c.WinDLL("kernel32")
    freq, counter = c.c_int64(), c.c_int64()
    if not system.QueryPerformanceFrequency(c.byref(freq)) or freq.value <= 0:
        raise OSError("QueryPerformanceFrequency failed")
    best = None
    for _ in range(8):
        before = time.perf_counter()
        if not system.QueryPerformanceCounter(c.byref(counter)):
            raise OSError("QueryPerformanceCounter failed")
        after = time.perf_counter()
        pair = (after - before, counter.value / freq.value - (before + after) / 2)
        if best is None or pair[0] < best[0]:
            best = pair
    if best[0] > 0.001:
        raise RuntimeError("Cannot align the sender and receiver clocks")
    return freq.value, best[1]


class NativeReceiver:
    def __init__(self, client, seconds, ledger, tails):
        if (len(ledger.seen) != seconds * 4096 or len(ledger.nonce) != 16
                or len(tails) != 256 or any(len(t) != 1260 for t in tails)
                or c.sizeof(Progress) != 56 or not 1 <= seconds <= 3600):
            raise ValueError("Invalid native receive buffers")
        dll = Path(__file__).resolve().parents[2] / "build/windows-udp/udp_receiver.dll"
        self.run = c.WinDLL(str(dll)).drain_udp
        self.run.argtypes = [c.c_size_t, c.POINTER(Progress), c.c_int64, c.c_int32,
                             c.c_char_p, c.c_char_p, c.c_void_p, c.c_void_p]
        self.run.restype = c.c_int
        self.frequency, self.offset = clock()
        self.sock, self.seconds, self.state = client, seconds, Progress()
        self.tails = b"".join(tails)
        self.ledger = ledger
        self.seen = (c.c_uint8 * len(ledger.seen)).from_buffer(ledger.seen)
        self.bins = (c.c_int32 * ((seconds + 2) * 10))()

    @property
    def good(self):
        return self.state.verified

    def drain(self, start):
        self.sock.setblocking(False)
        self.start_tick = round((start + self.offset) * self.frequency)
        rc = self.run(self.sock.fileno(), c.byref(self.state), self.start_tick, self.seconds,
                      self.ledger.nonce, self.tails, self.seen, self.bins)
        if rc:
            raise OSError(rc, "Winsock UDP receive failed")

    def finish(self, report, start):
        p, ledger = self.state, self.ledger
        if not p.ready or p.cancel or p.verified != sum(self.bins) or p.verified != ledger.seen.count(1):
            raise AssertionError("Inconsistent or incomplete native receive ledger")
        ledger.good, ledger.bad = p.verified, p.corrupt
        ledger.duplicates, ledger.reordered = p.duplicates, p.reordered
        ledger.last = start + (p.last - self.start_tick) / self.frequency
        ledger.gap = p.gap / self.frequency
        report.update(received_100ms=list(self.bins), max_gap_end_s=p.gap_end / self.frequency,
                      max_reader_turn_ms=1000 * p.longest_turn / self.frequency)
        if self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF) != report["sink_bytes"]:
            raise AssertionError("Receiver capacity changed during transfer")
