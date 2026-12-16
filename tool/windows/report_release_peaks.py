"""Evaluate the Windows hour without mixing idle, repeat and scheduled load."""
import argparse
import json
import math
from pathlib import Path


OFFERED_BYTES_PER_SECOND = 5 * 1_048_250


def percentile99(values):
    return sorted(values)[math.ceil(len(values) * 0.99) - 1]


def phase_cpu(rows, mode, phase):
    """CPU is processor time summed over the same wall interval, relative to one core."""
    if mode not in ("vpn", "proxy") or len(rows) < 6 or phase not in ("load", "repeat", "idle", "cool", "final"):
        raise ValueError("Missing worker scope or complete five-second window")
    roles = ("xray", "tun2socks") if mode == "vpn" else ("xray",)
    for i, row in enumerate(rows):
        if row["offset"] != i or not math.isfinite(row["seconds"]):
            raise ValueError("Missing or invalid sample")
        for role in roles:
            worker = row["processes"][role]
            cpu = worker["cpu_seconds"]
            if (worker["pid"] <= 0 or worker["pid"] != rows[0]["processes"][role]["pid"]
                    or not math.isfinite(cpu) or cpu < 0):
                raise ValueError("Invalid or replaced worker")
            if i and cpu < rows[i-1]["processes"][role]["cpu_seconds"]:
                raise ValueError("CPU counter reset")
        if i and not 0.5 < row["seconds"] - rows[i-1]["seconds"] < 1.5:
            raise ValueError("Incomplete one-second CPU coverage")

    def pct(a, b, names=roles):
        return 100 * sum(b["processes"][r]["cpu_seconds"] - a["processes"][r]["cpu_seconds"]
                         for r in names) / (b["seconds"] - a["seconds"])

    cpu = [pct(a, b) for a, b in zip(rows, rows[1:])]
    five = [pct(a, b) for a, b in zip(rows, rows[5:])]
    end = cpu.index(max(cpu)) + 1
    a, b = rows[end - 1:end + 1]
    result = dict(mean=pct(rows[0], rows[-1]), p99_1s=percentile99(cpu), p99_5s=percentile99(five[::5]),
                  peak_1s=max(cpu), peak_5s=max(five), peak_end_s=end, width_s=b["seconds"] - a["seconds"],
                  workers={r: pct(a, b, [r]) for r in roles}, at_least_50=sum(v >= 50 for v in cpu))
    longest = current = 0
    for i, value in enumerate(cpu):
        current = current + rows[i+1]["seconds"] - rows[i]["seconds"] if value >= 50 else 0
        longest = max(current, longest)
    result["longest_high_s"] = longest

    # Manager counters refresh asynchronously. Report nearby bytes without
    # attributing the peak to a particular app, traffic source or GC.
    active = phase in ("load", "repeat")
    if not active and max(cpu) >= 50 and end >= 4 and end+3 < len(rows):
        nearby = rows[end-4:end+4]
        counters = [r.get("traffic") for r in nearby]
        if (all(r["payload_bytes"] == 0 for r in nearby)
                and all(c and c["running"] and c["download_available"] for c in counters)
                and all(x["download"] <= y["download"] for x, y in zip(counters, counters[1:]))):
            result["nearby_download_bytes"] = counters[-1]["download"] - counters[0]["download"]

    # Only the single, traffic-correlated idle case gets an informational flag.
    flags = []
    if active and result["mean"] >= 35:
        flags.append("mean-target")
    if longest > 5 or max(five) >= 50:
        flags.append("sustained")
    if max(cpu) > 100:
        flags.append("over-one-core")
    if result["at_least_50"] > 1 or (max(cpu) >= 50
                                    and result.get("nearby_download_bytes", 0) < OFFERED_BYTES_PER_SECOND):
        flags.append("inspect-peak")
    if max(cpu) >= 300:
        flags.append("runaway")
    if active and (result["mean"] >= 50 or max(result["p99_1s"], result["p99_5s"]) >= 50):
        flags.append("load-limit")
    result["flags"] = flags
    result["status"] = ("block" if "runaway" in flags or "load-limit" in flags else
                        "review" if flags else "observed" if max(cpu) >= 50 else "ok")
    return result


def valid_batch(batch):
    # finish_ms is relative to the planned deadline. The Windows wake can
    # precede it by a timer tick. All observations are rounded to 0.001 ms.
    spans = batch["durations_ms"]
    lag, finish = batch["lag_ms"], batch["finish_ms"]
    return (len(spans) == 5 and all(math.isfinite(x) and x >= 0 for x in spans)
            and math.isfinite(lag) and math.isfinite(finish)
            and max(spans) <= finish - lag + .002)


def assess(report):
    """Supplement the harness's delivery and cleanup verdict. Never replace a failure."""
    phases = report["phases"]
    durations = {"idle": 15, "load": 3600, "cool": 300, "repeat": 180, "final": 300}
    if (report["passed"] is not True or report["preflight"]["ok"] is not True
            or report["cleanup"] != dict(policy_filters=0, workers_remaining=[], proxy_restored=True)):
        raise ValueError("The original workload did not pass")
    result = {}
    identity = None
    for phase, duration in durations.items():
        data = phases[phase]
        rows = data["samples"]
        if len(rows) != duration+1:
            raise ValueError("Incomplete phase: " + phase)
        stats = result[phase] = phase_cpu(rows, report["mode"], phase)
        for row in rows:
            pids = {r: p["pid"] for r, p in row["processes"].items()}
            if identity is None:
                identity = pids
            if identity != pids:
                raise ValueError("Worker set changed during the run")
        if phase in ("load", "repeat"):
            batches = data["batches"]
            expected = duration * OFFERED_BYTES_PER_SECOND
            if (data["errors"] or data["verified_bytes"] != expected or data["counter_bytes"] < expected
                    or len(batches) != duration or not duration <= data["elapsed_s"] <= duration / .99
                    or not all(valid_batch(b) for b in batches)):
                raise ValueError("Delivery, duration or counters incomplete")
            # A late group needs investigation. The scheduled deadline alone
            # doesn't prove that a TCP stream stopped forwarding for a second.
            if any(max(b["finish_ms"], max(b["durations_ms"])) >= 1000 for b in batches):
                stats["flags"].append("late-batch")
                if stats["status"] != "block":
                    stats["status"] = "review"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    verdicts = assess(json.loads(args.report.read_text(encoding="utf-8")))
    print(json.dumps(verdicts, indent=2, allow_nan=False))
    if any(v["status"] == "block" for v in verdicts.values()):
        raise SystemExit("Windows runtime exceeded the CPU acceptance limit")
    if any(v["status"] == "review" for v in verdicts.values()):
        print("::warning::Review Windows CPU or delivery before accepting this run")


if __name__ == "__main__":
    main()
