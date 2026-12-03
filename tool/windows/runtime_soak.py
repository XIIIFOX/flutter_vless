"""Measure protected Wintun forwarding on a disposable GitHub Windows runner."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import statistics
import subprocess
import threading
import time

import runtime_smoke as smoke


HOST = "steady-load.invalid"
CHUNK = bytes(range(256)) * 256
CHUNKS_PER_TRANSFER = 16
TRANSFERS_PER_SECOND = 4
PAYLOAD_SIZE = len(CHUNK) * CHUNKS_PER_TRANSFER
SAMPLE_SECONDS = 5


class PayloadOrigin(BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self):
        if self.path != "/payload" or self.headers.get("Host") != HOST:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(PAYLOAD_SIZE))
        self.send_header("X-Fixture-Token", self.server.token)
        self.end_headers()
        try:
            for _ in range(CHUNKS_PER_TRANSFER):
                self.wfile.write(CHUNK)
        except (BrokenPipeError, ConnectionResetError):
            # The client independently checks the exact body and length.
            return

    def log_message(self, *_):
        pass


def fetch_payload(target, source, token):
    with socket.create_connection(target, timeout=5) as connection:
        assert connection.getsockname()[0] == source, "Payload connection bypassed Wintun"
        connection.sendall(f"GET /payload HTTP/1.1\r\nHost: {HOST}\r\nConnection: close\r\n\r\n".encode("ascii"))
        with http.client.HTTPResponse(connection) as response:
            response.begin()
            assert response.status == 200 and response.length == PAYLOAD_SIZE, "Unexpected fixture payload"
            assert response.getheader("X-Fixture-Token") == token, "Response came from an unexpected origin"
            for _ in range(CHUNKS_PER_TRANSFER):
                assert response.read(len(CHUNK)) == CHUNK, "Fixture payload was truncated or corrupt"
    return PAYLOAD_SIZE


def load_profile(address, origin_port, dns_port):
    return {
        "dns": {"servers": [f"tcp://{address}:{dns_port}"]},
        "outbounds": [
            {"protocol": "freedom", "tag": "runner-direct"},
            {"protocol": "freedom", "tag": "payload", "settings": {"redirect": f"{address}:{origin_port}"}},
        ],
        "routing": {"domainStrategy": "AsIs", "rules": [
            {"type": "field", "domain": [f"full:{HOST}"], "outboundTag": "payload"},
        ]},
    }


def workers_for(psutil, pid):
    probe = psutil.Process(pid)
    workers = {"runtime_probe": probe}
    for child in probe.children():
        try:
            name = child.name().lower()
            if name == "tun2socks.exe":
                workers["tun2socks"] = child
            if name == "xray.exe" and child.cmdline()[1:2] == ["run"]:
                workers["xray"] = child
        except psutil.NoSuchProcess:
            # A transient statsquery can exit during the process snapshot.
            continue
    assert set(workers) == {"runtime_probe", "tun2socks", "xray"}, "Owned VPN workers were not found"
    return workers


def sample(workers, start, payload_bytes):
    row = {"seconds": time.monotonic() - start, "payload_bytes": payload_bytes, "processes": {}}
    for name, process in workers.items():
        assert process.is_running(), f"{name} exited or restarted during measurement"
        with process.oneshot():
            times = process.cpu_times()
            memory = process.memory_info()
            row["processes"][name] = dict(pid=process.pid, cpu_seconds=times.user + times.system,
                rss_bytes=memory.rss, private_bytes=memory.private,
                handles=process.num_handles(), threads=process.num_threads())
    return row


def summarize(samples):
    first, last = samples[0], samples[-1]
    elapsed = last["seconds"] - first["seconds"]
    payload_bytes = last["payload_bytes"] - first["payload_bytes"]
    processes = {}
    for name, initial in first["processes"].items():
        rows = [row["processes"][name] for row in samples]
        final = rows[-1]
        metrics = {"one_core_cpu_percent": round(100 * (final["cpu_seconds"] - initial["cpu_seconds"]) / elapsed, 2)}
        for field in ("rss_bytes", "private_bytes", "handles", "threads"):
            values = [row[field] for row in rows]
            metrics[field] = dict(first=initial[field], last=final[field],
                                  median=statistics.median(values), peak=max(values))
        processes[name] = metrics
    return dict(seconds=round(elapsed, 2), payload_bytes=payload_bytes,
                payload_mbps=round(8 * payload_bytes / elapsed / 1_000_000, 2), processes=processes)


def run_phase(report, label, duration, workers, start, transfer=None):
    baseline = report["payload_bytes"]
    samples = report["samples"][label] = [sample(workers, start, baseline)]
    phase_start = time.monotonic()
    if transfer is None:
        for offset in range(SAMPLE_SECONDS, duration + 1, SAMPLE_SECONDS):
            time.sleep(max(0, phase_start + offset - time.monotonic()))
            samples.append(sample(workers, start, report["payload_bytes"]))
    else:
        with ThreadPoolExecutor(max_workers=TRANSFERS_PER_SECOND) as pool:
            for offset in range(duration):
                time.sleep(max(0, phase_start + offset - time.monotonic()))
                assert time.monotonic() < phase_start + duration, "Payload phase missed its deadline"
                report["payload_bytes"] += sum(pool.map(transfer, range(TRANSFERS_PER_SECOND)))
                if (offset + 1) % SAMPLE_SECONDS == 0:
                    time.sleep(max(0, phase_start + offset + 1 - time.monotonic()))
                    samples.append(sample(workers, start, report["payload_bytes"]))
        assert report["payload_bytes"] - baseline == duration * TRANSFERS_PER_SECOND * PAYLOAD_SIZE
    report["phases"][label] = summarize(samples)
    print(label + " " + json.dumps(report["phases"][label]), flush=True)


def stop_owned(child, stop_path, timeout):
    stop_path.touch()
    if child.poll() is None:
        try:
            child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


def run(probe, directory, report, psutil):
    # Select the same underlay as the native fixture without sending a packet.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect(("192.0.2.1", 9))
        address = route.getsockname()[0]
    assert smoke.native(probe, "policy-count") == "0", "Unexpected pre-existing protection policy"
    profile, stop, state, guard_stop = [directory / ("soak" + suffix) for suffix in
                                       (".json", ".stop", ".state.json", ".guard-stop")]
    assert not any(path.exists() for path in (profile, stop, state, guard_stop)), "Soak requires fresh outputs"
    # Preserve the disposable runner's ordinary DNS through the existing relay.
    smoke.REAL_DNS = True
    with ExitStack() as servers:
        origin = smoke.start_profile_server(servers, ThreadingHTTPServer((address, 0), PayloadOrigin))
        origin.token = os.urandom(16).hex()
        dns = smoke.Server((address, 0), smoke.DirectDns)
        dns.questions, dns.questions_lock = [], threading.Lock()
        smoke.start_profile_server(servers, dns)
        origin_port, dns_port = origin.server_address[1], dns.server_address[1]
        profile.write_text(json.dumps(load_profile(address, origin_port, dns_port)), encoding="utf-8")
        with (directory / "soak-service.log").open("w") as log:
            process = subprocess.Popen([str(probe), "run-vpn", str(profile), "300", str(stop), str(state)],
                                       cwd=directory, stdout=log, stderr=log)
            guard = None
            try:
                guard = subprocess.Popen([str(probe), "guard", str(process.pid), "290", str(guard_stop)],
                                         cwd=directory, stdout=log, stderr=log)
                smoke.await_state(state, True, timeout=50)
                workers = workers_for(psutil, process.pid)
                target = (smoke.PROFILE_TUN_TARGET, origin_port)

                def transfer(_):
                    return fetch_payload(target, "10.0.85.2", origin.token)

                # Qualify the exact path and counters before starting the timed workload.
                transfer(0)
                smoke.await_traffic_baseline(state, True)
                start = time.monotonic()
                run_phase(report, "idle", 10, workers, start)
                before = smoke.await_traffic_baseline(state, True)
                for label in ("early_load", "middle_load", "late_load"):
                    run_phase(report, label, 60, workers, start, transfer)
                run_phase(report, "post_load_idle", 15, workers, start)
                after = smoke.await_traffic_counters(state, before, True, True)
                report["tunnel_downlink_bytes"] = after["download"] - before["download"]
                assert report["tunnel_downlink_bytes"] >= report["payload_bytes"], "Owned counters missed the payload"
                stop.touch()
                assert process.wait(timeout=18) == 0, "VPN Stop failed"
                report["cleanup"] = dict(policy_filters=int(smoke.native(probe, "policy-count")),
                    workers_remaining=[name for name, worker in workers.items() if worker.is_running()])
                assert report["cleanup"] == dict(policy_filters=0, workers_remaining=[]), "VPN cleanup incomplete"
            finally:
                try:
                    stop_owned(process, stop, 18)
                    smoke.native(probe, "release-protection")
                finally:
                    if guard is not None:
                        stop_owned(guard, guard_stop, 10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    args = parser.parse_args()
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("The sustained VPN test requires a disposable GitHub Windows runner")

    import psutil

    directory = args.directory.resolve()
    report = dict(head=os.environ.get("GITHUB_SHA"), payload_bytes=0, samples={}, phases={}, passed=False)
    try:
        run(directory / "runtime_probe.exe", directory, report, psutil)
        report["passed"] = True
    finally:
        (directory / "soak-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("WINDOWS_WINTUN_SOAK_PASS=1", flush=True)


if __name__ == "__main__":
    main()
