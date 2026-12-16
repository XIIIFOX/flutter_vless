"""Measure protected Wintun forwarding on a disposable GitHub Windows runner."""

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
import json
import os
from pathlib import Path
import re
import socket
import statistics
import subprocess
import threading
import time

import runtime_smoke as smoke
import runtime_transport_fixture as protocols


HOST = "steady-load.invalid"
CHUNK = bytes(range(256)) * 256
CHUNKS_PER_TRANSFER = 16
TRANSFERS_PER_SECOND = 4
PAYLOAD_SIZE = len(CHUNK) * CHUNKS_PER_TRANSFER
SAMPLE_SECONDS = 5
RECOVERY_SECONDS = 50


class PayloadServer(ThreadingHTTPServer):
    def __init__(self, address):
        self.token = os.urandom(16).hex()
        self.receipts = deque(maxlen=128)
        self.receipts_lock = threading.Lock()
        super().__init__(address, PayloadOrigin)

    def transfer_observations(self, request_ids):
        with self.receipts_lock:
            return [dict(row) for row in self.receipts if row["request_id"] in request_ids]


class TlsPayloadServer(PayloadServer):
    def __init__(self, address, tls):
        self.tls = tls
        super().__init__(address)

    def finish_request(self, request, client_address):
        request.settimeout(5)
        try:
            with self.tls.wrap_socket(request, server_side=True) as secured:
                super().finish_request(secured, client_address)
        except OSError:
            # This was an incomplete TLS exchange; it cannot produce a receipt.
            pass


class PayloadOrigin(BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self):
        request_id = self.headers.get("X-Fixture-Request", "")
        if self.path != "/payload" or self.headers.get("Host") != HOST or not re.fullmatch(r"[a-z0-9-]{1,60}", request_id):
            self.send_error(404)
            return
        receipt = dict(request_id=request_id, accepted_at=time.monotonic(), written_bytes=0)
        with self.server.receipts_lock:
            self.server.receipts.append(receipt)
        written = 0
        try:
            self.send_response(200)
            self.send_header("Content-Length", str(PAYLOAD_SIZE))
            self.send_header("X-Fixture-Token", self.server.token)
            self.end_headers()
            for chunk in range(CHUNKS_PER_TRANSFER):
                written += self.wfile.write(CHUNK)
                with self.server.receipts_lock:
                    if chunk == 0:
                        receipt["started_body_at"] = time.monotonic()
                    receipt.update(written_bytes=written, last_write_at=time.monotonic())
        except (BrokenPipeError, ConnectionResetError, TimeoutError) as error:
            with self.server.receipts_lock:
                receipt["error"] = type(error).__name__
        finally:
            with self.server.receipts_lock:
                receipt.update(written_bytes=written, completed_at=time.monotonic())

    def log_message(self, *_):
        pass


def fetch_payload(target, source, token, request_id, receipt, *, timeout=5, origin_tls=None):
    with ExitStack() as owned:
        connection = owned.enter_context(socket.create_connection(target, timeout=timeout))
        assert connection.getsockname()[0] == source, "Payload connection bypassed Wintun"
        receipt["connected_at"] = time.monotonic()
        if origin_tls is not None:
            connection = owned.enter_context(origin_tls.wrap_socket(connection, server_hostname=protocols.SERVER_NAME))
            receipt["tls_validated_at"] = time.monotonic()
        connection.sendall(f"GET /payload HTTP/1.1\r\nHost: {HOST}\r\nX-Fixture-Request: {request_id}\r\n"
                           "Connection: close\r\n\r\n".encode("ascii"))
        with http.client.HTTPResponse(connection) as response:
            response.begin()
            assert response.status == 200 and response.length == PAYLOAD_SIZE, "Unexpected fixture payload"
            assert response.getheader("X-Fixture-Token") == token, "Response came from an unexpected origin"
            receipt["validated_headers_at"] = time.monotonic()
            for _ in range(CHUNKS_PER_TRANSFER):
                chunk = response.read(len(CHUNK))
                receipt["received_bytes"] += len(chunk)
                receipt["last_read_at"] = time.monotonic()
                assert chunk == CHUNK, "Fixture payload was truncated or corrupt"
    return PAYLOAD_SIZE


def measure_transfer(transfer, request_id):
    receipt = dict(request_id=request_id, started_at=time.monotonic(), received_bytes=0, verified_bytes=0)
    try:
        receipt["verified_bytes"] = transfer(request_id, receipt=receipt)
    except (OSError, http.client.HTTPException, AssertionError) as error:
        receipt["error"] = type(error).__name__
    finally:
        receipt["finished_at"] = time.monotonic()
    return receipt


def load_profile(address, origin_port, dns_port, transport_outbound=None):
    payload = (transport_outbound if transport_outbound is not None else
               {"protocol": "freedom", "tag": "payload", "settings": {"redirect": f"{address}:{origin_port}"}})
    destination = {"domain": [f"full:{HOST}"]} if transport_outbound is None else {
        "domain": [f"full:{protocols.SERVER_NAME}"]}
    return {
        "dns": {"servers": [f"tcp://{address}:{dns_port}"]},
        "outbounds": [
            {"protocol": "freedom", "tag": "runner-direct"},
            payload,
        ],
        "routing": {"domainStrategy": "AsIs", "rules": [
            {"type": "field", **destination, "outboundTag": "payload"},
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


def sample(workers, start, payload_bytes, *, cpu_split=False):
    row = {"seconds": time.monotonic() - start, "payload_bytes": payload_bytes, "processes": {}}
    for name, process in workers.items():
        assert process.is_running(), f"{name} exited or restarted during measurement"
        with process.oneshot():
            times = process.cpu_times()
            memory = process.memory_info()
            row["processes"][name] = dict(pid=process.pid, cpu_seconds=times.user + times.system,
                rss_bytes=memory.rss, private_bytes=memory.private,
                handles=process.num_handles(), threads=process.num_threads())
            if cpu_split and name in ("xray", "tun2socks"):
                row["processes"][name].update(user_seconds=times.user, kernel_seconds=times.system)
    return row


def summarize(samples):
    first, last = samples[0], samples[-1]
    elapsed = last["seconds"] - first["seconds"]
    payload_bytes = last["payload_bytes"] - first["payload_bytes"]
    processes = {}
    for name, initial in first["processes"].items():
        rows = [row["processes"][name] for row in samples]
        final = rows[-1]
        window_cpu = [
            100 * (after["processes"][name]["cpu_seconds"] - before["processes"][name]["cpu_seconds"])
            / (after["seconds"] - before["seconds"])
            for before, after in zip(samples, samples[1:])
        ]
        metrics = {
            "one_core_cpu_percent": round(100 * (final["cpu_seconds"] - initial["cpu_seconds"]) / elapsed, 2),
            "peak_window_one_core_cpu_percent": round(max(window_cpu), 2),
        }
        for field in ("rss_bytes", "private_bytes", "handles", "threads"):
            values = [row[field] for row in rows]
            metrics[field] = dict(first=initial[field], last=final[field],
                                  median=statistics.median(values), peak=max(values))
        processes[name] = metrics
    return dict(seconds=round(elapsed, 2), payload_bytes=payload_bytes,
                payload_mbps=round(8 * payload_bytes / elapsed / 1_000_000, 2), processes=processes)


def run_phase(report, label, duration, workers, start, transfer=None, *, transfers_per_second=TRANSFERS_PER_SECOND,
              readiness=None, origins=None):
    baseline = report["payload_bytes"]
    samples = report["samples"][label] = [sample(workers, start, baseline)]
    phase_start = time.monotonic()
    if transfer is None:
        for offset in range(SAMPLE_SECONDS, duration + 1, SAMPLE_SECONDS):
            time.sleep(max(0, phase_start + offset - time.monotonic()))
            samples.append(sample(workers, start, report["payload_bytes"]))
    else:
        with ThreadPoolExecutor(max_workers=transfers_per_second) as pool:
            for offset in range(duration):
                time.sleep(max(0, phase_start + offset - time.monotonic()))
                assert time.monotonic() < phase_start + duration, "Payload phase missed its deadline"
                snapshot = readiness()
                started_at = time.monotonic()
                request_ids = [f"{label.replace('_', '-')}-{offset}-{lane}" for lane in range(transfers_per_second)]
                receipts = list(pool.map(lambda request_id: measure_transfer(transfer, request_id), request_ids))
                report["payload_bytes"] += sum(row["verified_bytes"] for row in receipts)
                if any("error" in row for row in receipts):
                    report["transfer_failure"] = dict(
                        phase=label, offered_second=offset,
                        before=dict(time=started_at, state=snapshot),
                        after=dict(time=time.monotonic(), state=readiness()),
                        client=receipts, origin=origins(set(request_ids)))
                    raise AssertionError("A scheduled Wintun payload failed; see transfer_failure in soak-results.json")
                if (offset + 1) % SAMPLE_SECONDS == 0:
                    time.sleep(max(0, phase_start + offset + 1 - time.monotonic()))
                    samples.append(sample(workers, start, report["payload_bytes"]))
        assert report["payload_bytes"] - baseline == duration * transfers_per_second * PAYLOAD_SIZE
        assert all(after["payload_bytes"] > before["payload_bytes"] for before, after in zip(samples, samples[1:]))
        actual_rate = 8 * (report["payload_bytes"] - baseline) / (samples[-1]["seconds"] - samples[0]["seconds"])
        target_rate = 8 * transfers_per_second * PAYLOAD_SIZE
        assert actual_rate >= 0.99 * target_rate, "Protected payload throughput missed its offered rate"
    report["phases"][label] = summarize(samples)
    print(label + " " + json.dumps(report["phases"][label]), flush=True)


def await_protected_recovery(state, process, after_tick, started, evidence, *, timeout=RECOVERY_SECONDS):
    deadline = started + timeout
    stopped = False
    while time.monotonic() < deadline:
        assert process.poll() is None, "Runtime probe exited during recovery"
        snapshot = smoke.read_traffic_state(state)
        if snapshot is not None and snapshot["tick"] > after_tick:
            after_tick = snapshot["tick"]
            elapsed_ms = round(1000 * (time.monotonic() - started))
            evidence.append(dict(at_ms=elapsed_ms, tick=after_tick,
                                 running=snapshot["running"], protecting=snapshot["protecting"]))
            assert snapshot["protecting"], "Windows released WFP while forwarding was unavailable"
            if not snapshot["running"]:
                stopped = True
            elif stopped:
                return elapsed_ms
        time.sleep(0.05)
    raise AssertionError("Windows did not report protected recovery after the worker stalled")


def require_owned_worker(probe, parent_pid, worker, name):
    assert worker.ppid() == parent_pid, "Worker does not belong to this probe"
    actual = Path(worker.exe())
    expected = probe.with_name(name + ".exe")
    if name == "tun2socks":
        assert expected.samefile(actual), "Unexpected tun2socks image"
        return
    assert name == "xray" and actual.name.lower() == expected.name
    # VpnService executes an administrator-owned copy in the Windows Temp
    # directory. Its inode is intentionally different from the bundled input.
    windows_temp = Path(os.environ["SystemRoot"]) / "Temp"
    assert re.fullmatch(r"flutter-vless-protected-[0-9a-f]{64}", actual.parent.name)
    assert windows_temp.samefile(actual.parent.parent), "Xray is outside the private runtime directory"
    assert hashlib.sha256(actual.read_bytes()).digest() == hashlib.sha256(expected.read_bytes()).digest(), \
        "The private Xray image differs from this probe's bundled input"


def exercise_stall(probe, process, state, workers, report, name, transfer, psutil):
    stalled = workers[name]
    require_owned_worker(probe, process.pid, stalled, name)
    before = smoke.await_traffic_baseline(state, True)
    record = {
        "worker": name, "before_pids": {role: worker.pid for role, worker in workers.items()},
        "readiness": [], "verified_bytes_before_stall": transfer(timeout=5),
    }
    report["recovery"].append(record)
    started = time.monotonic()
    stalled.suspend()
    try:
        # The Windows process and the other worker are still alive. The failed
        # transfer uses only the owned Wintun profile and its local HTTP origin.
        assert all(worker.is_running() for worker in workers.values()), "Worker exited before the stall"
        record["workers_alive_at_stall"] = True
        try:
            transfer(timeout=0.5)
        except (OSError, http.client.HTTPException):
            record["stalled_transfer_ms"] = round(1000 * (time.monotonic() - started))
        else:
            raise AssertionError("Suspended worker unexpectedly delivered an exact payload")
        record["ready_ms"] = await_protected_recovery(state, process, before["tick"], started,
                                                       record["readiness"])
        replacements = workers_for(psutil, process.pid)
        record["after_pids"] = {role: worker.pid for role, worker in replacements.items()}
        for replaced in ("xray", "tun2socks"):
            assert replacements[replaced].pid != workers[replaced].pid and not workers[replaced].is_running(), \
                "Recovery did not replace both native workers"
        counter_baseline = smoke.await_traffic_baseline(state, True)
        record["verified_bytes_after_restart"] = transfer(timeout=5)
        record["first_verified_after_ms"] = round(1000 * (time.monotonic() - started))
        counters = smoke.await_traffic_counters(state, counter_baseline, True, True)
        assert counters["download"] - counter_baseline["download"] >= PAYLOAD_SIZE
        return replacements
    finally:
        if stalled.is_running():
            try:
                stalled.resume()
            except psutil.NoSuchProcess:
                pass


def stop_owned(child, stop_path, timeout):
    stop_path.touch()
    if child.poll() is None:
        try:
            child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


def admit_churn_peer(directory, transport, peer_seconds, tcp_churn, inject_stalls, load_minutes,
                     transfers_per_second, udp_downlink, udp_trial, sustained):
    required = dict(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="push",
                    GITHUB_REF="refs/heads/fr/macos-connected-progress-cpu",
                    RUNNER_ENVIRONMENT="github-hosted", RUNNER_ARCH="X64", RUNNER_OS="Windows",
                    VLESS_FIXTURE_RUNTIME_SOURCE="published", VLESS_FIXTURE_TRANSPORT=transport,
                    TCP_CHURN="true", TCP_PEER_EOF_AB="true", TCP_PEER_UPLINK_ONLY_S=str(peer_seconds))
    if (os.name != "nt" or not __debug__ or type(peer_seconds) is not int or peer_seconds not in (1, 2)
            or transport not in protocols.TRANSPORTS or not tcp_churn or inject_stalls
            or (load_minutes, transfers_per_second) != (3, 5) or udp_downlink or udp_trial or sustained
            or any(os.environ.get(key) != value for key, value in required.items())
            or os.environ.get("UDP_DOWNLINK") == "true" or not (directory / "fixture-admitted").is_file()):
        raise RuntimeError("Requires the dedicated published Wintun TCP peer comparison")


def run(probe, directory, report, psutil, load_minutes, transfers_per_second, inject_stalls, transport, tcp_churn=False,
        *, udp_downlink=None, udp_trial=None, sustained=False, churn_peer_seconds=None):
    if churn_peer_seconds is not None:
        admit_churn_peer(directory, transport, churn_peer_seconds, tcp_churn, inject_stalls, load_minutes,
                         transfers_per_second, udp_downlink, udp_trial, sustained)
    if udp_trial and udp_downlink not in ("udp-ipv4", "udp-ipv6"):
        raise ValueError("Worker A/B requires the original UDP sender")
    if udp_downlink:
        import runtime_udp_downlink as udp
        udp.admit(directory, transport, tcp_churn, inject_stalls)
    if sustained:
        if not (udp_downlink and udp_trial and udp_trial.origin_arm == "B" and udp_trial.setting == "1"
                and udp_trial.seconds == udp.SECONDS and os.getenv("UDP_SCHEDULE") == "true"
                and os.getenv("UDP_ORIGIN_AB") == "true" and os.getenv("UDP_ORIGIN_FACTOR") == "parallelism"):
            raise ValueError("Sustained UDP needs the dedicated scheduler trial")
        transport = udp_trial.tcp_transport
    if tcp_churn or sustained:
        import runtime_tcp_churn as churn
    # Select the same underlay as the native fixture without sending a packet.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect(("192.0.2.1", 9))
        address = route.getsockname()[0]
    assert smoke.native(probe, "policy-count") == "0", "Unexpected pre-existing protection policy"
    prefix = udp_trial.name if udp_trial else "soak"
    profile, stop, state, guard_stop = [directory / (prefix + suffix) for suffix in
                                       (".json", ".stop", ".state.json", ".guard-stop")]
    assert not any(path.exists() for path in (profile, stop, state, guard_stop)), "Soak requires fresh outputs"
    # Preserve the disposable runner's ordinary DNS through the existing relay.
    smoke.REAL_DNS = True
    with ExitStack() as servers:
        if transport is None:
            origin = smoke.start_profile_server(servers, PayloadServer((address, 0)))
            origin_tls, transport_outbound = None, None
        else:
            eof_control = sustained and report.get("udp_duration") == "portablepeer2-ipv6"
            origin, origin_tls, transport_outbound = servers.enter_context(
                protocols.start(probe.with_name("xray.exe"), address, transport,
                                churn.ChurnOrigin if tcp_churn or sustained else TlsPayloadServer,
                                tcp_eof_control=eof_control, churn_peer_seconds=churn_peer_seconds))
            if eof_control:
                report["peer_uplink_only_s"] = origin.eof_control
        dns = smoke.Server((address, 0), smoke.DirectDns)
        dns.questions, dns.questions_lock = [], threading.Lock()
        smoke.start_profile_server(servers, dns)
        origin_port, dns_port = origin.server_address[1], dns.server_address[1]
        config = load_profile(address, origin_port, dns_port, transport_outbound)
        if udp_downlink:
            endpoint = udp.prepare(servers, config, address, udp_downlink)
            if udp_trial and udp_trial.origin_arm:
                import runtime_udp_origin as origin_ab
                origin_ab.configure(config, endpoint, udp_trial.origin_arm, report)
        if sustained and report.get("udp_duration") in ("portableclient2-ipv6", "portableclient2abba-ipv6"):
            report["client_uplink_only_s"] = protocols.isolate_client_eof(config, transport)
        heap_port = None
        if tcp_churn and transport == "vless-xhttp-h2-tls":
            heap_port = protocols.port_on("127.0.0.1")
            config["metrics"] = {"tag": "churn-heap", "listen": f"127.0.0.1:{heap_port}"}
        profile.write_text(json.dumps(config), encoding="utf-8")
        load_seconds = udp.SECONDS if udp_downlink else 300 if tcp_churn else load_minutes * 60
        worker_deadline = str(load_seconds + 3 * RECOVERY_SECONDS + 45)
        guard_deadline = str(load_seconds + 3 * RECOVERY_SECONDS + 90)
        with (directory / (prefix + "-service.log")).open("w") as log:
            process = subprocess.Popen([str(probe), "run-vpn", str(profile), worker_deadline, str(stop), str(state)],
                                       cwd=directory, stdout=log, stderr=log,
                                       env=udp_trial.environment() if udp_trial else None)
            guard = None
            try:
                guard = subprocess.Popen([str(probe), "guard", str(process.pid), guard_deadline, str(guard_stop)],
                                         cwd=directory, stdout=log, stderr=log)
                smoke.await_state(state, True, timeout=50)
                workers = workers_for(psutil, process.pid)
                target = (smoke.PROFILE_TUN_TARGET, origin_port)

                probe_sequence = count()

                def transfer(request_id=None, *, timeout=5, receipt=None):
                    request_id = request_id if request_id is not None else f"check-{next(probe_sequence)}"
                    receipt = receipt if receipt is not None else {"received_bytes": 0}
                    return fetch_payload(target, "10.0.85.2", origin.token, request_id, receipt,
                                         timeout=timeout, origin_tls=origin_tls)

                traffic_options = dict(
                    transfers_per_second=transfers_per_second,
                    readiness=lambda: smoke.read_traffic_state(state), origins=origin.transfer_observations)

                # Qualify the exact path and counters before starting the timed workload.
                if udp_trial and udp_trial.origin_arm:
                    check = report["http_preflight"] = {"received_bytes": 0, "started_at": time.monotonic()}
                    try:
                        transfer("0", receipt=check)
                    except Exception as error:
                        check["failed"] = type(error).__name__
                        raise
                    finally:
                        check["ended_at"] = time.monotonic()
                        check["origin"] = origin.transfer_observations({"0"})
                else:
                    transfer(0)
                smoke.await_traffic_baseline(state, True)
                start = time.monotonic()
                run_phase(report, "idle", 10, workers, start)
                before = smoke.await_traffic_baseline(state, True)
                if udp_downlink:
                    for role in ("xray", "tun2socks"):
                        require_owned_worker(probe, process.pid, workers[role], role)
                    core = probe.with_name("xray.exe") if udp_trial or os.environ.get("UDP_RECOVERY_PAIR") == "true" else None
                    if udp_trial:
                        udp_trial.record(workers, report)
                    if sustained:
                        udp_trial.measure(report, endpoint, workers, core, target, origin_tls, origin, start)
                    elif udp_trial and udp_trial.origin_arm and os.getenv("UDP_SCHEDULE") == "true":
                        import runtime_udp_schedule
                        with runtime_udp_schedule.observe(report, workers):
                            udp.measure(report, endpoint, workers, udp_trial.sample, core=core)
                    else:
                        udp.measure(report, endpoint, workers, udp_trial.sample if udp_trial else sample, core=core)
                    if udp_trial:
                        udp_trial.finish(report)
                elif tcp_churn:
                    core = probe.with_name("xray.exe")
                    api_port = churn.owned_stats_port(workers["xray"], core)
                    churn.measure(report, workers, core, api_port, target, origin_tls, origin, heap_port,
                                  peer_seconds=churn_peer_seconds)
                else:
                    for label in ("early_load", "middle_load", "late_load"):
                        run_phase(report, label, load_seconds // 3, workers, start, transfer, **traffic_options)
                    run_phase(report, "post_load_idle", 15, workers, start)
                after = smoke.await_traffic_counters(state, before, True, True)
                if udp_downlink:
                    # State updates are asynchronous. A fresh tick may still
                    # describe an earlier point in the one-way transfer.
                    deadline = time.monotonic() + 5
                    while after["download"] - before["download"] < report["payload_bytes"] and time.monotonic() < deadline:
                        time.sleep(0.1)
                        after = smoke.await_traffic_counters(state, before, True, True)
                report["tunnel_downlink_bytes"] = after["download"] - before["download"]
                report["tunnel_uplink_bytes"] = after["upload"] - before["upload"]
                assert report["tunnel_downlink_bytes"] >= report["payload_bytes"], "Owned counters missed the payload"
                if inject_stalls:
                    for worker in ("tun2socks", "xray"):
                        workers = exercise_stall(probe, process, state, workers, report, worker, transfer, psutil)
                    # Prove byte integrity and sustained progress after both generations changed.
                    run_phase(report, "after_recovery", 15, workers, start, transfer, **traffic_options)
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
    parser.add_argument("--load-minutes", type=int, choices=(3, 10, 45), default=3)
    parser.add_argument("--transfers-per-second", type=int, choices=(4, 5), default=TRANSFERS_PER_SECOND)
    parser.add_argument("--transport", choices=protocols.TRANSPORTS)
    parser.add_argument("--exercise-stalls", action="store_true", help="Suspend each owned worker after the short soak")
    parser.add_argument("--tcp-churn", action="store_true", help="Three 20-second series of short verified TCP exchanges")
    parser.add_argument("--tcp-peer-uplink-only", type=int, choices=(1, 2),
                        help="Dedicated short TCP peer control on the test branch")
    parser.add_argument("--udp-downlink", choices=("udp-ipv4", "udp-ipv6", "udp-ipv4-limited", "udp-ipv6-limited"),
                        help="One isolated 60-second UDP run")
    args = parser.parse_args()
    if args.udp_downlink and args.udp_downlink.endswith("-limited") and os.environ.get("UDP_RECOVERY_PAIR") != "true":
        parser.error("Limited pacing requires the paired UDP workflow")
    if args.tcp_churn and (not args.transport or args.exercise_stalls):
        parser.error("--tcp-churn needs an owned VLESS transport without injected stalls")
    if args.exercise_stalls and args.load_minutes != 3:
        parser.error("--exercise-stalls requires the short 3-minute soak")
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("The sustained VPN test requires a disposable GitHub Windows runner")

    import psutil

    directory = args.directory.resolve()
    report = dict(head=os.environ.get("GITHUB_SHA"), load_minutes=args.load_minutes,
                  transfers_per_second=args.transfers_per_second, payload_bytes=0, samples={}, phases={},
                  recovery=[], planned_worker_stalls=args.exercise_stalls, transport=args.transport, passed=False,
                  cpu_scope="Owned long-lived workers only; one-shot stats queries are separate processes.")
    try:
        if args.udp_downlink:
            report.update(transport=args.udp_downlink, load_minutes=1, transfers_per_second=4096)
        run(directory / "runtime_probe.exe", directory, report, psutil, args.load_minutes,
            args.transfers_per_second, args.exercise_stalls, args.transport, args.tcp_churn,
            udp_downlink=args.udp_downlink, churn_peer_seconds=args.tcp_peer_uplink_only)
        if args.udp_downlink and not all(report["udp"]["checks"].values()):
            raise AssertionError("UDP downlink failed a measurement gate; see soak-results.json")
        report["passed"] = True
    finally:
        (directory / "soak-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("WINDOWS_WINTUN_SOAK_PASS=1", flush=True)


if __name__ == "__main__":
    main()
