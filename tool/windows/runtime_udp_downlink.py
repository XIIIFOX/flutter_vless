"""One-way UDP over the real Wintun, tun2socks and Xray on a disposable runner.

The SOCKS peer is a test origin. It never forwards a datagram. It accepts a
single nonce-bearing setup packet for one documentation IP and sends numbered
replies to that same local client while its association is live.
"""
from array import array
from bisect import bisect_right
from collections import deque
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass
from itertools import chain
import errno
import ipaddress
import json
import math
import os
import select
import socket
import struct
import subprocess
import threading
import runtime_udp_phase as phase
import time

import runtime_smoke as smoke
import runtime_udp_witness as witness
import runtime_udp_spawn as spawn


SIZE, RATE, SECONDS = 1280, 4096, 60
COUNT = RATE * SECONDS
BURST, GROUPS = 8, 32
PAUSE = 0.010
SEND_TIMEOUT = 0.5
ORIGIN_KEY = "outbound>>>udp-origin>>>traffic>>>downlink"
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
    family = family.removesuffix("-limited")
    target = {"udp-ipv4": smoke.PROFILE_TUN_TARGET, "udp-ipv6": smoke.IPV6_PAYLOAD_TARGET}[family]
    # Like the existing IPv6 smoke test, the outer peer must be reachable on
    # Xray's pinned underlay. No packet is forwarded to the documentation IP.
    proxy, relay = smoke.socks_datagram_pair(address, None)
    servers.enter_context(relay)
    proxy.verify_request = lambda request, source: source[0] == address
    isolated = spawn.requested(os.getenv("UDP_DURATION"))
    control = proxy.ipv6_payload = spawn.Association() if isolated else smoke.IPv6PayloadState()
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
    if isinstance(endpoint.control, spawn.Association):
        endpoint.control.qualify(relay, peer)
    return peer


def origin_bytes(document):
    # Protobuf JSON serializes 64-bit counters as decimal strings. Ambiguous
    # names, missing values and foreign outbound counters must never count.
    values = [row.get("value") for row in document["stat"] if row.get("name") == ORIGIN_KEY]
    if len(values) != 1 or not str(values[0]).isascii() or not str(values[0]).isdigit():
        raise ValueError("Missing or ambiguous UDP origin downlink")
    return int(values[0])


def read_origin(worker, core, port):
    if not worker.is_running() or not any(c.status == "LISTEN" and c.laddr.ip == "127.0.0.1"
            and c.laddr.port == port for c in worker.net_connections(kind="tcp")):
        raise AssertionError("Lost the serving worker's StatsService")
    raw = subprocess.check_output([str(core), "api", "statsquery", f"-server=127.0.0.1:{port}", "-timeout=2"],
                                  timeout=5, text=True)
    return origin_bytes(json.loads(raw))


class OriginCounter:
    """Observe the existing managed StatsService without resetting any counters."""

    def __init__(self, worker, core):
        self.worker, self.core, self.port = worker, core, None
        self.data = {"key": ORIGIN_KEY, "datagrams": None}

    def snapshot(self, stage):
        if "error" in self.data:
            return
        try:
            if self.port is None:
                from runtime_tcp_churn import owned_stats_port
                self.port = owned_stats_port(self.worker, self.core)
            self.data[stage] = read_origin(self.worker, self.core, self.port)
        except (OSError, ValueError, AssertionError, subprocess.SubprocessError, KeyError, TypeError, AttributeError) as error:
            self.data.update(error=type(error).__name__, failed_stage=stage)

    def calibrate(self, client, endpoint, peer, nonce):
        # Exclude SOCKS setup bytes and measure exactly one full-size reply
        # over the warmed association. This is outside the measured minute.
        self.snapshot("before_calibration")
        endpoint.verify_peer(peer)
        body = payload(nonce, 0xfffffffe)
        packet = endpoint.header() + body
        if endpoint.relay.sendto(packet, peer) != len(packet) or client.recv(65535) != body:
            raise AssertionError("UDP calibration reply was not returned intact")
        self.snapshot("before_load")

    def finish(self, header_size, sent, verified):
        self.snapshot("after_drain")
        data = self.data
        if "error" in data:
            return False
        unit = data["unit_bytes"] = data["before_load"] - data["before_calibration"]
        delta = data["delta_bytes"] = data["after_drain"] - data["before_load"]
        if unit not in (SIZE, SIZE + header_size) or delta < 0 or delta % unit:
            data["error"] = "Uncalibrated or non-integral byte delta"
            return False
        packets = data["datagrams"] = delta // unit
        if not verified <= packets <= sent:
            data["error"] = "Counter outside sent and verified bounds"
            return False
        data.update(before_counter_missing=sent - packets, after_counter_missing=packets - verified)
        return True


class Sender:
    """Absolute deadlines and the same bounded catch-up as the Mac recovery run."""

    def __init__(self, *, limited=False, trace=False, phase_arm=None):
        self.phase_arm = phase_arm
        self.direct = phase_arm in phase.LENGTH
        self.waits = 0
        self.gaps = {}
        # At 4096 packets/s the original can start 32 groups per 31.25 ms
        # (2x recovery), the limited variant four per 6.25 ms (1.25x).
        self.groups, self.multiplier = (4, 1.25) if limited else (GROUPS, 2)
        self.completed = array("d") if trace else None
        self.sent = 0
        self.began = array("d")
        self.end = None
        self.error = None
        self.cancel = threading.Event()

    def send_direct(self, relay, packet, peer, started):
        # CPython's positive timeout path selects before every sendto.
        # Avoid that extra syscall on a writable test socket. Only retry
        # an unaccepted datagram, using one deadline across false wakes.
        while True:
            try:
                return relay.sendto(packet, peer)
            except OSError as error:
                if (error.errno not in (errno.EAGAIN, errno.EWOULDBLOCK, 10035)
                        and getattr(error, "winerror", None) != 10035):
                    raise
            self.waits += 1
            remaining = started + SEND_TIMEOUT - time.perf_counter()
            if remaining <= 0 or not select.select([], [relay], [], remaining)[1]:
                raise TimeoutError("UDP origin write readiness expired")
            if time.perf_counter() >= started + SEND_TIMEOUT:
                raise TimeoutError("UDP origin write deadline expired")

    def run(self, start, endpoint, peer, nonce):
        recent = deque(maxlen=self.groups)
        header = endpoint.header()
        previous = start
        try:
            for base in range(0, COUNT, BURST):
                target = due = start + (phase.deadline(base, self.phase_arm) if self.phase_arm else base / RATE)
                if len(recent) == self.groups:
                    due = max(due, recent[0] + self.groups * BURST / (self.multiplier * RATE))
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
                    if self.direct:
                        waits = self.waits
                        before = time.perf_counter()
                        size = self.send_direct(endpoint.relay, packet, peer, before)
                    else:
                        size = endpoint.relay.sendto(packet, peer)
                    if size != len(packet):
                        raise AssertionError("Short datagram send")
                    if self.completed is not None:
                        done = time.perf_counter()
                        self.completed.append(done)
                        if self.direct and done - previous >= PAUSE:
                            # These are Python observations, including
                            # preemption and any delay reacquiring the GIL.
                            self.gaps[number] = dict(
                                before_send_ms=(before - previous) * 1000,
                                send_call_ms=(done - before) * 1000,
                                recovery_hold_ms=(due - target) * 1000,
                                group_late_ms=(now - due) * 1000,
                                readiness_waits=self.waits - waits)
                        previous = done
                    self.sent += 1
        except Exception as error:
            self.error = type(error).__name__
        finally:
            self.end = time.perf_counter()


class Receiver:
    def __init__(self, start, *, trace=False):
        self.pauses = [] if trace else None
        self.seen = bytearray(COUNT)
        self.received = self.duplicates = self.reordered = self.bad = 0
        self.last = start
        self.gap = 0
        self.highest = -1
        self.delays = array("d")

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
        if self.pauses is not None and now - self.last >= PAUSE:
            self.pauses.append((number, self.last, now))
        self.highest = max(number, self.highest)
        self.gap = max(self.gap, now - self.last)
        self.last = now
        if number % BURST == 0:
            self.delays.append((now - begins[number // BURST]) * 1000)


def timeline(start, sender, rx):
    """Relate missing IDs to sendto returns, without claiming a kernel timestamp."""
    completed = sender.completed
    assert len(completed) == sender.sent

    def event(number, previous, now):
        return dict(first_id_after_gap=number, resumed_ms=(now - start) * 1000, gap_ms=(now - previous) * 1000)

    send_pauses, ends = [], []
    sent_near = missing_near = 0
    previous = start
    for number, now in enumerate(completed):
        if now - previous >= PAUSE:
            send_pauses.append(dict(event(number, previous, now), **sender.gaps.get(number, {})))
            ends.append(now)
        if ends and now - ends[-1] < 0.1:
            sent_near += 1
            missing_near += not rx.seen[number]
        previous = now

    missing, begin, count = [], 0, 0
    while begin < sender.sent:
        if rx.seen[begin]:
            begin += 1
            continue
        end = begin
        while end + 1 < sender.sent and not rx.seen[end + 1]:
            end += 1
        count += end - begin + 1
        first = completed[begin]
        prior = bisect_right(ends, first) - 1
        missing.append(dict(first_id=begin, last_id=end, first_send_ms=(first - start) * 1000,
                            last_send_ms=(completed[end] - start) * 1000,
                            prior_pause_ms=send_pauses[prior]["gap_ms"] if prior >= 0 else None,
                            since_resume_ms=(first - ends[prior]) * 1000 if prior >= 0 else None))
        begin = end + 1
    return dict(pause_threshold_ms=PAUSE * 1000, sender_clock="sendto return", sender_pauses=send_pauses,
                receiver_pauses=[event(*row) for row in rx.pauses], missing_ids=count, missing_ranges=missing,
                sent_within_100ms_of_resume=sent_near, missing_within_100ms_of_resume=missing_near)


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
        deltas = [b["processes"][name]["cpu_seconds"] - a["processes"][name]["cpu_seconds"]
                  for name in roles]
        delivered = (b["payload_bytes"] - a["payload_bytes"]) // SIZE
        # A hosted runner reported unchanged process times for both workers
        # while 25 MiB crossed Wintun. Keep the receipt and flag the CPU sample.
        covered = (all(math.isfinite(dt) and dt >= 0 for dt in deltas)
                   and (not delivered or sum(deltas) > 0))
        windows.append(dict(seconds=seconds, end_s=b["seconds"], cpu_pct=sum(deltas) * 100 / seconds,
                            cpu_covered=covered, sent=b["sent"] - a["sent"], verified=delivered))
    verified = rx.received
    missing = sender.sent - verified
    peak = max(row["cpu_pct"] for row in windows)
    gap = max(rx.gap, sender.end - rx.last)
    mbps = verified * SIZE * 8 / duration / 1e6
    checks = dict(sender=sender.error is None and sender.sent == COUNT,
                  integrity=not (missing or rx.duplicates or rx.bad or rx.reordered) and rx.highest < sender.sent,
                  speed=mbps >= 0.99 * RATE * SIZE * 8 / 1e6,
                  progress=gap < 1 and len(windows) == SECONDS // 5 and all(w["verified"] for w in windows),
                  cpu_coverage=all(w["cpu_covered"] for w in windows), cpu=peak < 50)
    return dict(planned=COUNT, sent=sender.sent, unsent=COUNT - sender.sent, sender_error=sender.error,
                verified=verified, missing=missing, duplicates=rx.duplicates, bad=rx.bad, reordered=rx.reordered,
                measured_s=duration, offered_mbps=sender.sent * SIZE * 8 / duration / 1e6, received_mbps=mbps,
                max_verification_gap_ms=gap * 1000,
                max_send_gap_ms=max((b - a for a, b in zip(chain((start,), sender.began), sender.began)), default=0) * 1000,
                first_in_group_p99_ms=delays[math.ceil(0.99 * len(delays)) - 1] if delays else None,
                windows=windows, peak_cpu_pct=peak,
                mean_cpu_pct=sum(w["cpu_pct"] * w["seconds"] for w in windows) / (rows[-1]["seconds"] - rows[0]["seconds"]),
                peak_worker_rss_bytes=max(sum(r["processes"][name]["rss_bytes"] for name in roles) for r in rows),
                checks=checks)


def measure(report, endpoint, workers, sample, *, core=None):
    ipv6 = ":" in endpoint.target
    source = smoke.tunnel_ipv6_address() if ipv6 else "10.0.85.2"
    nonce = os.urandom(16)
    limited = report["transport"].endswith("-limited")
    trace = core is not None
    sender = Sender(limited=limited, trace=trace, phase_arm=report.get("phase_arm"))
    isolated = spawn.requested(report.get("udp_duration"))
    if (isolated != ("sender_process" in report)
            or isolated and (report["sender_process"] != "spawn" or not trace or limited
                             or sender.phase_arm != phase.MODES[report["udp_duration"]]
                             or report["transport"] != "udp-ipv6")):
        raise ValueError("Invalid isolated Wintun sender")
    timer = witness.observe() if sender.direct else nullcontext()
    family = socket.AF_INET6 if ipv6 else socket.AF_INET
    with timer as finish, socket.socket(family, socket.SOCK_DGRAM) as client, ExitStack() as session:
        # Only the test sink receives extra headroom. Do not tune the workers.
        import runtime_udp_reader_probe as reader
        probe = reader.configure(report)
        capacity = probe["capacity_mib"] if probe else report.get("queue_sink_mib", 2)
        client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, capacity * 1024 * 1024)
        report["client_receive_capacity"] = client.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        if "queue_sink_mib" in report and not reader.valid_queue_sink(report):
            raise ValueError("Unexpected queue sink capacity or profile")
        if probe:
            pending = reader.pending_reader(client)
            pending()
        peer = qualify(client, endpoint, source, nonce)
        if "origin_socket" in report:
            import runtime_udp_origin as origin_ab
            origin_ab.witness(report, endpoint, peer, workers["xray"], "before")
        if trace:
            counter = OriginCounter(workers["xray"], core)
            report["origin_setup"] = counter.data
            counter.calibrate(client, endpoint, peer, nonce)
        endpoint.relay.settimeout(0 if sender.direct else SEND_TIMEOUT)
        client.settimeout(0.05)
        live = (session.enter_context(spawn.session(endpoint, peer, nonce, sender.phase_arm))
                if isolated else sender)
        rows = report["samples"]["udp"] = []
        epoch = time.monotonic()
        start = time.perf_counter()
        rx = Receiver(start, trace=trace)
        rows.append(dict(sample(workers, epoch, 0), sent=0))
        if isolated:
            live.start(start)
        else:
            thread = threading.Thread(target=sender.run, args=(start, endpoint, peer, nonce), daemon=True)
            thread.start()
        try:
            while True:
                now = time.perf_counter()
                if len(rows) <= SECONDS // 5 and now >= start + len(rows) * 5:
                    rows.append(dict(sample(workers, epoch, rx.received * SIZE), sent=live.sent))
                if now >= start + SECONDS + DRAIN + 1:
                    raise TimeoutError("UDP sender or receiver exceeded the fixture deadline")
                if live.end is not None and now >= live.end + DRAIN:
                    if len(rows) == 1:
                        rows.append(dict(sample(workers, epoch, rx.received * SIZE), sent=live.sent))
                    break
                if probe:
                    reader.check_pulse(probe, pending, start, now, rx, live)
                try:
                    packet = client.recv(65535)
                except socket.timeout:
                    if isolated:
                        live.check_running()
                    continue
                rx.accept(packet, nonce, time.perf_counter(), live.began)
        finally:
            if isolated:
                live.finish(sender)
            else:
                sender.cancel.set()
                thread.join(2)
                if thread.is_alive():
                    raise TimeoutError("UDP origin did not stop")
        report["payload_bytes"] = rx.received * SIZE
        result = report["udp"] = summarize(start, sender, rx, rows)
        if sender.direct:
            timing = finish(start, sender.end)
            result["sender_probe"] = dict(mode="send-first", timeout_ms=SEND_TIMEOUT * 1000,
                                          readiness_waits=sender.waits, independent_timer=timing)
            result["checks"]["timer_coverage"] = timing["covered"]
            if isolated:
                result["sender_probe"]["spawn"] = live.receipt
                endpoint.control.validate(endpoint.relay, peer)
        if sender.phase_arm:
            result["phase"] = phase.summarize(start, sender.completed, sender.phase_arm)
            result["checks"]["phase_observed"] = result["phase"]["observed"]
        if trace:
            result.update(limited=limited, clock_groups=sender.groups, max_recovery_rate=sender.multiplier,
                          origin=report.pop("origin_setup"), timeline=timeline(start, sender, rx))
            result["checks"]["origin_counter"] = counter.finish(len(endpoint.header()), sender.sent, rx.received)
            result["checks"]["id_balance"] = result["timeline"]["missing_ids"] == result["missing"]
        if isolated:
            # Phase and loss reports have consumed the read-only prefixes.
            # Unmap before checking the final handle/association state.
            session.close()
        if "origin_socket" in report:
            origin_ab.witness(report, endpoint, peer, workers["xray"], "after")
        endpoint.verify_peer(peer)
