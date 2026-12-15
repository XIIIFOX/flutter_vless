"""Second, scheduler-based CPU measurement for isolated Actions Wintun runs."""
from contextlib import contextmanager
import ctypes
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading


def counter():
    value = ctypes.c_longlong()
    if not ctypes.windll.kernel32.QueryPerformanceCounter(ctypes.byref(value)):
        raise ctypes.WinError()
    return value.value


def validate(record):
    if (record.get("valid") is not True or record.get("lost_events") != 0 or
            len(record.get("windows", [])) != 12):
        return False
    for row in record["windows"]:
        xray, tun, ms, pct = (row[k] for k in ("xray_ms", "tun2socks_ms", "ms", "cpu_pct"))
        if not all(math.isfinite(x) and x > 0 for x in (xray, tun, ms, pct)):
            return False
        if not (4000 <= ms <= 6000) or abs((xray + tun) * 100 / ms - pct) > .01:
            return False
    return True


@contextmanager
def observe(report, workers):
    if (os.name != "nt" or os.getenv("UDP_ORIGIN_AB") != "true" or
            os.getenv("VLESS_FIXTURE_RUNNER_ENVIRONMENT") != "github-hosted"):
        raise RuntimeError("The scheduler probe requires the hosted origin fixture")
    tool = Path("build/scheduling-probe/SchedulingProbe.dll").resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "schedule.json"
        args = ["dotnet", str(tool), "observe", str(workers["xray"].pid),
                str(workers["tun2socks"].pid), str(output)]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf-8") as process:
            ready = queue.Queue()
            reader = threading.Thread(target=lambda: ready.put(process.stdout.readline().strip()), daemon=True)
            reader.start()
            try:
                if ready.get(timeout=25) != "READY":
                    raise RuntimeError("Scheduler observer unavailable")
                reader.join()
                yield
                samples = report["samples"]["udp"]
                bounds = [s["scheduler_counter"] for s in samples]
                if len(bounds) != 13 or any(b <= a for a, b in zip(bounds, bounds[1:])):
                    raise ValueError("Invalid scheduler observation boundaries")
                Path(str(output) + ".bounds").write_text(
                    "".join(f"{n}\n" for n in bounds), encoding="ascii")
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
            result["schedule"] = record
            valid = validate(record)
            result["checks"]["scheduler_coverage"] = valid
            result["checks"]["scheduler_cpu"] = valid and all(
                w["cpu_pct"] < 50 for w in record["windows"])
