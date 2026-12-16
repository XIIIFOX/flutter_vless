"""Second, scheduler-based CPU measurement for isolated Actions Wintun runs."""
from contextlib import contextmanager
from contextvars import ContextVar
import ctypes
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading

_publisher = ContextVar("scheduler_publisher", default=None)
_ROLES = ("xray", "tun2socks")


def _windows(seconds):
    if type(seconds) is not int or seconds % 5 or not 5 <= seconds <= 3600:
        raise ValueError("Expected 1 to 720 five-second scheduler windows")
    return seconds // 5


def _qpc():
    value = ctypes.c_longlong()
    if not ctypes.windll.kernel32.QueryPerformanceCounter(ctypes.byref(value)):
        raise ctypes.WinError()
    return value.value


def _frequency():
    # Query the same clock used by Stopwatch. A CPU cycle is not a QPC tick.
    value = ctypes.c_longlong()
    if not ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(value)):
        raise ctypes.WinError()
    return value.value


def counter():
    value = _qpc()
    publish = _publisher.get()
    if publish is not None:
        publish(value)
    return value


@contextmanager
def _stream(pipe, count):
    # Trial.sample runs in the observer's context. Each marker precedes that
    # sample's process queries, exactly as it does in the saved UDP report.
    sent = []

    def publish(value):
        if (type(value) is not int or value <= 0 or value >= 1 << 63 or
                len(sent) >= count + 1 or (sent and value <= sent[-1])):
            raise ValueError("Invalid scheduler observation boundary")
        pipe.write(f"{value}\n")
        pipe.flush()
        sent.append(value)

    token = _publisher.set(publish)
    try:
        yield sent
    finally:
        _publisher.reset(token)


def _bounds(report, sent, count):
    samples = report["samples"]["udp"]
    values = [s.get("scheduler_counter") for s in samples]
    if (len(values) != count + 1 or any(type(n) is not int for n in values)
            or values != sent):
        raise ValueError("Scheduler observation boundaries do not match samples")
    return "".join(f"{n}\n" for n in values)


def validate(record, *, seconds=60):
    count = _windows(seconds)
    if (not isinstance(record, dict) or record.get("valid") is not True or
            type(record.get("lost_events")) is not int or record["lost_events"] != 0 or
            record.get("reason") is not None or not isinstance(record.get("windows"), list) or
            len(record["windows"]) != count or set(record) - {"valid", "lost_events", "windows", "reason"}):
        return False
    for row in record["windows"]:
        if not isinstance(row, dict) or set(row) != {"xray_ms", "tun2socks_ms", "ms", "cpu_pct"}:
            return False
        xray, tun, ms, pct = (row.get(k) for k in ("xray_ms", "tun2socks_ms", "ms", "cpu_pct"))
        if not all(type(x) in (float, int) and 0 < x <= 64 * 6000 for x in (xray, tun, ms, pct)):
            return False
        if not (4000 <= ms <= 6000) or pct > 6400 or not math.isclose(
                (xray + tun) * 100 / ms, pct, rel_tol=1e-12):
            return False
    return True


def check_trace(record, samples, pids, frequency):
    """Cross-check a structurally valid trace against the live sampling run.

    The producer emits doubles multiplied by 1000 / Stopwatch.Frequency.
    Recover its integer slices and replay the exact arithmetic before using
    the CPU estimate. The two clocks can have different reference points.
    """
    if type(frequency) is not int or not 0 < frequency < 1 << 63:
        return "qpc_frequency"
    if len(samples) != len(record["windows"]) + 1:
        return "bounds_count"
    scale = 1000.0 / frequency
    # Every scheduler marker is read after perf_counter and before the end
    # of that sample. Demand a single possible clock offset for ALL markers.
    # Subtract integer QPC epochs first, even for counters above 2**53.
    low, high = 0., math.inf
    epsilon = max(.001, 2 * scale)
    for i, sample in enumerate(samples):
        processes = sample.get("processes")
        if not isinstance(processes, dict):
            return "worker_identity"
        for role in _ROLES:
            worker = processes.get(role)
            if not isinstance(worker, dict) or type(worker.get("pid")) is not int or worker["pid"] != pids[role]:
                return "worker_identity"
        stamp, span = sample.get("qpc_s"), sample.get("sample_ms")
        if (not all(type(v) in (float, int) and 0 <= v < 1 << 63 for v in (stamp, span))
                or span <= 0 or (i and stamp <= samples[i-1]["qpc_s"])):
            return "sample_clock"
        offset = ((sample["scheduler_counter"] - samples[0]["scheduler_counter"]) * scale
                  - (stamp - samples[0]["qpc_s"]) * 1000)
        low, high = max(low, -offset - epsilon), min(high, span - offset + epsilon)
        if low > high:
            return "sample_clock"
    for a, b, row in zip(samples, samples[1:], record["windows"]):
        elapsed = b["scheduler_counter"] - a["scheduler_counter"]
        if elapsed <= 0 or elapsed * scale != row["ms"]:
            return "window_ticks"
        x, t = (round(row[role + "_ms"] / scale) for role in _ROLES)
        if (min(x, t) <= 0 or x * scale != row["xray_ms"] or t * scale != row["tun2socks_ms"]
                or 100.0 * (x + t) / elapsed != row["cpu_pct"]
                or (row["cpu_pct"] < 50) != (2 * (x + t) < elapsed)):
            return "worker_ticks"
    return None


@contextmanager
def observe(report, workers, *, seconds=60):
    count = _windows(seconds)
    if (os.name != "nt" or os.getenv("UDP_ORIGIN_AB") != "true" or
            os.getenv("VLESS_FIXTURE_RUNNER_ENVIRONMENT") != "github-hosted"):
        raise RuntimeError("The scheduler probe requires the hosted origin fixture")
    pids = {role: workers[role].pid for role in _ROLES}
    if (any(type(pid) is not int or not 0 < pid < 1 << 31 for pid in pids.values())
            or len(set(pids.values())) != len(_ROLES)):
        raise ValueError("Expected two distinct worker processes")
    tool = Path("build/scheduling-probe/SchedulingProbe.dll").resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "schedule.json"
        args = ["dotnet", str(tool), "observe", str(pids["xray"]), str(pids["tun2socks"]), str(output)]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf-8") as process:
            ready = queue.Queue()
            reader = threading.Thread(target=lambda: ready.put(process.stdout.readline().strip()), daemon=True)
            reader.start()
            try:
                if ready.get(timeout=25) != "READY":
                    raise RuntimeError("Scheduler observer unavailable")
                reader.join()
                with _stream(process.stdin, count) as sent:
                    yield
                Path(str(output) + ".bounds").write_text(
                    _bounds(report, sent, count), encoding="ascii")
            finally:
                # The child owns one private ETW session. It also stops on EOF.
                try:
                    if process.poll() is None:
                        try:
                            process.stdin.write("STOP\n")
                            process.stdin.close()
                        except BrokenPipeError:
                            pass
                        process.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise
                finally:
                    reader.join(timeout=2)
            if process.returncode:
                raise RuntimeError("Scheduler observer failed")
            record = json.loads(output.read_text(encoding="utf-8-sig"))
            result = report["udp"]
            valid = validate(record, seconds=seconds)
            if valid:
                reason = check_trace(record, report["samples"]["udp"], pids, _frequency())
                if reason:
                    valid = False
                    record = dict(valid=False, lost_events=0, windows=[], reason=reason)
            elif not isinstance(record, dict) or record.get("valid") is not False:
                lost = record.get("lost_events") if isinstance(record, dict) else None
                record = dict(valid=False, lost_events=lost if type(lost) is int and lost >= 0 else None,
                              windows=[], reason="invalid_record")
            result["schedule"] = record
            result["checks"]["scheduler_coverage"] = valid
            result["checks"]["scheduler_cpu"] = valid and all(
                w["cpu_pct"] < 50 and (w["xray_ms"] + w["tun2socks_ms"]) * 2 < w["ms"]
                for w in record["windows"])
