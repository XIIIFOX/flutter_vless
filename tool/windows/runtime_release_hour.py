"""Hour of verified Windows VPN/SOCKS transfers with uninterrupted per-PID observations."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import io
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
import zipfile

import runtime_smoke as smoke
import runtime_soak as soak
import install_published_runtime as published
import release_ipv6_udp as release

RATE = 5
SIZE = 41_930_000 // 8 // RATE
BODY = (bytes(range(256)) * (SIZE // 256 + 1))[:SIZE-8]
HOUR = 3600
COOL = 300
REPEAT = 180
LOOPBACK = "127.0.0.1"
ROOT = Path(__file__).resolve().parents[2]
TUN_ZIP = ROOT / "lib/src/setup/windows/tun2socks-windows-amd64.zip"
TUN_ZIP_SHA256 = "b560206d87aa85b18e02906a543f1a70644833189eb4b7690b81ad445b8c3ead"
TUN_LICENSE_SHA256 = "58d7021adf3b02ec2796d3942ac4aa85e432a67e91f9ea9c9e169a1d7a5e42ab"
PINS = {
    "xray.exe": published.CORE_SHA256,
    "tun2socks.exe": release.GUARDED_TUN,
    "wintun.dll": release.PINNED["wintun.dll"],
    "geoip.dat": "010bfc2e353c5e34e23156004944444ca260bae999e73171bdd7974056557959",
    "geosite.dat": "8474140bc89940897ee2b629be8fc92f34a496bd32e45829605d17715f4340d6",
}



def validate_worker(data):
    """Use only the managed setup ZIP. The standalone Example worker is a historical control."""
    if hashlib.sha256(data).hexdigest() != TUN_ZIP_SHA256:
        raise ValueError("Managed helper archive digest mismatch")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if z.namelist() != ["tun2socks.exe", "LICENSE.tun2socks"]:
            raise ValueError("Unexpected managed helper ZIP layout")
        files = {name: z.read(name) for name in z.namelist()}
    if hashlib.sha256(files["tun2socks.exe"]).hexdigest() != PINS["tun2socks.exe"] or (
            hashlib.sha256(files["LICENSE.tun2socks"]).hexdigest() != TUN_LICENSE_SHA256):
        raise ValueError("Managed helper digest mismatch")
    return files


def prepare(directory):
    receipt = json.loads((directory / "published-runtime-results.json").read_bytes())
    if (published.TAG != "xray-windows-v26.12.22-r1" or receipt.get("success") is not True
            or receipt.get("runtime_source") != "published" or receipt.get("tag") != published.TAG
            or receipt.get("core_sha256") != published.CORE_SHA256
            or receipt.get("archive_sha256") != published.ZIP_SHA256
            or receipt.get("manifest_sha256") != published.MANIFEST_SHA256
            or receipt.get("producer_head") != published.PRODUCER_HEAD
            or release.digest(directory / "published-runtime-manifest-results.json") != published.MANIFEST_SHA256):
        raise ValueError("Expected the pinned published Windows release receipt")
    files = validate_worker(TUN_ZIP.read_bytes())
    files["wintun.dll"] = (ROOT / "example/windows/xray/wintun.dll").read_bytes()
    if hashlib.sha256(files["wintun.dll"]).hexdigest() != PINS["wintun.dll"]:
        raise ValueError("Wintun digest mismatch")
    for name, data in files.items():
        with (directory / name).open("xb") as target:
            target.write(data)
    if {name: release.digest(directory / name) for name in PINS} != PINS:
        raise ValueError("Staged Windows image differs from the verified release")
    return dict(tag=published.TAG, manifest_sha256=published.MANIFEST_SHA256,
                producer=published.PRODUCER_HEAD, archive_sha256=published.ZIP_SHA256,
                helper_archive_sha256=TUN_ZIP_SHA256)


def go_stats(core, port):
    # The observed worker owns the StatsService. No second API is configured.
    raw = subprocess.check_output([str(core), "api", "statssys", f"-server=127.0.0.1:{port}", "-timeout=2"],
                                  timeout=5, text=True, stderr=subprocess.DEVNULL)
    stats = {k.lower(): int(v) for k, v in json.loads(raw).items()}
    assert stats.get("alloc", 0) > 0 and stats.get("sys", 0) >= stats["alloc"], "Invalid Go StatsService sample"
    # Protobuf JSON may omit zero-valued counters.
    return {k: stats.get(k, 0) for k in ("alloc", "totalalloc", "sys", "numgc", "pausetotalns",
                                        "liveobjects", "numgoroutine")}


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


class Origin(BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self):
        if self.headers.get("Host") != soak.HOST or not self.path[1:].isdigit():
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(SIZE))
        self.send_header("X-Fixture", self.server.token)
        self.end_headers()
        self.wfile.write(int(self.path[1:]).to_bytes(8, "big") + BODY)

    def log_message(self, *_):
        pass


def socks_connect(sock, port):
    host = soak.HOST.encode("ascii")
    sock.sendall(b"\x05\x01\x00")
    assert smoke.exact(sock, 2) == b"\x05\x00", "SOCKS negotiation failed"
    sock.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host + port.to_bytes(2, "big"))
    head = smoke.exact(sock, 4)
    assert head[:3] == b"\x05\x00\x00" and head[3] in (1, 3, 4), "SOCKS CONNECT failed"
    length = smoke.exact(sock, 1)[0] if head[3] == 3 else {1: 4, 4: 16}[head[3]]
    smoke.exact(sock, length + 2)


def request(key, target, source, token, proxy_port=None):
    begin = time.monotonic()
    received = 0
    try:
        with socket.create_connection(target, timeout=5) as conn:
            assert conn.getsockname()[0] == source, "Wrong interface"
            if proxy_port is not None:
                socks_connect(conn, proxy_port)
            conn.sendall(f"GET /{key} HTTP/1.1\r\nHost: {soak.HOST}\r\nConnection: close\r\n\r\n".encode("ascii"))
            with http.client.HTTPResponse(conn) as response:
                response.begin()
                assert response.status == 200 and response.length == SIZE, "Invalid response"
                data = response.read()
                received = len(data)
                assert response.getheader("X-Fixture") == token, "Wrong origin"
                assert data == key.to_bytes(8, "big") + BODY, "Wrong payload"
        return dict(ok=True, elapsed_ms=round((time.monotonic()-begin)*1000, 3))
    except (OSError, EOFError, http.client.HTTPException, AssertionError) as error:
        if isinstance(error, http.client.IncompleteRead):
            received = len(error.partial)
        return dict(ok=False, error=type(error).__name__, key=key, received=received,
                    elapsed_ms=round((time.monotonic()-begin)*1000, 3))


def wait_until(t):
    time.sleep(max(0, t-time.monotonic()))


def phase(report, name, seconds, transfer, workers, state, core, port, start, save):
    # Sampling uses a separate clock so a slow request can't erase a CPU peak.
    rows = report["phases"][name] = dict(samples=[], go=[], batches=[], errors=[], verified_bytes=0)
    t0 = time.monotonic()
    rows["start_s"] = t0-start

    cancel = threading.Event()

    def memory():
        for offset in range(0, seconds+1, 15):
            if cancel.wait(max(0, t0 + offset - time.monotonic())):
                return
            obs = {"offset": offset, "seconds": time.monotonic()-start}
            try:
                obs.update(go_stats(core, port))
            except (OSError, ValueError, AssertionError, subprocess.SubprocessError) as err:
                obs["error"] = type(err).__name__
            rows["go"].append(obs)

    def monitor():
        for offset in range(seconds+1):
            if cancel.wait(max(0, t0 + offset - time.monotonic())):
                return
            row = soak.sample(workers, start, rows["verified_bytes"], cpu_split=True)
            row["offset"] = offset
            row["traffic"] = smoke.read_traffic_state(state)
            rows["samples"].append(row)
            if offset and offset % 300 == 0:
                print(name, offset, rows["verified_bytes"], row["processes"], flush=True)
                save()

    with ThreadPoolExecutor(max_workers=RATE+2) as pool:
        monitor_task, memory_task = pool.submit(monitor), pool.submit(memory)
        try:
            if transfer:
                for i in range(seconds):
                    due = t0+i
                    wait_until(due)
                    if monitor_task.done():
                        monitor_task.result()
                    lag = time.monotonic()-due
                    base = 1 + (i + (HOUR if name == "repeat" else 0))*RATE
                    attempts = list(pool.map(transfer, range(base, base+RATE)))
                    failed = [r for r in attempts if not r["ok"]]
                    rows["errors"].extend(failed)
                    rows["verified_bytes"] += (RATE-len(failed))*SIZE
                    rows["batches"].append(dict(lag_ms=round(lag*1000, 3),
                        finish_ms=round((time.monotonic()-due)*1000, 3),
                        durations_ms=[r["elapsed_ms"] for r in attempts]))
                    if len(rows["errors"]) >= 50:
                        raise RuntimeError("Too many failed responses")
            wait_until(t0+seconds)
            rows["elapsed_s"] = time.monotonic()-t0
            monitor_task.result()
            memory_task.result()
        finally:
            cancel.set()
    save()


def proxy_state():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
        result = []
        for field in ("ProxyEnable", "ProxyServer", "ProxyOverride", "AutoConfigURL"):
            try:
                value = winreg.QueryValueEx(key, field)[0]
            except FileNotFoundError:
                value = None
            result.append(value or None)
        return result


def launch(directory, vpn, psutil, report, save):
    probe, core = directory/"runtime_probe.exe", directory/"xray.exe"
    profile, stop, state, guard_stop = [directory/("hour."+s) for s in ("json", "stop", "state", "guard-stop")]
    assert not any(p.exists() for p in (profile, stop, state, guard_stop))
    assert smoke.native(probe, "policy-count") == "0"
    initial_proxy = proxy_state()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect(("192.0.2.1", 9))
        address = route.getsockname()[0]
    smoke.REAL_DNS = True
    with ExitStack() as stack:
        origin = smoke.start_profile_server(stack, ThreadingHTTPServer((address, 0), Origin))
        origin.token = os.urandom(16).hex()
        dns = smoke.Server((address, 0), smoke.DirectDns)
        dns.questions, dns.questions_lock = [], threading.Lock()
        smoke.start_profile_server(stack, dns)
        dest = origin.server_port
        config = soak.load_profile(address, dest, dns.server_address[1])
        if not vpn:
            config["inbounds"] = smoke.config(False)["inbounds"]
        profile.write_text(json.dumps(config), encoding="utf-8")
        log = stack.enter_context((directory/"service.log").open("w"))
        seconds = HOUR+2*COOL+REPEAT+240
        args = [str(probe), "run-vpn" if vpn else "run-proxy", str(profile), str(seconds), str(stop), str(state)]
        child = subprocess.Popen(args, cwd=directory, stdout=log, stderr=log)
        guard = None
        try:
            if vpn:
                guard = subprocess.Popen([str(probe), "guard", str(child.pid), str(seconds+45), str(guard_stop)],
                                         cwd=directory, stdout=log, stderr=log)
            deadline = time.monotonic()+50
            while time.monotonic() < deadline and child.poll() is None:
                ready = smoke.read_traffic_state(state)
                if ready and ready["running"] and ready["protecting"] == vpn:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("No matching native readiness")
            if vpn:
                workers = soak.workers_for(psutil, child.pid, report)
            else:
                parent = psutil.Process(child.pid)
                images = smoke.verify_live_images(psutil, child.pid, directory, {"xray.exe": PINS["xray.exe"]})
                workers = {"runtime_probe": parent, "xray": images["xray.exe"]}
            report["verified_images"] = {role: release.digest(Path(worker.exe()))
                                         for role, worker in workers.items() if role != "runtime_probe"}
            port = owned_stats_port(workers["xray"], core)

            def transfer(key):
                if vpn:
                    return request(key, (smoke.PROFILE_TUN_TARGET, dest), "10.0.85.2", origin.token)
                return request(key, (LOOPBACK, smoke.PORTS["inbound"]), LOOPBACK, origin.token, dest)

            preflight = report["preflight"] = transfer(0)
            assert preflight["ok"], "The protected path failed before the load"
            smoke.await_traffic_baseline(state, vpn)
            start = time.monotonic()
            for name, duration, active in (("idle", 15, False), ("load", HOUR, True), ("cool", COOL, False),
                                           ("repeat", REPEAT, True), ("final", COOL, False)):
                if active:
                    before = smoke.await_traffic_baseline(state, vpn)
                phase(report, name, duration, transfer if active else None, workers, state, core, port, start, save)
                if name in ("cool", "final"):
                    after = smoke.await_traffic_counters(state, before, True, vpn)
                    load = report["phases"]["load" if name == "cool" else "repeat"]
                    load["counter_bytes"] = after["download"]-before["download"]
                    load["counter_upload"] = after["upload"]-before["upload"]
            stop.touch()
            assert child.wait(timeout=18) == 0, "Stop failed"
            report["cleanup"] = dict(policy_filters=int(smoke.native(probe, "policy-count")),
                workers_remaining=[name for name, worker in workers.items() if worker.is_running()],
                proxy_restored=initial_proxy == proxy_state())
            assert report["cleanup"] == dict(policy_filters=0, workers_remaining=[], proxy_restored=True)
        finally:
            try:
                release.stop(child, stop, 18)
            finally:
                try:
                    if vpn:
                        smoke.native(probe, "release-protection")
                finally:
                    if guard is not None:
                        release.stop(guard, guard_stop, 10)


def verify(report):
    for name, duration in (("load", HOUR), ("repeat", REPEAT)):
        load = report["phases"][name]
        assert len(load["batches"]) == duration and len(load["samples"]) == duration+1
        assert not load["errors"] and load["verified_bytes"] == duration*RATE*SIZE
        assert load["counter_bytes"] >= load["verified_bytes"] and load["counter_upload"] > 0
        assert duration <= load["elapsed_s"] <= duration/0.99
        assert len([r for r in load["go"] if "alloc" in r]) >= duration/15*0.95


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=["vpn", "proxy"])
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    if not (__debug__ and os.name == "nt" and os.getenv("GITHUB_ACTIONS") == "true"
            and os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.getenv("GITHUB_REF") in ("refs/heads/main", "refs/heads/fr/vpn-runtime-r2")
            and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted" and os.getenv("RUNNER_ARCH") == "X64"):
        raise SystemExit("Use the disposable Windows Actions test matrix only")
    import psutil
    directory = args.directory.resolve()
    report = dict(head=os.environ["GITHUB_SHA"], mode=args.mode, machine=os.environ["MACHINE"],
                  run_id=os.environ["GITHUB_RUN_ID"], phases={}, passed=False,
                  tun_build="guard", verified_generations=0, release=prepare(directory))
    report["sha256"] = {name: hashlib.sha256((directory/name).read_bytes()).hexdigest() for name in PINS}
    assert report["sha256"] == PINS

    def save():
        temp = directory/"hour.tmp"
        temp.write_text(json.dumps(report, separators=(",", ":")), encoding="utf-8")
        temp.replace(directory/"hour-results.json")

    try:
        launch(directory, args.mode == "vpn", psutil, report, save)
        verify(report)
        assert {k: release.digest(directory / k) for k in PINS} == PINS, "Staged runtime changed"
        report["passed"] = True
    finally:
        save()
    print("WINDOWS_RELEASE_HOUR_PASS", args.mode)


if __name__ == "__main__":
    main()
