"""Opt-in single-runner Windows UDP ABBA comparison. No changes to sender pacing."""
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import time

import runtime_soak as soak
import runtime_udp_downlink as udp


ROLES = ("xray", "tun2socks")
ORDER = (("udp-ipv4", "A"), ("udp-ipv6", "A"), ("udp-ipv6", "B"), ("udp-ipv4", "B"))
ORDER += tuple(reversed(ORDER))
PINNED = {
    "xray.exe": "09e0fdcbf410abb9a0707be8f8ccbbe280a16e1b68a9fae4ab8eba6a914d72b8",
    "tun2socks.exe": "a1f8ac84852ed9a9c7a50949cd0290b6f1594e118bf053416b9b55b7cd7ae414",
    "wintun.dll": "e5da8447dc2c320edc0fc52fa01885c103de8c118481f683643cacc3220dafce",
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


def worker_setting(process):
    # Only the single controlled field is retained. This confirms inheritance,
    # not the active value inside a Go runtime that may override it later.
    value = process.environ().get("GOMAXPROCS")
    return "unset" if value is None else "1" if value == "1" else "unexpected"


class Trial:
    def __init__(self, index, transport, arm, cycles):
        self.name = f"udp-ab-{index:02d}-{transport}-{arm}"
        self.setting = dict(A="unset", B="1")[arm]
        self.cycles = cycles
        self.origin_arm = None

    def environment(self):
        env = os.environ.copy()
        env.pop("GOMAXPROCS", None)
        if self.setting != "unset":
            env["GOMAXPROCS"] = self.setting
        return env

    def record(self, workers, report):
        seen = {role: worker_setting(workers[role]) for role in ROLES}
        report["gomaxprocs"] = dict(expected=self.setting, observed_env=seen,
                                    inherited=all(value == self.setting for value in seen.values()),
                                    active_runtime_verified=False)

    def sample(self, workers, start, payload_bytes):
        began = time.perf_counter()
        if self.origin_arm:
            if os.getenv("UDP_SCHEDULE") == "true":
                import runtime_udp_schedule
                stamp = runtime_udp_schedule.counter()
            row = soak.sample(workers, start, payload_bytes, cpu_split=True)
            row["qpc_s"] = began
            if os.getenv("UDP_SCHEDULE") == "true":
                row["scheduler_counter"] = stamp
        else:
            row = soak.sample(workers, start, payload_bytes)
        for role in ROLES:
            process = row["processes"][role]
            process["cycles"] = self.cycles(process["pid"])
        row["sample_ms"] = 1000 * (time.perf_counter() - began)
        return row

    def finish(self, report):
        rows, result = report["samples"]["udp"], report["udp"]
        windows = result["windows"]
        assert len(windows) == len(rows) - 1
        totals = dict.fromkeys(ROLES, 0)
        for before, after, window in zip(rows, rows[1:], windows):
            window["workers"] = {}
            for role in ROLES:
                a, b = before["processes"][role], after["processes"][role]
                assert a["pid"] == b["pid"], "Owned process changed during measurement"
                elapsed = b["cpu_seconds"] - a["cpu_seconds"]
                delta = b["cycles"] - a["cycles"]
                totals[role] += delta
                window["workers"][role] = dict(cpu_seconds=elapsed, cycles=delta,
                    zero_ticks_with_cycles=(elapsed == 0 and delta > 0))
        if self.origin_arm:
            import runtime_udp_origin as origin_ab
            result["cpu_diagnostics"] = origin_ab.cpu_diagnostics(rows, windows, ROLES)
        covered = sum(w["verified"] for w in windows)
        result["cycles"] = dict(total=totals, sampled_packets=covered,
            per_verified=sum(totals.values()) / covered if covered else None,
            zero_tick_windows={role: [w["end_s"] for w in windows
                if w["workers"][role]["zero_ticks_with_cycles"]] for role in ROLES},
            max_sample_ms=max(row["sample_ms"] for row in rows))
        result["checks"].update(
            worker_environment=report["gomaxprocs"]["inherited"],
            worker_cpu_coverage=all(w["workers"][role]["cpu_seconds"] > 0
                                    for w in windows for role in ROLES),
            cycle_coverage=all(w["workers"][role]["cycles"] > 0
                               for w in windows for role in ROLES))


def hashes(directory):
    return {name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
            for name in (*PINNED, "runtime_probe.exe")}


def write(path, data):
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def compare(directory, psutil, cycles, *, copy_pair=None):
    summary = dict(head=os.environ["GITHUB_SHA"], hashes=hashes(directory), host_cpus=os.cpu_count(),
                   passed=False, trials=[])
    if not PINNED.items() <= summary["hashes"].items():
        raise AssertionError("Unexpected Windows runtime")
    summary_path = directory / "ab-results.json"
    if summary_path.exists():
        raise FileExistsError("Worker A/B needs fresh outputs")
    if copy_pair is not None:
        summary[copy_pair.mode + "_ab"] = copy_pair.receipt
    for index, (family, arm) in enumerate(ORDER, 1):
        trial = Trial(index, family, arm, cycles)
        if copy_pair is not None and copy_pair.mode == "origin":
            trial.origin_arm = arm if copy_pair.factor == "queue" else "B"
        if copy_pair is not None and copy_pair.mode in ("receive", "adaptive", "origin"):
            trial.name = f"udp-{copy_pair.mode}-ab-{index:02d}-{family}-{arm}"
        path = directory / (trial.name + "-results.json")
        print(f"Starting {trial.name}", flush=True)
        report = dict(head=summary["head"], arm=arm, transport=family, load_minutes=1,
                      transfers_per_second=udp.RATE, payload_bytes=0, samples={}, phases={},
                      recovery=[], planned_worker_stalls=False, passed=False,
                      cpu_scope="xray and tun2socks only. Process cycles are a separate measurement.")
        item = dict(file=path.name, transport=family, arm=arm, passed=False)
        summary["trials"].append(item)
        try:
            if hashes(directory) != summary["hashes"]:
                raise AssertionError("Runtime changed between trials")
            probe = directory / "runtime_probe.exe"
            if copy_pair is not None:
                if trial.origin_arm and copy_pair.factor == "phase":
                    report["phase_arm"] = arm
                if not (trial.origin_arm and copy_pair.factor == "parallelism"):
                    trial.setting = "unset"
                probe = copy_pair.probe(arm)
                item["experiment"] = report["experiment"] = copy_pair.mode
                item["tun_sha256"] = report["tun_sha256"] = copy_pair.receipt["arms"][arm]["tun_sha256"]
            soak.run(probe, directory, report, psutil,
                     1, udp.RATE, False, None, udp_downlink=family, udp_trial=trial)
            if report["cleanup"] != dict(policy_filters=0, workers_remaining=[]):
                raise AssertionError("Refusing next trial after incomplete teardown")
            result = report["udp"]
            checks = result["checks"]
            if copy_pair is not None:
                copy_pair.verify_cleanup()
                report["cleanup"]["capture_routes_and_addresses_clear"] = True
                checks["sampled_delivery"] = result["cycles"]["sampled_packets"] == result["verified"]
                if trial.origin_arm:
                    item["go_env"] = report.get("gomaxprocs")
                    if copy_pair.factor == "phase":
                        item["phase"] = result["phase"]
                    item["origin_socket"] = report["origin_socket"]
                    item["cpu_diagnostics"] = result["cpu_diagnostics"]
                    if "schedule" in result:
                        item["schedule"] = result["schedule"]
                    checks["origin_peer"] = all(report["origin_socket"].get(k) for k in ("before", "after"))
                if trial.origin_arm or (copy_pair.mode in ("receive", "adaptive") and arm == "B"):
                    item["receive_buffer"] = report["receive_buffer"] = copy_pair.receive_receipt(report, trial)
                    checks["receive_buffer"] = True
            if "phase_arm" in report:
                checks["matched_phase_sender"] = (result["limited"] is False and
                    result["phase"]["arm"] == report["phase_arm"] and result["phase"]["observed"])
            else:
                checks["original_sender"] = result["limited"] is False
            checks["exact_delivery"] = (report["payload_bytes"] == udp.SIZE * udp.COUNT and
                result["sent"] == result["origin"]["datagrams"] == result["verified"] == udp.COUNT and
                result["missing"] == result["timeline"]["missing_ids"] == 0)
            report["passed"] = all(checks.values())
            if copy_pair is not None and copy_pair.mode in ("adaptive", "origin"):
                item.update(origin=result["origin"],
                            cpu_usable=checks["cpu_coverage"] and checks["worker_cpu_coverage"],
                            pause_count=len(result["timeline"]["sender_pauses"]),
                            packets_after_pause=result["timeline"]["sent_within_100ms_of_resume"],
                            losses_after_pause=result["timeline"]["missing_within_100ms_of_resume"])
            item.update(passed=report["passed"], checks=checks, cycles=result["cycles"],
                        **{k: result[k] for k in ("sent", "verified", "missing", "received_mbps",
                            "max_send_gap_ms", "max_verification_gap_ms", "mean_cpu_pct",
                            "peak_cpu_pct", "peak_worker_rss_bytes")})
        finally:
            # Keep failures. Continue after a failed metric, never after a setup,
            # execution or teardown error.
            write(path, report)
            write(summary_path, summary)
    summary["passed"] = all(trial["passed"] for trial in summary["trials"])
    write(summary_path, summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    directory = parser.parse_args().directory.resolve()
    udp.admit(directory, None, False, False)
    if (os.getenv("UDP_WORKER_AB") != "true" or os.getenv("UDP_RECOVERY_PAIR") == "true"
            or os.getenv("TCP_CHURN") == "true" or os.getenv("VLESS_FIXTURE_TRANSPORT") != "udp-worker-ab"):
        raise SystemExit("Requires the dedicated UDP worker workflow")
    import psutil
    if not compare(directory, psutil, ProcessCycles())["passed"]:
        raise SystemExit("One or more UDP ABBA trials failed a gate. See ab-results.json.")


if __name__ == "__main__":
    main()
