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
import runtime_smoke as smoke

SIZE, RATE, BURST = 1280, 4096, 8
TARGET, PORT = smoke.IPV6_PAYLOAD_TARGET, smoke.IPV6_PAYLOAD_PORT
HEADER = b"\x00\x00\x00\x04" + socket.inet_pton(socket.AF_INET6, TARGET) + struct.pack("!H", PORT)
TAIL = tuple(bytes((start + n * 31) & 255 for n in range(20, SIZE)) for start in range(256))
PINNED = {
    "xray.exe": published.CORE_SHA256,
    "tun2socks.exe": "a1f8ac84852ed9a9c7a50949cd0290b6f1594e118bf053416b9b55b7cd7ae414",
    "wintun.dll": "e5da8447dc2c320edc0fc52fa01885c103de8c118481f683643cacc3220dafce",
}


def require(condition, failure):
    if not condition:
        raise AssertionError(failure)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_release(directory):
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
    require({name: digest(directory / name) for name in PINNED} == PINNED, "Release worker changed")


def workers_for(psutil, pid, directory):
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
                require(worker.ppid() == pid and digest(actual) == PINNED[name], "Foreign VPN worker")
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


def send(pipe, relay, peer, nonce, seconds, schedule):
    """Separate sender process, with bounded catch-up after scheduler jitter."""
    with pipe, relay:
        relay.settimeout(0.5)
        pipe.send("ready")
        start = pipe.recv()
        last, lag = start - 1, 0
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
            while (delay := due - time.perf_counter()) > 0:
                time.sleep(delay)
            now = time.perf_counter()
            if now >= start + seconds or pipe.poll():
                break
            recent.append(now)
            lag = max(lag, now - (start + base / RATE))
            for i in range(base, base + BURST):
                packet = HEADER + payload(nonce, i)
                require(relay.sendto(packet, peer) == len(packet), "Incomplete origin write")
                if i == base:
                    offset = phase_offset(base)
                    if abs(offset) >= 96 / 131072:
                        elapsed = time.perf_counter() - (start + base / RATE)
                        (high if offset > 0 else low).append(elapsed)
                sent += 1
            last = time.perf_counter()
            if sent % RATE == 0:
                shifts.append(1000 * (statistics.median(high) - statistics.median(low)))
                high.clear()
                low.clear()
        pipe.send((sent, lag * 1000, last - start, shifts))


def udp_stats(family):
    # Host-wide MIB_UDPSTATS in Win32 field order. The first four counters
    # provide context for losses on IPv4 relays and the IPv6 receiver.
    values = (ctypes.c_uint32 * 5)()
    status = ctypes.windll.iphlpapi.GetUdpStatisticsEx(values, int(family))
    require(status == 0, f"GetUdpStatisticsEx returned {status}")
    return dict(zip(("received", "no_port", "errors", "sent"), values))


def interface_stats():
    import psutil

    return {
        key: value._asdict()
        for key, value in psutil.net_io_counters(pernic=True, nowrap=False).items()
        if key.casefold() == "flutter_vless_tun"
    }


def snapshot(workers, start, verified, cycles=None):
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
    return result


def summarize(rows, seconds):
    names = ("xray.exe", "tun2socks.exe")

    def cpu(a, b):
        return sum(b[n]["cpu"] - a[n]["cpu"] for n in names) * 100 / (b["elapsed"] - a["elapsed"])

    widths = [b["elapsed"] - a["elapsed"] for a, b in zip(rows, rows[1:])]
    values = sorted(cpu(a, b) for a, b in zip(rows, rows[1:]))
    rss = [sum(r[n]["rss"] for n in names) / 2**20 for r in rows]
    return {
        "mean_cpu": cpu(rows[0], rows[-1]),
        "p99_cpu": values[math.ceil(0.99 * len(values)) - 1],
        "peak_cpu": values[-1],
        "high_intervals": sum(v >= 50 for v in values),
        "rolling_5s_peak": max(cpu(a, b) for a, b in zip(rows, rows[5:])),
        "min_width": min(widths),
        "max_width": max(widths),
        "intervals": len(values),
        "coverage": (len(values) == seconds and min(widths) > 0.5 and max(widths) < 1.5),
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


def sample_and_receive(client, ledger, workers, cycles, start, seconds, control, peer, report):
    rows = report["samples"] = []
    pending = pending_reader(client) if os.name == "nt" else lambda: 0
    cancel = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        reader = pool.submit(receive, client, ledger, start + seconds + 2, cancel)
        try:
            for second in range(seconds + 1):
                peak = queue_peak(pending, report["sink_bytes"], start, start + second, ledger)
                if reader.done():
                    reader.result()
                    raise AssertionError("Reader finished before the final sample")
                with control.lock:
                    require(list(control.controls.values()) == [peer[0]] and not control.errors,
                            "Lost local SOCKS control")
                row = snapshot(workers, start, ledger.good, cycles)
                row["queue"] = peak
                rows.append(row)
            reader.result(timeout=5)
        finally:
            cancel.set()
    report["max_queued_bytes"] = max(r["queue"]["bytes"] for r in rows)
    report["full_queue_samples"] = sum(r["queue"]["full"] for r in rows)
    return rows


def measure(client, relay, peer, control, workers, nonce, seconds, report, schedule="paced"):
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    sender = ctx.Process(target=send, args=(child, relay, peer, nonce, seconds, schedule), daemon=True)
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
            start = time.perf_counter() + 0.25
            ledger = Ledger(seconds * RATE, nonce, start)
            parent.send(start)
            time.sleep(max(0, start - time.perf_counter()))
            reader = sample_and_receive if report["reader"] == "threaded" else inline_receive
            rows = reader(client, ledger, workers, cycles, start, seconds, control, peer, report)
            require(parent.poll(5), "Sender did not finish")
            sent, report["max_sender_lag_ms"], report["last_sent_s"], report["phase_ms"] = parent.recv()
            report.update(ledger.result(sent, seconds, start))
            if os.name == "nt":
                report["udp_end"] = [udp_stats(socket.AF_INET), udp_stats(socket.AF_INET6)]
                report["interface_end"] = interface_stats()
            sender.join(5)
            require(sender.exitcode == 0, "Sender exit failed")
            report.update(summarize(rows, seconds))
        finally:
            if sender.is_alive():
                sender.terminate()
                sender.join(5)
            sender.close()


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


def transfer(report, workers, relay, control, address, state, seconds, sink):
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
        measure(client, relay, peer, control, workers, nonce, seconds, report, report["schedule"])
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


def run(directory, seconds, sink, report):
    import psutil

    verify_release(directory)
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
        control = proxy.ipv6_payload = smoke.IPv6PayloadState()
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
                workers = workers_for(psutil, process.pid, directory)
                report["live_sha256"] = PINNED
                transfer(report, workers, relay.socket, control, address, state, seconds, sink)
                stop(process, flag, 18)
                report["cleanup"] = (
                    process.returncode == 0
                    and smoke.native(probe, "policy-count") == "0"
                    and not any(p.is_running() for p in workers.values())
                )
            finally:
                try:
                    stop(process, flag, 18)
                    smoke.native(probe, "release-protection")
                finally:
                    if guard is not None:
                        stop(guard, guard_flag, 10)
    control.require_clean()
    verify_release(directory)


def passes(report):
    return (
        report["verified"] == report["planned"] == report["sent"] == report["origin_packets"]
        and not any(report[k] for k in ("corrupt", "duplicates", "reordered"))
        and report["tunnel_bytes"] >= report["verified_bytes"]
        and report["same_association"]
        and report["cleanup"]
        and report["coverage"]
        and report["mean_cpu"] < 35
        and report["p99_cpu"] < 50
        and report["max_gap_ms"] < 1000
        and report["mbps"] >= 41.93
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--seconds", type=int, required=True, choices=(180, 3600))
    parser.add_argument("--reader", choices=("threaded", "inline"), default="threaded")
    parser.add_argument("--schedule", choices=("paced", "burst", "sweep", "abba"), default="paced")
    parser.add_argument("--sink", type=int, required=True, choices=(2, 8))
    args = parser.parse_args()
    directory = args.directory.resolve()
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
    result = dict(seconds=args.seconds, sink_mib=args.sink, schedule=args.schedule,
                  reader=args.reader, success=False, tag=published.TAG)
    try:
        run(directory, args.seconds, args.sink, result)
        result["success"] = passes(result)
    finally:
        (directory / "udp-r2-results.json").write_text(json.dumps(result), encoding="utf-8")
        print(json.dumps({k: v for k, v in result.items() if k not in ("samples", "phase_ms")}), flush=True)
    if not result["success"]:
        raise SystemExit(1)
