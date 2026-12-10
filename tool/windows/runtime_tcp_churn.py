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
        # The real incident had a median completed socket lifetime of 321 ms.
        time.sleep(0.32)
        body = payload("reply-" + key, RESPONSE_BYTES)
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.send_header("X-Fixture-Token", self.server.token)
        self.end_headers()
        self.wfile.write(body)
        with self.server.receipts_lock:
            self.server.completed[key] += 1


class ChurnOrigin(TlsPayloadServer):
    def __init__(self, address, tls):
        super().__init__(address, tls)
        self.RequestHandlerClass = Origin
        self.completed = Counter()


def exchange(target, source, tls, token, key, scheduled):
    started = time.monotonic()
    with ExitStack() as stack:
        raw = stack.enter_context(socket.create_connection(target, timeout=6))
        assert raw.getsockname()[0] == source, "TCP connection bypassed the owned Wintun adapter"
        conn = stack.enter_context(tls.wrap_socket(raw, server_hostname=SERVER_NAME))
        body = payload(key, REQUEST_BYTES)
        head = (f"POST /short HTTP/1.1\r\nHost: {HOST}\r\nContent-Length: {len(body)}\r\n"
                f"X-Fixture-Token: {token}\r\nX-Fixture-Request: {key}\r\nConnection: close\r\n\r\n")
        conn.sendall(head.encode("ascii") + body)
        with http.client.HTTPResponse(conn) as response:
            response.begin()
            assert response.status == 200 and response.length == RESPONSE_BYTES
            assert response.getheader("X-Fixture-Token") == token
            assert response.read() == payload("reply-" + key, RESPONSE_BYTES), "Truncated/corrupt reply"
        assert conn.recv(1) == b"", "Origin did not close the application stream"
    return dict(id=key, start_lag_ms=1000*(started-scheduled), duration_ms=1000*(time.monotonic()-started))


def sleep_until(deadline):
    time.sleep(max(0, deadline - time.monotonic()))


def burst(number, start, target, tls, origin):
    identifiers = [f"series-{number}-{i}" for i in range(SECONDS*RATE)]
    with ThreadPoolExecutor(max_workers=24) as pool:
        futures = []
        for i, key in enumerate(identifiers):
            due = start + i/RATE
            sleep_until(due)
            futures.append(pool.submit(exchange, target, "10.0.85.2", tls, origin.token, key, due))
        rows = [future.result() for future in futures]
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


def measure(report, workers, core, port, target, tls, origin, heap_port=None):
    started=time.monotonic()
    def snapshot(phase):
        row=sample(workers,started,report["payload_bytes"])
        row.update(phase=phase, xray_go=go_stats(core,port))
        report["churn_samples"].append(row)
    report.update(churn_samples=[],churn_series=[],heap_scope="Xray ReadMemStats via its loopback StatsService; tun2socks is a distinct Go process measured by OS counters. No HEV in Windows.")
    if heap_port:
        report["xray_heap_profiles"] = {
            "baseline": capture_xray_heap(core.parent, workers["xray"], heap_port, "baseline")}
    snapshot("baseline")
    with ThreadPoolExecutor(max_workers=1) as scheduler:
        for i in range(1,SERIES+1):
            start=time.monotonic()
            future=scheduler.submit(burst,i,start,target,tls,origin)
            for offset in (5,10,15,20):
                sleep_until(start+offset)
                snapshot(f"series-{i}-load-{offset}")
            result=future.result()
            report["churn_series"].append(result)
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
