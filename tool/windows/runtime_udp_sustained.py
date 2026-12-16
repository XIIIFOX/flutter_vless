"""Dedicated runner experiment. One UDP association across three independent TCP waves."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import math
import os
from pathlib import Path
import threading
import time

import runtime_soak as soak
import runtime_tcp_churn as churn
import runtime_udp_copy_ab as pair
import runtime_udp_downlink as udp
import runtime_udp_phase as phase
import runtime_udp_spawn as spawn
import runtime_udp_worker_ab as ab

DURATIONS = {"pilot": 180, "hour": 3600, "portable": 180, "portable60": 3600,
             "checkpoint": 180, "checkpoint60": 3600, "portablepeer2": 180, "portableclient2": 180,
             "checkpointabba": phase.ABBA_SECONDS, "portableclient2abba": phase.ABBA_SECONDS,
             "checkpoint60sweep": phase.SWEEP_SECONDS, "portable60sweep": phase.SWEEP_SECONDS}
EOF_CONTROLS = {"portablepeer2-ipv6": "peer_uplink_only_s", "portableclient2-ipv6": "client_uplink_only_s",
                "portableclient2abba-ipv6": "client_uplink_only_s"}
WAVES = {180: (30, 90, 150), 3600: (1200, 2400, 3300)}
TCP = "vless-websocket-tls"


def profile(mode):
    length, _, family = mode.partition("-")
    if (length not in DURATIONS or family not in ("ipv4", "ipv6")
            or (length.startswith(("checkpoint", "portablepeer2", "portableclient2", "portable60sweep"))
                and family != "ipv6")):
        raise ValueError("Invalid sustained UDP measurement")
    return DURATIONS[length], "udp-" + family


@contextmanager
def duration(seconds):
    # The runner starts this fixture in a dedicated interpreter. Both the
    # receiver's ID bounds and sender's deadline must use the same duration.
    original = udp.SECONDS, udp.COUNT
    if seconds not in WAVES or original != (60, 60 * udp.RATE):
        raise ValueError("Unsupported UDP duration or nested measurement")
    try:
        udp.SECONDS, udp.COUNT = seconds, seconds * udp.RATE
        yield
    finally:
        udp.SECONDS, udp.COUNT = original


def stats_times(seconds):
    # Avoid firing a StatsService helper at a sample boundary. Capture the
    # heap before, during and after each wave, including the last one.
    times = set(range(13, seconds, 60))
    for due in WAVES[seconds]:
        times.update((due - 3, due + 9, due + 23))
    return sorted(times)


class Sustained(ab.Trial):
    tcp_transport = TCP

    def __init__(self, family, seconds, cycles):
        super().__init__(1, family, "B", cycles)
        self.origin_arm = "B"
        self.name = "sustained-" + family
        self.seconds = seconds
        self.epoch = None
        self.ready, self.stop = threading.Event(), threading.Event()

    def sample(self, workers, start, payload_bytes):
        row = super().sample(workers, start, payload_bytes)
        if self.epoch is None:
            self.epoch = start
            self.ready.set()
        return row

    def wait(self, offset):
        self.ready.wait()
        return self.epoch is not None and not self.stop.wait(max(0, self.epoch + offset - time.monotonic()))

    def waves(self, data, target, tls, origin):
        for number, due in enumerate(WAVES[self.seconds], 1):
            if not self.wait(due):
                return
            row = dict(offset=due, started_s=time.monotonic() - self.epoch)
            data["waves"].append(row)
            try:
                row.update(churn.burst(number, self.epoch + due, target, tls, origin, phases=True))
            except Exception as error:
                # A failed TCP wave must not discard an hour of UDP observations.
                row["error"] = type(error).__name__
            row["ended_s"] = time.monotonic() - self.epoch
            print("TCP wave", number, row.get("connections", 0), row.get("error", ""), flush=True)

    def counters(self, data, core, port):
        for due in stats_times(self.seconds):
            if not self.wait(due):
                return
            row = dict(offset=due, started_s=time.monotonic() - self.epoch)
            data["go"].append(row)
            try:
                row.update(churn.go_stats(core, port))
            except Exception as error:
                row["error"] = type(error).__name__
            if due % 60 == 13:
                print("UDP elapsed", round(row["started_s"]), "Go alloc", row.get("alloc"),
                      "collections", row.get("numgc"), flush=True)

    def measure(self, report, endpoint, workers, core, target, tls, origin, start):
        import runtime_udp_schedule as schedule
        port = churn.owned_stats_port(workers["xray"], core)
        data = report["concurrent"] = dict(transport=TCP, tcp_phases=True, waves=[], go=[],
                                           before=churn.go_stats(core, port))
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.waves, data, target, tls, origin),
                    pool.submit(self.counters, data, core, port)]
            try:
                with schedule.observe(report, workers, seconds=self.seconds):
                    udp.measure(report, endpoint, workers, self.sample, core=core)
            finally:
                self.stop.set()
                self.ready.set()
            for future in jobs:
                future.result()
        data["after"] = churn.go_stats(core, port)
        soak.run_phase(report, "post_load_idle", 15, workers, start)
        data["idle"] = churn.go_stats(core, port)
        if report.get("checkpoint_inputs"):
            collect_checkpoint(core.parent, report)


def collect_checkpoint(directory, report):
    """Keep UDP, CPU and teardown evidence if the final probe is unavailable."""
    import runtime_udp_checkpoint
    try:
        report["checkpoint"] = runtime_udp_checkpoint.collect(directory, report)
    except (OSError, ValueError, TypeError, KeyError) as error:
        # Keep only the error category in the normal uploaded results file.
        # Never upload arbitrary contents of a malformed worker response.
        report["checkpoint_error"] = type(error).__name__
        print("Checkpoint unavailable", report["checkpoint_error"], flush=True)


def valid_load(data, seconds):
    rows = data["waves"]
    waves = ([r["offset"] for r in rows] == list(WAVES[seconds]) and all(
        "error" not in r and r["connections"] == len(r["flows"]) == churn.RATE * churn.SECONDS
        and r["ended_s"] < seconds and r["start_lag_max_ms"] < 750 for r in rows))
    stats = [data["before"], *data["go"], data["after"], data["idle"]]
    counters = ([r["offset"] for r in data["go"]] == stats_times(seconds) and
                all("error" not in r and r["alloc"] > 0 for r in stats) and
                all(a["numgc"] <= b["numgc"] and a["totalalloc"] <= b["totalalloc"]
                    for a, b in zip(stats, stats[1:])) and stats[-1]["totalalloc"] > stats[0]["totalalloc"])
    return dict(concurrent_tcp=waves, go_coverage=counters)


def below_qpc_limit(windows, seconds):
    """Apply the same strict process budget to the high-resolution wall clock.

    Worker time still comes from the process counters. An independently
    scheduled ETW slice never fills in a missing process increment.
    """
    if len(windows) != seconds // 5:
        return False
    for w in windows:
        dt, pct = w.get("qpc_seconds"), w.get("qpc_cpu_pct")
        cpu = [w.get("workers", {}).get(role, {}).get("cpu_seconds") for role in ab.ROLES]
        if (not all(type(v) in (float, int) and math.isfinite(v) for v in (dt, pct, *cpu))
                or dt <= 0 or min(cpu) < 0 or pct != sum(t * 100 / dt for t in cpu)
                or pct >= 50 or 2 * sum(cpu) >= dt):
            return False
    return True


def assess(report, seconds):
    result = report["udp"]
    checks = result["checks"]
    expected = seconds * udp.RATE
    if "reader_probe" in report or "reader_observed" in checks:
        import runtime_udp_reader_probe as reader
        checks["reader_observed"] = reader.valid(report)
    checks.update(valid_load(report["concurrent"], seconds))
    checks["qpc_cpu"] = below_qpc_limit(result["windows"], seconds)
    if ("sender_process" in report or "spawn" in result.get("sender_probe", {})
            or "isolated_sender" in checks):
        checks["isolated_sender"] = spawn.valid(report)
    mode = phase.MODES.get(report.get("udp_duration"))
    if (mode or "phase_arm" in report or "phase" in result
            or "phase_observed" in checks or "phase_control" in checks):
        observation = result.get("phase")
        observed = phase.observed(observation, result.get("sent"), mode)
        checks["phase_control"] = (
            mode in phase.LENGTH and seconds == phase.LENGTH[mode]
            and report.get("transport") == "udp-ipv6" and report.get("phase_arm") == mode
            and report["concurrent"].get("tcp_phases") is True
            and result.get("clock_groups") == 32 and result.get("max_recovery_rate") == 2
            and observed and observation.get("observed") is True and checks.get("phase_observed") is True)
    if ("checkpoint_inputs" in report or "checkpoint" in report or "checkpoint_error" in report
            or report.get("udp_duration", "").startswith("checkpoint") or "stage_coverage" in checks):
        stages = report.get("checkpoint", {})
        checks["stage_coverage"] = (bool(report.get("checkpoint_inputs")) and "checkpoint_error" not in report
                                    and "portable" not in report and stages.get("valid") is True
                                    and stages.get("verified") is True)
    control = EOF_CONTROLS.get(report.get("udp_duration"))
    markers = set(EOF_CONTROLS.values()).intersection(report)
    if control or markers or "eof_control" in checks:
        checks["eof_control"] = (markers == {control} and report[control] == 2 and seconds == 180
                                 and report["concurrent"].get("tcp_phases") is True and bool(report.get("portable")))
    if report.get("portable"):
        # The uninstrumented binary performs no diagnostic writes. Its local
        # socket tests verify admission separately from the Wintun experiment.
        checks["portable_build"] = (seconds in WAVES and report["portable"]["runtime_socket_readback"] is False
                                    and report["portable"]["arms"]["B"]["tun_sha256"] == report["tun_sha256"])
    else:
        checks["receive_buffer"] = report["receive_buffer"]["after"] == 524288
    checks.update(
        origin_peer=all(report["origin_socket"].get(k) for k in ("before", "after")),
        original_sender=result["limited"] is False,
        target_speed=result["received_mbps"] >= 41.93,
        sampled_delivery=result["cycles"]["sampled_packets"] == result["verified"],
        exact_delivery=(report["payload_bytes"] == udp.SIZE * expected and
            result["sent"] == result["origin"]["datagrams"] == result["verified"] == expected and
            result["missing"] == result["timeline"]["missing_ids"] == 0),
        coverage=(len(result["windows"]) == len(result["schedule"]["windows"]) == seconds // 5 and
                  checks.get("scheduler_coverage") is True and checks.get("scheduler_cpu") is True))
    return all(checks.values())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", required=True, type=Path)
    folder = parser.parse_args().directory.resolve()
    seconds, family = profile(os.environ["UDP_DURATION"])
    isolated = spawn.requested(os.environ["UDP_DURATION"])
    import runtime_udp_ring as ring
    ring_mode = ring.requested()
    if (pair.admit(folder) != "origin" or os.getenv("UDP_ORIGIN_FACTOR") != "parallelism"
            or os.getenv("UDP_SCHEDULE") != "true"):
        raise SystemExit("Requires the dedicated origin candidate and scheduler")
    import psutil
    checkpoints = os.environ["UDP_DURATION"].startswith("checkpoint")
    portable = os.environ["UDP_DURATION"].startswith("portable")  # already validated by profile()
    if portable:
        import runtime_udp_portable
        candidate = runtime_udp_portable.Portable(folder)
    else:
        candidate = pair.CopyPair(folder, "origin", factor="parallelism", checkpoints=checkpoints)
    trial = Sustained(family, seconds, ab.ProcessCycles())
    path = folder / (trial.name + "-results.json")
    if path.exists():
        raise FileExistsError("Sustained trial needs fresh outputs")
    report = dict(head=os.environ["GITHUB_SHA"], hashes=ab.hashes(folder), arm="B", transport=family,
                  udp_duration=os.environ["UDP_DURATION"], load_minutes=seconds // 60,
                  transfers_per_second=udp.RATE, payload_bytes=0, samples={},
                  phases={}, recovery=[], planned_worker_stalls=False, passed=False,
                  tun_sha256=candidate.receipt["arms"]["B"]["tun_sha256"])
    if isolated:
        report["sender_process"] = "spawn"
    if ring_mode:
        report["ring_mode"] = ring_mode
    if report["udp_duration"] in phase.MODES:
        report["phase_arm"] = phase.MODES[report["udp_duration"]]
    if checkpoints:
        report["checkpoint_inputs"] = candidate.receipt["arms"]["B"]["checkpoint_inputs"]
        if not report["checkpoint_inputs"]:
            raise ValueError("No checkpoint source digests")
    try:
        with duration(seconds):
            soak.run(candidate.probe("B"), folder, report, psutil, seconds // 60, udp.RATE, False, None,
                     udp_downlink=family, udp_trial=trial, sustained=True)
        candidate.verify_cleanup()
        report["cleanup"]["capture_routes_and_addresses_clear"] = True
        if portable:
            report["portable"] = candidate.receipt
        else:
            report["receive_buffer"] = candidate.receive_receipt(report, trial)
        report["passed"] = assess(report, seconds)
        print("Gates", report["udp"]["checks"], flush=True)
    finally:
        ab.write(path, report)
    if not report["passed"]:
        raise SystemExit("Sustained UDP gates failed, see measurement artifact")


if __name__ == "__main__":
    main()
