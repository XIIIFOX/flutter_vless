"""Measure IPv6 UDP over the installed Windows r2 VPN on a disposable hosted VM.

The sender is a local SOCKS test origin. It only responds to the one
qualified association. No adapter, worker, or socket inside the VPN is tuned.
"""

import argparse
import ctypes
from ctypes import wintypes
import hashlib
import ipaddress
import json
import math
import multiprocessing
import os
import select
import socket
import statistics
import struct
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

import install_published_runtime as published
from native_udp_receiver import NativeReceiver
import runtime_smoke as smoke
import tun_trace
import udp_side_flow

SIZE, RATE, BURST = 1280, 4096, 8
TARGET, PORT = smoke.IPV6_PAYLOAD_TARGET, smoke.IPV6_PAYLOAD_PORT
HEADER = b"\x00\x00\x00\x04" + socket.inet_pton(socket.AF_INET6, TARGET) + struct.pack("!H", PORT)
TAIL = tuple(bytes((start + n * 31) & 255 for n in range(20, SIZE)) for start in range(256))
PINNED = {
    "xray.exe": published.CORE_SHA256,
    "tun2socks.exe": "a1f8ac84852ed9a9c7a50949cd0290b6f1594e118bf053416b9b55b7cd7ae414",
    "wintun.dll": "e5da8447dc2c320edc0fc52fa01885c103de8c118481f683643cacc3220dafce",
}
TEST_WORKERS = {
    "control": "2228fb60b4f40862556bb5bcad10ea481ca1581e19eddc2728b748686d19dd0c",
    "candidate": "e3b08255f9f1b83b16a2746ed09dc29bb39d0fb634f22dacb87d037e46acc057",
}
GUARDED_TUN = "46f876e9914ff6abb0d732a408ac11fa55e1206717ada04a34c0d86e4dfaeeda"


def require(condition, failure):
    if not condition:
        raise AssertionError(failure)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def worker_hashes(tun):
    if tun == "published":
        return PINNED
    if tun == "guard":
        return {**PINNED, "tun2socks.exe": GUARDED_TUN}
    if tun in tun_trace.HASHES:
        return {**PINNED, "tun2socks.exe": tun_trace.HASHES[tun]}
    require(tun in TEST_WORKERS, "Unknown test worker")
    return {**PINNED, "tun2socks.exe": TEST_WORKERS[tun]}


def verify_release(directory, tun="published"):
    receipt = json.loads((directory / "published-runtime-results.json").read_text())
    require(
        receipt.get("success") is True
        and receipt.get("runtime_source") == "published"
        and receipt.get("tag") == published.TAG == "xray-windows-v26.11.9-r2"
        and receipt.get("manifest_sha256") == published.MANIFEST_SHA256
        and receipt.get("archive_sha256") == published.ZIP_SHA256
        and receipt.get("core_sha256") == published.CORE_SHA256,
        "Expected the published r2 receipt",
    )
    require(
        digest(directory / "published-runtime-manifest-results.json") == published.MANIFEST_SHA256,
        "Release manifest changed",
    )
    require({name: digest(directory / name) for name in PINNED} == worker_hashes(tun), "Release worker changed")
    if tun == "guard":
        verify_guard_manifest(json.loads((directory / "guard-results.json").read_bytes()))


def verify_guard_manifest(manifest):
    require(manifest.get("success") is True and manifest.get("published") is False
            and manifest.get("go_version") == "go1.27.5"
            and manifest.get("source_commit") == "4127937ea7c450a5230b273f406c9410acec2be7"
            and manifest.get("queue_slots") == 4096 and manifest.get("ring_bytes") == 8 * 2**20
            and manifest.get("sha256") == GUARDED_TUN,
            "Unexpected Wintun worker manifest")


def workers_for(psutil, pid, directory, tun="published"):
    found = {}
    for worker in psutil.Process(pid).children():
        try:
            name = worker.name().lower()
            if name == "xray.exe" and worker.cmdline()[1:2] != ["run"]:
                continue  # transient statsquery
            if name in ("tun2socks.exe", "xray.exe"):
                require(name not in found, "Ambiguous VPN worker")
                actual = Path(worker.exe())
                # The service stages a protected copy of Xray.
                require(worker.ppid() == pid and digest(actual) == worker_hashes(tun)[name], "Foreign VPN worker")
                if name == "tun2socks.exe":
                    require(actual.samefile(directory / name), "Unexpected tun2socks path")
                found[name] = worker
        except psutil.NoSuchProcess:
            continue
    require(set(found) == {"xray.exe", "tun2socks.exe"}, "Missing live release worker")
    return found


def payload(nonce, index):
    return struct.pack("!I", index) + nonce + TAIL[index & 255]


def origin_bytes(document):
    key = "outbound>>>udp-origin>>>traffic>>>downlink"
    values = [str(row.get("value")) for row in document["stat"] if row.get("name") == key]
    require(len(values) == 1 and values[0].isascii() and values[0].isdigit(), "Missing UDP counter")
    return int(values[0])


def origin_snapshot(workers, port=None):
    # Read only the managed worker's existing StatsService. Never reset it.
    worker = workers["xray.exe"]
    core = Path(workers["tun2socks.exe"].exe()).with_name("xray.exe")
    available = {c.laddr.port for c in worker.net_connections(kind="tcp")
                 if c.status == "LISTEN" and c.laddr.ip == "127.0.0.1"}
    require(worker.is_running() and (port is None or port in available), "Lost managed StatsService")
    for candidate in ([port] if port is not None else sorted(available, key=lambda n: (n != 10086, n))):
        try:
            response = subprocess.check_output(
                [str(core), "api", "statsquery", f"-server=127.0.0.1:{candidate}", "-timeout=2"],
                timeout=5, text=True, stderr=subprocess.PIPE,
            )
            return candidate, origin_bytes(json.loads(response))
        except (ValueError, KeyError, TypeError, AssertionError, subprocess.SubprocessError):
            continue
    raise AssertionError("Missing managed udp-origin downlink")


def origin_packets(initial, warm, drained, sent, verified):
    unit, delta = warm - initial, drained - warm
    require(unit in (SIZE, SIZE + len(HEADER)), "UDP counter failed calibration")
    require(delta % unit == 0 and verified <= delta // unit <= sent, "Invalid UDP counter delta")
    return delta // unit


class Ledger:
    def __init__(self, planned, nonce, start):
        self.seen = bytearray(planned)
        self.nonce = nonce
        self.last = start
        self.gap = self.good = self.bad = self.duplicates = self.reordered = 0
        self.highest = -1

    def accept(self, data, now):
        num = int.from_bytes(data[:4], "big")
        if num >= len(self.seen) or payload(self.nonce, num) != data:
            self.bad += 1
        elif self.seen[num]:
            self.duplicates += 1
        else:
            self.reordered += num < self.highest
            self.highest = max(self.highest, num)
            self.seen[num] = 1
            self.good += 1
            self.gap = max(self.gap, now - self.last)
            self.last = now

    def result(self, sent, seconds, start):
        missing = len(self.seen) - self.good
        elapsed = max(seconds, self.last - start)
        ranges = []
        index = 0
        while len(ranges) < 64 and (index := self.seen.find(b"\x00", index, sent)) != -1:
            end = self.seen.find(b"\x01", index, sent)
            end = sent if end == -1 else end
            ranges.append([index, end])
            index = end
        return {
            "planned": len(self.seen),
            "sent": sent,
            "verified": self.good,
            "unsent": len(self.seen) - sent,
            "sent_missing": sent - self.good,
            "missing": missing,
            "first_missing": self.seen.find(b"\x00"),
            "first_lost_ranges": ranges,
            "corrupt": self.bad,
            "duplicates": self.duplicates,
            "reordered": self.reordered,
            "verified_bytes": self.good * SIZE,
            "max_gap_ms": self.gap * 1000,
            "last_verified_s": self.last - start,
            "measurement_s": elapsed,
            "mbps": self.good * SIZE * 8 / elapsed / 1e6,
        }


class ProcessCycles:
    """Read cumulative process cycles. Do not convert these to CPU time."""
    def __init__(self):
        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        self.open = dll.OpenProcess
        self.open.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        self.open.restype = wintypes.HANDLE
        self.query = dll.QueryProcessCycleTime
        self.query.argtypes = (wintypes.HANDLE, ctypes.POINTER(ctypes.c_ulonglong))
        self.query.restype = wintypes.BOOL
        self.close = dll.CloseHandle
        self.close.argtypes = (wintypes.HANDLE,)
        self.close.restype = wintypes.BOOL

    def __call__(self, pid):
        handle = self.open(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            value = ctypes.c_ulonglong()
            if not self.query(handle, ctypes.byref(value)):
                raise ctypes.WinError(ctypes.get_last_error())
            return value.value
        finally:
            if not self.close(handle):
                raise ctypes.WinError(ctypes.get_last_error())


def phase_arm(schedule, second):
    if schedule == "abba":
        return "ABBA"[(second // 5) % 4]
    return "B" if schedule == "sweep" else "A"


def phase_offset(base):
    # Across each second 512 groups move from zero to +1/1024 s,
    # back through zero to -1/1024 s, then back to zero. This avoids
    # locking one periodic sender to one phase of the Windows CPU timer.
    return (128 - abs((base // BURST + 128) % 512 - 256)) / 131072


def due_time(start, base, last, arm="A"):
    # Do not dump a backlog of 256 datagrams when a hosted VM resumes.
    # The origin can catch up at most 50% faster, one burst at a time.
    due = start + base / RATE + (phase_offset(base) if arm == "B" else 0)
    return max(due, last + BURST / (1.5 * RATE))


def send_packet(relay, peer, packet, deadline):
    """Wait for a writable socket only on would-block, never replay a send."""
    limit = min(deadline, time.perf_counter() + 0.5)
    while True:
        try:
            require(relay.sendto(packet, peer) == len(packet), "Incomplete origin write")
            return time.perf_counter()
        except BlockingIOError:
            delay = limit - time.perf_counter()
            require(delay > 0 and select.select([], [relay], [], delay)[1], "Origin blocked")


def wait_group(due, precise):
    # Reserve up to 300 us for a bounded clock check on the independent
    # sender. Never move a send before its due time.
    if precise:
        delay = due - time.perf_counter()
        if delay > 0.0003:
            time.sleep(delay - 0.0003)
        for _ in range(6000):
            if time.perf_counter() >= due:
                return
    while (delay := due - time.perf_counter()) > 0:
        time.sleep(delay)


def send(pipe, relay, peer, nonce, seconds, schedule, native=False):
    """Separate sender process, with bounded catch-up after scheduler jitter."""
    with pipe, relay:
        if native:
            relay.setblocking(False)
        else:
            relay.settimeout(0.5)
        bins = [0] * ((seconds + 2) * 10)
        pipe.send("ready")
        start = pipe.recv()
        last, lag = start - 1, 0
        deadline = start + seconds
        last_sent = start
        previous_first = None
        min_spacing = float("inf")
        max_send_gap = 0
        high, low, shifts = [], [], []
        recent = deque(maxlen=32)
        sent = 0
        for base in range(0, seconds * RATE, BURST):
            due = start + base / RATE
            arm = phase_arm(schedule, base // RATE)
            if schedule != "burst":
                due = due_time(start, base, last, arm)
            elif len(recent) == recent.maxlen:
                # Original stress schedule, including its 256-packet catch-up.
                due = max(due, recent[0] + recent.maxlen * BURST / (2 * RATE))
            # A series of late timer wakes can exhaust the spacing margin
            # well before the final eight groups. Use the precise wait while
            # behind by a full group or in the last half second. Do not
            # change the original rate, catch-up limit or hard deadline.
            behind = due - (start + base / RATE) >= BURST / RATE
            wait_group(due, native and (behind or deadline - due <= 0.5))
            now = time.perf_counter()
            if now >= deadline or pipe.poll():
                break
            recent.append(now)
            lag = max(lag, now - (start + base / RATE))
            for i in range(base, base + BURST):
                packet = HEADER + payload(nonce, i)
                if native:
                    if time.perf_counter() >= deadline:
                        break
                    stamp = send_packet(relay, peer, packet, deadline)
                else:
                    require(relay.sendto(packet, peer) == len(packet), "Incomplete origin write")
                    stamp = time.perf_counter()
                max_send_gap = max(max_send_gap, stamp - last_sent)
                last_sent = stamp
                bins[min(int((stamp - start) * 10), len(bins) - 1)] += 1
                if i == base:
                    if previous_first is not None:
                        min_spacing = min(min_spacing, stamp - previous_first)
                    previous_first = stamp
                    # Measure spacing from first send to first send. Charging
                    # the cost of the seven other sends on top of each minimum
                    # interval made a slow VM accumulate seconds of drift.
                    if native:
                        last = stamp
                    offset = phase_offset(base)
                    if abs(offset) >= 96 / 131072:
                        elapsed = stamp - (start + base / RATE)
                        (high if offset > 0 else low).append(elapsed)
                sent += 1
            if not native:
                last = time.perf_counter()
            if sent % RATE == 0:
                shifts.append(1000 * (statistics.median(high) - statistics.median(low)))
                high.clear()
                low.clear()
        pipe.send(dict(sent=sent, max_sender_lag_ms=lag * 1000, last_sent_s=last_sent - start,
                       phase_ms=shifts, sent_100ms=bins, max_send_gap_ms=max_send_gap * 1000,
                       min_group_ms=min_spacing * 1000 if previous_first is not None and
                       sent > BURST else None))


def udp_stats(family):
    # Host-wide MIB_UDPSTATS in Win32 field order. The first four counters
    # provide context for losses on IPv4 relays and the IPv6 receiver.
    values = (ctypes.c_uint32 * 5)()
    status = ctypes.windll.iphlpapi.GetUdpStatisticsEx(values, int(family))
    require(status == 0, f"GetUdpStatisticsEx returned {status}")
    return dict(zip(("received", "no_port", "errors", "sent"), values))


def tcp_stats(family):
    # MIB_TCPSTATS_LH. Host-wide context only, no addresses or process lists.
    values = (ctypes.c_uint32 * 15)()
    status = ctypes.windll.iphlpapi.GetTcpStatisticsEx(values, int(family))
    require(status == 0, f"GetTcpStatisticsEx returned {status}")
    return dict(zip(("in", "out", "retransmit"), values[9:12]))


def interface_stats():
    import psutil

    return {
        key: value._asdict()
        for key, value in psutil.net_io_counters(pernic=True, nowrap=False).items()
        if key.casefold() == "flutter_vless_tun"
    }


def snapshot(workers, start, verified, cycles=None, state=None):
    result = {"elapsed": time.perf_counter() - start, "verified": verified}
    if os.name == "nt":
        result["udp4"] = udp_stats(socket.AF_INET)
        result["udp6"] = udp_stats(socket.AF_INET6)
    for name, proc in workers.items():
        require(proc.is_running(), "VPN worker restarted")
        with proc.oneshot():
            t = proc.cpu_times()
            memory = proc.memory_info()
            result[name] = {"pid": proc.pid, "cpu": t.user + t.system, "rss": memory.rss}
            if os.name == "nt":
                result[name]["private"] = memory.private
                result[name]["cycles"] = cycles(proc.pid)
                result[name].update(user=t.user, system=t.system)
                if state is not None:
                    io = proc.io_counters()
                    result[name].update(read=io.read_bytes, written=io.write_bytes)
    if state is not None:
        # Compare all Wintun traffic with the known IPv6 flow. Read existing
        # counters only. A second statsquery per second disturbs this workload.
        result["wintun"] = interface_stats().get("flutter_vless_tun")
        result["tcp4"] = tcp_stats(socket.AF_INET)
        result["tcp6"] = tcp_stats(socket.AF_INET6)
        result["managed"] = smoke.read_traffic_state(state)
        result["sample_ms"] = 1000 * (time.perf_counter() - start - result["elapsed"])
    return result


def summarize(rows, seconds):
    names = ("xray.exe", "tun2socks.exe")

    def cpu(a, b):
        return sum(b[n]["cpu"] - a[n]["cpu"] for n in names) * 100 / (b["elapsed"] - a["elapsed"])

    widths = [b["elapsed"] - a["elapsed"] for a, b in zip(rows, rows[1:])]
    require(len(widths) >= 5 and min(widths) > 0, "Invalid sampling clock")
    for a, b in zip(rows, rows[1:]):
        for n in names:
            require(a[n].get("pid") == b[n].get("pid")
                    and all(b[n].get(k, 0) >= a[n].get(k, 0) for k in ("cpu", "cycles")),
                    "Worker changed or a cumulative counter moved backwards")
    intervals = [cpu(a, b) for a, b in zip(rows, rows[1:])]
    values = sorted(intervals)
    peak = intervals.index(values[-1])
    longest = span = 0
    for width, value in zip(widths, intervals):
        span = span + width if value >= 50 else 0
        longest = max(longest, span)
    rss = [sum(r[n]["rss"] for n in names) / 2**20 for r in rows]
    return {
        "mean_cpu": cpu(rows[0], rows[-1]),
        "p99_cpu": values[math.ceil(0.99 * len(values)) - 1],
        "peak_cpu": values[-1],
        "peak_end_s": rows[peak + 1]["elapsed"],
        "peak_width_s": widths[peak],
        "longest_high_s": longest,
        "zero_5s": {n: sum(a[n]["cpu"] == b[n]["cpu"]
                           for a, b in zip(rows[::5], rows[5::5])) for n in names},
        "high_intervals": sum(v >= 50 for v in values),
        "rolling_5s_peak": max(cpu(a, b) for a, b in zip(rows, rows[5:])),
        "min_width": min(widths),
        "max_width": max(widths),
        "intervals": len(values),
        "coverage": (len(values) == seconds and min(widths) > 0.5 and max(widths) < 1.5
                     and all(abs(row["elapsed"] - i) < 0.5 for i, row in enumerate(rows))),
        "rss_initial_mib": rss[0],
        "rss_final_mib": rss[-1],
        "rss_peak_mib": max(rss),
    }


def pending_reader(client):
    # FIONREAD reports the total queued bytes on Winsock datagram sockets.
    # It never consumes data. The exact byte ceiling need not divide by SIZE.
    api = ctypes.WinDLL("ws2_32")
    ioctl = api.ioctlsocket
    ioctl.argtypes = [ctypes.c_size_t, ctypes.c_long, ctypes.POINTER(ctypes.c_ulong)]
    ioctl.restype = ctypes.c_int
    value = ctypes.c_ulong()

    def pending():
        if ioctl(client.fileno(), 0x4004667F, ctypes.byref(value)) != 0:
            raise OSError(api.WSAGetLastError(), "FIONREAD")
        return value.value

    return pending


def receive(client, ledger, until, cancel):
    # Keep process inspection and occupancy sampling off the receive thread.
    while not cancel.is_set() and time.perf_counter() < until:
        try:
            data = client.recv(65535)
        except TimeoutError:
            continue
        ledger.accept(data, time.perf_counter())


def queue_peak(pending, capacity, start, deadline, ledger):
    peak = dict(bytes=-1, full=0, reads=0)
    while True:
        now = time.perf_counter()
        queued = pending()
        peak["reads"] += 1
        peak["full"] += int(queued >= capacity)
        if queued > peak["bytes"]:
            peak.update(bytes=queued, elapsed=now - start, verified=ledger.good)
        delay = deadline - time.perf_counter()
        if delay <= 0:
            return peak
        time.sleep(min(delay, 0.01))


def inline_receive(client, ledger, workers, cycles, start, seconds, control, peer, report):
    """Reproduce the original serial sampler from the release ABBA pilot."""
    rows = report["samples"] = [snapshot(workers, start, 0, cycles)]
    while True:
        now = time.perf_counter()
        if len(rows) <= seconds and now >= start + len(rows):
            with control.lock:
                require(
                    list(control.controls.values()) == [peer[0]] and not control.errors,
                    "Lost local SOCKS control",
                )
            rows.append(snapshot(workers, start, ledger.good, cycles))
        if now >= start + seconds + 2:
            break
        try:
            data = client.recv(65535)
        except TimeoutError:
            continue
        ledger.accept(data, time.perf_counter())
    return rows


def sample_and_receive(client, ledger, workers, cycles, start, seconds, control, peer, report,
                       native=None, state=None):
    rows = report["samples"] = []
    pending = pending_reader(client) if os.name == "nt" else lambda: 0
    cancel = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        observed = native or ledger
        reader = (pool.submit(native.drain, start) if native else
                  pool.submit(receive, client, ledger, start + seconds + 2, cancel))
        try:
            if native:
                while not native.state.ready and not reader.done() and time.perf_counter() < start:
                    time.sleep(0.001)
                if reader.done():
                    reader.result()
                require(native.state.ready and time.perf_counter() < start, "Late native reader")
            for second in range(seconds + 1):
                peak = queue_peak(pending, report["sink_bytes"], start, start + second, observed)
                if reader.done():
                    reader.result()
                    raise AssertionError("Reader finished before the final sample")
                with control.lock:
                    require(list(control.controls.values()) == [peer[0]] and not control.errors,
                            "Lost local SOCKS control")
                row = snapshot(workers, start, observed.good, cycles, state)
                row["queue"] = peak
                rows.append(row)
            reader.result(timeout=5)
            if native:
                native.finish(report, start)
        finally:
            cancel.set()
            if native and not reader.done():
                native.state.cancel = 1
    report["max_queued_bytes"] = max(r["queue"]["bytes"] for r in rows)
    report["full_queue_samples"] = sum(r["queue"]["full"] for r in rows)
    return rows


def measure(client, relay, peer, control, workers, nonce, seconds, report, schedule="paced", state=None, side=None):
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    native = report["reader"] == "native"
    sender = ctx.Process(target=send, args=(child, relay, peer, nonce, seconds, schedule, native), daemon=True)
    with parent, child:
        sender.start()
        child.close()
        try:
            require(parent.poll(15) and parent.recv() == "ready", "Sender failed to start")
            if os.name == "nt":
                report["interface_start"] = interface_stats()
                report["udp_start"] = [udp_stats(socket.AF_INET), udp_stats(socket.AF_INET6)]
            cycles = ProcessCycles() if os.name == "nt" else None
            client.settimeout(0.025)
            ledger = Ledger(seconds * RATE, nonce, 0)
            endpoint = NativeReceiver(client, seconds, ledger, TAIL) if native else None
            start = ledger.last = time.perf_counter() + 0.25
            if native and os.name == "nt":
                report["clock_start"] = tun_trace.clock_pair(start)
            parent.send(start)
            if side:
                side.start(start, report)
            args = (client, ledger, workers, cycles, start, seconds, control, peer, report)
            if native:
                rows = sample_and_receive(*args, native=endpoint, state=state)
            else:
                time.sleep(max(0, start - time.perf_counter()))
                reader = sample_and_receive if report["reader"] == "threaded" else inline_receive
                rows = reader(*args)
            require(parent.poll(5), "Sender did not finish")
            report.update(parent.recv())
            report.update(ledger.result(report["sent"], seconds, start))
            if os.name == "nt":
                report["udp_end"] = [udp_stats(socket.AF_INET), udp_stats(socket.AF_INET6)]
                report["interface_end"] = interface_stats()
            sender.join(5)
            require(sender.exitcode == 0, "Sender exit failed")
            report.update(summarize(rows, seconds))
            if native:
                if os.name == "nt":
                    report["clock_end"] = tun_trace.clock_pair(start)
                report["timing"] = timing(report)
                report["review"] = review(report)
        finally:
            if sender.is_alive():
                sender.terminate()
                sender.join(5)
            sender.close()


class SingleControl(smoke.IPv6PayloadState):
    """Never allow a replacement SOCKS control, even from the same IP."""

    def __init__(self):
        super().__init__()
        self.opened = False

    def control_open(self, sock, source):
        with self.lock:
            if self.opened:
                self.errors.append("Unexpected second UDP association")
                return False
            self.opened = True
        return super().control_open(sock, source)


def exchange(client, relay, control, address, nonce, seq):
    body = payload(nonce, seq)
    client.settimeout(5)
    relay.settimeout(5)
    require(client.send(body) == SIZE, "Challenge write failed")
    packet, peer = relay.recvfrom(65535)
    with control.lock:
        require(
            not control.closed
            and not control.errors
            and list(control.controls.values()) == [address]
            and peer[0] == address
            and packet == HEADER + body,
            "Unexpected local SOCKS association",
        )
    require(
        relay.sendto(packet, peer) == len(packet) and client.recv(65535) == body,
        "IPv6 challenge did not return intact",
    )
    return peer


def transfer(report, workers, relay, control, address, state, seconds, sink, side=None):
    nonce = os.urandom(16)
    source = smoke.tunnel_ipv6_address()
    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as client:
        client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, sink * 2**20)
        report["sink_bytes"] = client.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        require(report["sink_bytes"] == sink * 2**20, "Test receiver capacity was clamped")
        client.connect((TARGET, PORT))
        require(
            ipaddress.ip_address(client.getsockname()[0]) == ipaddress.ip_address(source),
            "IPv6 did not select the owned Wintun address",
        )
        peer = exchange(client, relay, control, address, nonce, 0xFFFFFFFF)
        api, initial = origin_snapshot(workers)
        require(peer == exchange(client, relay, control, address, nonce, 0xFFFFFFFD), "Changed UDP peer")
        _, warm = origin_snapshot(workers, api)
        before = smoke.await_traffic_baseline(state, True)
        measure(client, relay, peer, control, workers, nonce, seconds, report, report["schedule"], state, side)
        _, drained = origin_snapshot(workers, api)
        report["origin_bytes"] = [initial, warm, drained]
        report["origin_packets"] = origin_packets(initial, warm, drained, report["sent"], report["verified"])
        report["same_association"] = peer == exchange(client, relay, control, address, nonce, 0xFFFFFFFE)
        after = smoke.await_traffic_counters(state, before, True, True,
                                             minimum_download=report["verified_bytes"])
        report["tunnel_bytes"] = after["download"] - before["download"]


def stop(child, path, timeout):
    path.touch()
    if child.poll() is None:
        try:
            child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)
            raise


def run(directory, seconds, sink, report, tun="published"):
    import psutil

    verify_release(directory, tun)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        # Route selection only. The SOCKS server never forwards off this host.
        route.connect(("192.0.2.1", 9))
        address = route.getsockname()[0]
    probe = directory / "runtime_probe.exe"
    profile, state, flag, guard_flag = [
        directory / ("udp-r2" + s) for s in (".json", ".state.json", ".stop", ".guard-stop")
    ]
    require(not any(p.exists() for p in (profile, state, flag, guard_flag)), "Stale output")
    require(smoke.native(probe, "policy-count") == "0", "Existing protection policy")
    smoke.REAL_DNS = True
    with ExitStack() as servers:
        dns = smoke.Server((address, 0), smoke.DirectDns)
        dns.questions, dns.questions_lock = [], threading.Lock()
        smoke.start_profile_server(servers, dns)
        proxy, relay = smoke.socks_datagram_pair(address, None)
        servers.enter_context(relay)
        proxy.verify_request = lambda request, source: source[0] == address
        control = proxy.ipv6_payload = SingleControl()
        smoke.start_profile_server(servers, proxy)
        servers.callback(control.close)
        config = {
            "dns": {"servers": [f"tcp://{address}:{dns.server_address[1]}"]},
            "outbounds": [
                {"protocol": "freedom", "tag": "runner-direct"},
                {
                    "protocol": "socks",
                    "tag": "udp-origin",
                    "settings": {"servers": [{"address": address, "port": proxy.server_address[1]}]},
                },
            ],
            "routing": {
                "domainStrategy": "AsIs",
                "rules": [
                    {
                        "type": "field",
                        "network": "udp",
                        "port": str(PORT),
                        "ip": [TARGET + "/128"],
                        "outboundTag": "udp-origin",
                    }
                ],
            },
        }
        side = None
        if report.get("delayed_reads"):
            require((seconds == 180 and tun in tun_trace.HASHES and sink == 2)
                    or (tun == "guard" and seconds in (180, 3600) and sink in (2, 8)),
                    "Delayed reads require a separate trace or candidate trial")
            side = udp_side_flow.SideFlow(servers, address, config)
        profile.write_text(json.dumps(config), encoding="utf-8")
        with (directory / "udp-r2-service.log").open("x") as log:
            process = subprocess.Popen(
                [str(probe), "run-vpn", str(profile), str(seconds + 150), str(flag), str(state)],
                cwd=directory,
                stdout=log,
                stderr=log,
            )
            guard = None
            try:
                guard = subprocess.Popen(
                    [str(probe), "guard", str(process.pid), str(seconds + 195), str(guard_flag)],
                    cwd=directory,
                    stdout=log,
                    stderr=log,
                )
                smoke.await_state(state, True, timeout=50)
                ready = time.perf_counter()
                workers = workers_for(psutil, process.pid, directory, tun)
                report["live_sha256"] = worker_hashes(tun)
                if tun in tun_trace.HASHES:
                    # Decouple tunnel age from packet number. The idle lead
                    # does not enter the offered load or CPU denominator.
                    time.sleep(31)
                report["ready_to_transfer_s"] = time.perf_counter() - ready
                transfer(report, workers, relay.socket, control, address, state, seconds, sink, side)
                if tun in tun_trace.HASHES:
                    report["trace"] = tun_trace.last_snapshot(directory / "tun-trace.jsonl")
                stop(process, flag, 18)
                report["cleanup"] = (
                    process.returncode == 0
                    and smoke.native(probe, "policy-count") == "0"
                    and not any(p.is_running() for p in workers.values())
                )
                if side:
                    side.finish(report)
            finally:
                try:
                    stop(process, flag, 18)
                    smoke.native(probe, "release-protection")
                finally:
                    if guard is not None:
                        stop(guard, guard_flag, 10)
    control.require_clean()
    verify_release(directory, tun)


def timing(report):
    phases = report["phase_ms"]
    seconds = report["seconds"]
    arm = report["schedule"]
    deviations = [abs(shift - (1.708984375 if phase_arm(arm, i) == "B" else 0))
                  for i, shift in enumerate(phases)]
    confirmed = sum(sum(d <= 0.4 for d in deviations[i:i + 5]) >= 4
                    for i in range(0, seconds, 5))
    spacing = report["min_group_ms"]
    return {
        "confirmed_blocks": confirmed,
        "blocks": seconds // 5,
        "complete": (len(phases) == seconds and report["last_sent_s"] <= seconds
                     and report["max_sender_lag_ms"] < 1000
                     and (arm == "burst" or (spacing is not None
                          and spacing + 0.0001 >= 1000 * BURST / (1.5 * RATE)))),
    }


def review(report):
    # Keep manual investigation separate from the automated delivery gate.
    flags = []
    if report["high_intervals"]:
        flags.append("peak")
    if report["longest_high_s"] > 5 or report["rolling_5s_peak"] >= 50:
        flags.append("sustained")
    if any(report["zero_5s"].values()):
        flags.append("zero-worker-time")
    if report["timing"]["confirmed_blocks"] != report["timing"]["blocks"]:
        flags.append("phase")
    if report["full_queue_samples"]:
        flags.append("full-queue")
    return flags


def delivery_passes(report):
    if report.get("delayed_reads") and not udp_side_flow.complete(report.get("side_replies", []),
                                                                 report["seconds"]):
        return False
    if report.get("tun_build") in tun_trace.HASHES and not tun_trace.exact(report):
        return False
    if report.get("reader") == "native":
        seconds = report["seconds"]
        if (not timing(report)["complete"] or report["planned"] != seconds * RATE
                or report["sink_bytes"] != report["sink_mib"] * 2**20
                or any(len(report[k]) != (seconds + 2) * 10 or min(report[k]) < 0 or
                       sum(report[k]) != report["planned"] for k in ("sent_100ms", "received_100ms"))):
            return False
    return (
        report["verified"] == report["planned"] == report["sent"] == report["origin_packets"]
        and report["verified_bytes"] == report["planned"] * SIZE
        and not any(report[k] for k in ("corrupt", "duplicates", "reordered", "unsent", "sent_missing"))
        and report["tunnel_bytes"] >= report["verified_bytes"]
        and report["same_association"]
        and report["cleanup"]
        and report["max_gap_ms"] < 1000
        and report["mbps"] >= 41.93
    )


def passes(report):
    return (delivery_passes(report) and report["coverage"]
            and 0 < report["mean_cpu"] < 35 and 0 < report["p99_cpu"] < 50
            and report.get("peak_cpu", 0) < 300)


def require_host(directory):
    expected = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "RUNNER_ENVIRONMENT": "github-hosted",
        "RUNNER_ARCH": "X64",
        "RUNNER_OS": "Windows",
        "VLESS_FIXTURE_RUNTIME_SOURCE": "published",
    }
    require(
        os.name == "nt"
        and __debug__
        and all(os.getenv(k) == v for k, v in expected.items())
        and (directory / "release-admitted").is_file(),
        "Requires a fresh hosted Windows runner",
    )


def trial(directory, seconds, sink, schedule, reader, tun="published", *, delayed_reads=False):
    result = dict(seconds=seconds, sink_mib=sink, schedule=schedule, tun_build=tun,
                  reader=reader, success=False, tag=published.TAG, delayed_reads=delayed_reads)
    try:
        run(directory, seconds, sink, result, tun)
        result["delivery_success"] = delivery_passes(result)
        result["success"] = passes(result)
    finally:
        (directory / "udp-r2-results.json").write_text(json.dumps(result), encoding="utf-8")
        print(json.dumps({k: v for k, v in result.items()
                          if k not in ("samples", "phase_ms", "received_100ms", "sent_100ms")}), flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--seconds", type=int, required=True, choices=(180, 720, 3600))
    parser.add_argument("--reader", choices=("native", "threaded", "inline"), default="native")
    parser.add_argument("--schedule", choices=("paced", "burst", "sweep", "abba"), default="sweep")
    parser.add_argument("--sink", type=int, required=True, choices=(2, 8))
    parser.add_argument("--worker", choices=("published", "guard"), default="published")
    parser.add_argument("--delayed-reads", action="store_true")
    args = parser.parse_args()
    directory = args.directory.resolve()
    require_host(directory)
    require(not args.delayed_reads or (args.worker == "guard" and args.seconds in (180, 3600)),
            "Injected reads require a separate candidate pilot or hour")
    if not trial(directory, args.seconds, args.sink, args.schedule, args.reader, args.worker,
                 delayed_reads=args.delayed_reads)["success"]:
        raise SystemExit(1)
