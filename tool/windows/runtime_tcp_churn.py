"""Small bidirectional connections through the owned Wintun/VLESS fixture."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from collections import Counter
import hashlib
import http.client
import json
import socket
import statistics
import subprocess
import time

from runtime_soak import HOST, PayloadOrigin, TlsPayloadServer, sample
from runtime_transport_fixture import SERVER_NAME
from xray_churn_stats import go_stats

SERIES = 3
RATE = 10
SECONDS = 20
REQUEST_BYTES = 5120
RESPONSE_BYTES = 8192
SOCKET_TIMEOUT_S = 6
ORIGIN_HOLD_MS = 320
CONTROL_CLIENTS = 40


def payload(key, size):
    block = hashlib.sha256(key.encode("ascii")).digest()
    return (block * ((size + len(block) - 1) // len(block)))[:size]


class Origin(PayloadOrigin):
    def do_POST(self):
        key = self.headers.get("X-Fixture-Request", "")
        if (self.path != "/short" or self.headers.get("Host") != HOST or
                self.headers.get("Content-Length") != str(REQUEST_BYTES) or
                self.headers.get("X-Fixture-Token") != self.server.token or len(key) > 40):
            self.send_error(400)
            return
        if self.rfile.read(REQUEST_BYTES) != payload(key, REQUEST_BYTES):
            self.send_error(422)
            return
        read_at = time.perf_counter_ns() if self.server.trace_phases else None
        # The real incident had a median completed socket lifetime of 321 ms.
        time.sleep(ORIGIN_HOLD_MS / 1000)
        body = payload("reply-" + key, RESPONSE_BYTES)
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.send_header("X-Fixture-Token", self.server.token)
        self.end_headers()
        self.wfile.write(body)
        with self.server.receipts_lock:
            self.server.completed[key] += 1
            if read_at is not None:
                self.server.timings[key] = (read_at, time.perf_counter_ns())


class ChurnOrigin(TlsPayloadServer):
    def __init__(self, address, tls):
        super().__init__(address, tls)
        self.RequestHandlerClass = Origin
        self.completed = Counter()
        self.trace_phases = False
        self.port_index, self.timings = {}, {}


def exchange(target, source, tls, token, key, scheduled, trace=None):
    started = time.monotonic()
    with ExitStack() as stack:
        raw = stack.enter_context(socket.create_connection(target, timeout=SOCKET_TIMEOUT_S))
        local = raw.getsockname()
        assert local[0] == source, "TCP connection bypassed the owned Wintun adapter"
        if trace:
            trace.port = local[1]
            trace.advance("handshake")
        conn = stack.enter_context(tls.wrap_socket(raw, server_hostname=SERVER_NAME))
        if trace:
            trace.advance("write")
        body = payload(key, REQUEST_BYTES)
        head = (f"POST /short HTTP/1.1\r\nHost: {HOST}\r\nContent-Length: {len(body)}\r\n"
                f"X-Fixture-Token: {token}\r\nX-Fixture-Request: {key}\r\nConnection: close\r\n\r\n")
        conn.sendall(head.encode("ascii") + body)
        if trace:
            trace.advance("headers")
        with http.client.HTTPResponse(conn) as response:
            response.begin()
            assert response.status == 200 and response.length == RESPONSE_BYTES
            assert response.getheader("X-Fixture-Token") == token
            if trace:
                trace.advance("body")
            assert response.read() == payload("reply-" + key, RESPONSE_BYTES), "Truncated/corrupt reply"
        if trace:
            trace.advance("eof")
        assert conn.recv(1) == b"", "Origin did not close the application stream"
        if trace:
            trace.advance("close")
    return dict(id=key, start_lag_ms=1000*(started-scheduled), duration_ms=1000*(time.monotonic()-started))


def sleep_until(deadline):
    time.sleep(max(0, deadline - time.monotonic()))


class PhaseTrace:
    """One local TCP attempt. Keep timings and numeric reuse, never tokens or addresses."""
    def __init__(self):
        self.began = self.last = time.perf_counter_ns()
        self.pending = "connect"
        self.steps = {}
        self.port = None

    def advance(self, following):
        end = time.perf_counter_ns()
        self.steps[self.pending] = (end - self.last) / 1e6
        self.last = end
        self.pending = following


def observed_exchange(target, source, tls, token, key, scheduled):
    trace = PhaseTrace()
    started = time.monotonic()
    try:
        row = exchange(target, source, tls, token, key, scheduled, trace)
    except Exception as error:
        # Keep the other 199 attempts. This error is a hard failure, even
        # if the origin received and wrote the entire payload before a timeout.
        row = dict(id=key, start_lag_ms=1000*(started-scheduled),
                   duration_ms=1000*(time.monotonic()-started),
                   error=type(error).__name__, failed_step=trace.pending)
        if isinstance(error, OSError):
            for name in ("errno", "winerror"):
                code = getattr(error, name, None)
                if type(code) is int:
                    row[name] = code
    trace.advance(None)
    row["steps_ms"] = trace.steps
    row["elapsed_ms"] = (trace.last-trace.began) / 1e6
    return row, trace


PHASES = ("connect", "handshake", "write", "headers", "body", "eof", "close")


def phase_result(results, origin):
    rows = []
    with origin.receipts_lock:
        for row, trace in results:
            if trace.port is not None:
                # The destination stays fixed throughout the three waves.
                row["tuple_index"] = origin.port_index.setdefault(trace.port, len(origin.port_index)+1)
            key = row["id"]
            row["origin_receipts"] = origin.completed[key]
            if key in origin.timings:
                a,b = origin.timings[key]
                row["origin_read_ms"] = (a-trace.began)/1e6
                row["origin_write_ms"] = (b-trace.began)/1e6
            rows.append(row)
    ok = [r for r in rows if "error" not in r and r["origin_receipts"]==1 and "origin_write_ms" in r]
    lags = sorted(r["start_lag_ms"] for r in rows)
    result = dict(connections=len(ok), upload_bytes=len(ok)*REQUEST_BYTES,
                  download_bytes=len(ok)*RESPONSE_BYTES, start_lag_max_ms=max(lags), flows=rows,
                  median_lifetime_ms=statistics.median(r["duration_ms"] for r in ok) if ok else None)
    if len(ok) != RATE * SECONDS:
        result["error"] = next((r["error"] for r in rows if "error" in r), "ReceiptError")
    elif lags[int(.95*len(lags))-1] >= 250 or max(lags) >= 750:
        result["error"] = "CadenceError"
    return result


def check_peer(origin, seconds, phases):
    observed = getattr(origin, 'churn_peer_seconds', None)
    if seconds != observed or (seconds is not None and (
            not phases or type(seconds) is not int or seconds not in (1, 2))):
        raise ValueError("Unverified short TCP peer control")


def burst(number, start, target, tls, origin, *, phases=False, peer_seconds=None):
    check_peer(origin, peer_seconds, phases)
    origin.trace_phases = phases
    attempt = observed_exchange if phases else exchange
    identifiers = [f"series-{number}-{i}" for i in range(SECONDS*RATE)]
    # At 10 requests/s a 3.34 s lifetime needs at least 34 slots. Apply
    # the same headroom to BOTH controls. Legacy and UDP waves keep 24.
    with ThreadPoolExecutor(max_workers=CONTROL_CLIENTS if peer_seconds is not None else 24) as pool:
        futures = []
        for i, key in enumerate(identifiers):
            due = start + i/RATE
            sleep_until(due)
            futures.append(pool.submit(attempt, target, "10.0.85.2", tls, origin.token, key, due))
        rows = [future.result() for future in futures]
    if phases:
        return phase_result(rows, origin)
    with origin.receipts_lock:
        received = {key: origin.completed[key] for key in identifiers}
    assert all(v == 1 for v in received.values()), "Missing or duplicate origin receipt"
    lags = sorted(row["start_lag_ms"] for row in rows)
    assert lags[int(0.95 * len(lags))-1] < 250 and max(lags) < 750, "Offered cadence missed"
    return dict(connections=len(rows), upload_bytes=len(rows)*REQUEST_BYTES,
                download_bytes=len(rows)*RESPONSE_BYTES, median_lifetime_ms=statistics.median(r["duration_ms"] for r in rows),
                start_lag_max_ms=max(lags), flows=rows)


def owned_stats_port(worker, core):
    # A caller-supplied StatsService deliberately disables native ownership of
    # VPN traffic counters. Observe the already-created API on this worker.
    ports = {c.laddr.port for c in worker.net_connections(kind="tcp")
             if c.status == "LISTEN" and c.laddr.ip == "127.0.0.1"}
    for port in sorted(ports, key=lambda value: (value != 10086, value)):
        try:
            go_stats(core, port)
        except (OSError, ValueError, AssertionError, subprocess.SubprocessError):
            continue
        return port
    raise AssertionError("The serving Xray worker has no responsive loopback StatsService")


def capture_xray_heap(directory, worker, port, stage):
    listeners = {(c.laddr.ip, c.laddr.port) for c in worker.net_connections(kind="tcp")
                 if c.status == "LISTEN"}
    if ("127.0.0.1", port) not in listeners:
        raise AssertionError("Heap endpoint is outside the serving Xray worker")

    def get(path):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Heap endpoint returned HTTP {response.status}")
            return response.read()
        finally:
            connection.close()

    profile = directory / f"xray-{stage}.pprof"
    collecting = stage.startswith("after_gc_")
    raw = get("/debug/pprof/heap?gc=1" if collecting else "/debug/pprof/heap")
    if not raw.startswith(b"\x1f\x8b"):
        raise ValueError("Missing gzip-compressed Go heap profile")
    profile.write_bytes(raw)
    mem = json.loads(get("/debug/vars"))["memstats"]
    fields = ("HeapAlloc", "HeapInuse", "HeapIdle", "HeapReleased", "HeapObjects", "StackInuse", "NumGC")
    observation = {field: int(mem[field]) for field in fields}
    if stage != "baseline":
        with (directory / f"xray-{stage}-inuse.log").open("w") as out:
            subprocess.run(["go", "tool", "pprof", "-top", "-nodecount=40", "-sample_index=inuse_space",
                            "-unit=bytes", "-base", str(directory / "xray-baseline.pprof"), str(profile)],
                           stdout=out, check=True, timeout=30)
    return observation


def measure(report, workers, core, port, target, tls, origin, heap_port=None, *, peer_seconds=None):
    check_peer(origin, peer_seconds, True)
    if peer_seconds is not None:
        report.update(peer_uplink_only_s=peer_seconds, tcp_peer_control=dict(
            freedom_user_level=1, clients=CONTROL_CLIENTS, socket_timeout_s=SOCKET_TIMEOUT_S,
            series=SERIES, rate=RATE, seconds=SECONDS, origin_hold_ms=ORIGIN_HOLD_MS,
            request_bytes=REQUEST_BYTES, response_bytes=RESPONSE_BYTES))
    started=time.monotonic()
    def snapshot(phase):
        row=sample(workers,started,report["payload_bytes"])
        row.update(phase=phase, xray_go=go_stats(core,port))
        report["churn_samples"].append(row)
    report.update(churn_samples=[],churn_series=[],tcp_phases=True,heap_scope="Xray ReadMemStats via its loopback StatsService; tun2socks is a distinct Go process measured by OS counters. No HEV in Windows.")
    if heap_port:
        report["xray_heap_profiles"] = {
            "baseline": capture_xray_heap(core.parent, workers["xray"], heap_port, "baseline")}
    snapshot("baseline")
    with ThreadPoolExecutor(max_workers=1) as scheduler:
        for i in range(1,SERIES+1):
            start=time.monotonic()
            future=scheduler.submit(burst,i,start,target,tls,origin,phases=True,peer_seconds=peer_seconds)
            for offset in (5,10,15,20):
                sleep_until(start+offset)
                snapshot(f"series-{i}-load-{offset}")
            result=future.result()
            report["churn_series"].append(result)
            if "error" in result or result["connections"] != SECONDS * RATE:
                raise AssertionError(f"TCP wave {i} failed: {result.get('error', 'missing receipt')}")
            report["payload_bytes"]+=result["download_bytes"]
            drained=time.monotonic()
            for offset in (5,30,60):
                sleep_until(drained+offset)
                snapshot(f"series-{i}-idle-{offset}")
    counters=[r["xray_go"] for r in report["churn_samples"]]
    for before,after in zip(counters,counters[1:]):
        assert after["numgc"]>=before["numgc"] and after["totalalloc"]>=before["totalalloc"]
    assert counters[-1]["totalalloc"]>counters[0]["totalalloc"]
    if heap_port:
        observations = report["xray_heap_profiles"]
        for stage in ("natural_end", "after_gc_1", "after_gc_2"):
            observations[stage] = capture_xray_heap(core.parent, workers["xray"], heap_port, stage)
        assert observations["after_gc_2"]["NumGC"] >= observations["natural_end"]["NumGC"] + 2
