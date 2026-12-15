"""Cross-check and export numeric data from the udp-origin-ab artifact."""
import argparse
import csv
import json
from pathlib import Path


def check(ok, message):
    if not ok:
        raise ValueError(message)


def parse(path, run, runner):
    report = json.loads(path.read_bytes())
    ab = report["origin_ab"]
    factor = ab["factor"]
    check(factor in ("queue", "parallelism", "phase"), "unexpected factor")
    check(ab["arms"]["A"]["tun_sha256"] == ab["arms"]["B"]["tun_sha256"], "binary changed")
    check(runner in (2022, 2025) and run > 0, "unexpected run label")
    check(0 < len(report["trials"]) <= 8, "invalid trial count")
    complete = len(report["trials"]) == 8 and all("verified" in t for t in report["trials"])
    for number, item in enumerate(report["trials"], 1):
        arm, family = item["arm"], item["transport"]
        check(arm == "AABBBBAA"[number - 1] and family == "udp-ipv" + "46644664"[number - 1],
              "unexpected ABBA order")
        name = f"udp-origin-ab-{number:02d}-{family}-{arm}-results.json"
        check(item["file"] == name and family in ("udp-ipv4", "udp-ipv6") and arm in ("A", "B"),
              "unknown trial")
        raw = json.loads((path.parent / name).read_bytes())
        check(raw["head"] == report["head"] and raw["arm"] == arm and raw["transport"] == family,
              "unexpected receipt")
        if "verified" not in item:
            check(number == len(report["trials"]) and not item["passed"], "unexpected partial trial")
            print(f"{run} stopped at trial {number}. Only preceding transfers have measurements.")
            break
        check(not raw["cleanup"]["policy_filters"] and not raw["cleanup"]["workers_remaining"] and
              raw["cleanup"]["capture_routes_and_addresses_clear"], "cleanup")
        env = raw["gomaxprocs"]
        check(env["inherited"] and env["expected"] == ("1" if factor == "parallelism" and arm == "B" else "unset"),
              "worker environment")
        u, buf, outer = raw["udp"], raw["receive_buffer"], raw["origin_socket"]
        check(buf["status"] == "ok" and buf["before"] == 131072 and buf["after"] == buf["requested"] == 524288
              and buf["burst"] == 32, "adaptive receive queue")
        check(outer["before"] and outer["after"] and outer["xray_readback"] is None, "Xray witness")
        check(outer["requested"] == (None if factor == "queue" and arm == "A" else 524288), "request")
        check(u["sent"] + u["unsent"] == u["planned"] == 245760 and
              u["verified"] + u["missing"] == u["sent"], "volume")
        origin, timeline = u["origin"], u["timeline"]
        check(origin["before_counter_missing"] + origin["after_counter_missing"] == u["missing"]
              == timeline["missing_ids"], "origin accounting")
        windows = u["windows"]
        for key in ("sent", "verified", "missing", "received_mbps", "peak_cpu_pct"):
            check(item[key] == u[key], "summary disagrees with receipt")
        check(len(windows) == 12 and u["cycles"]["sampled_packets"] == sum(w["verified"] for w in windows),
              "window coverage")
        common = dict(run=run, runner=runner, factor=factor, complete_run=complete,
                      trial=number, ip=family, arm=arm)
        rows = []
        for w in windows:
            row = dict(common, end_s=w["end_s"], duration=w["seconds"], sent=w["sent"], verified=w["verified"],
                       cpu=w["cpu_pct"], qpc_cpu=w["qpc_cpu_pct"])
            for role in ("xray", "tun2socks"):
                p = w["workers"][role]
                check(p["cycles"] > 0 and abs(p["user_seconds"] + p["kernel_seconds"] - p["cpu_seconds"]) < 1e-6,
                      "worker delta")
                for k in ("user_seconds", "kernel_seconds", "cpu_seconds", "cycles", "zero_ticks_with_cycles"):
                    row[role + "_" + k] = p[k]
            rows.append(row)
        health = u["cpu_diagnostics"]
        phase = u.get("phase", {})
        check((factor == "phase") == bool(phase), "phase report")
        check(item["passed"] == all(item["checks"].values()), "status mismatch")
        duration = sum(row["duration"] for row in rows)
        result = dict(common, **{k: u[k] for k in ("sent", "verified", "missing", "unsent", "duplicates", "bad",
            "reordered", "received_mbps", "max_send_gap_ms", "max_verification_gap_ms", "first_in_group_p99_ms",
            "mean_cpu_pct", "peak_cpu_pct")})
        result.update(before=origin["before_counter_missing"], after=origin["after_counter_missing"],
                      sender_pauses=len(timeline["sender_pauses"]),
                      lost_near_resume=timeline["missing_within_100ms_of_resume"],
                      packets_near_resume=timeline["sent_within_100ms_of_resume"],
                      xray_requested=outer["requested"], winsock_control=outer["standalone_winsock_control"]["after"],
                      phase_delta_ms=phase.get("delta_ms"), phase_seconds=phase.get("seconds_in_band"),
                      intervals_at_50=health["intervals_at_or_above_50"], incomplete=health["incomplete_windows"],
                      qpc_peak=health["qpc_peak_pct"], peak_rss_mib=u["peak_worker_rss_bytes"] / 2**20,
                      cycles_per_verified=u["cycles"]["per_verified"],
                      sampled_packets=u["cycles"]["sampled_packets"], passed=item["passed"],
                      failures="|".join(k for k, v in item["checks"].items() if not v))
        for role in ("xray", "tun2socks"):
            result[role + "_cycles"] = u["cycles"]["total"][role]
            for k in ("user", "kernel"):
                result[role + "_" + k + "_pct"] = sum(row[role + "_" + k + "_seconds"] for row in rows) * 100 / duration
        schedule = u.get("schedule", {})
        check(("scheduler_coverage" in item["checks"]) == bool(schedule), "missing scheduler result")
        result["schedule_valid"] = schedule.get("valid")
        result["schedule_lost"] = schedule.get("lost_events")
        observed = schedule.get("windows", [])
        if schedule.get("valid"):
            check(len(observed) == len(rows) and not schedule["lost_events"], "incomplete schedule")
        for i, row in enumerate(rows):
            point = observed[i] if schedule.get("valid") else {}
            if point:
                check(abs(point["ms"] - row["duration"] * 1000) < 100 and
                      abs((point["xray_ms"] + point["tun2socks_ms"]) / point["ms"] * 100 - point["cpu_pct"]) < .01,
                      "scheduler interval or sum mismatch")
            for key in ("xray_ms", "tun2socks_ms", "ms", "cpu_pct"):
                row["schedule_" + key] = point.get(key)
        result["schedule_peak"] = (max(w["cpu_pct"] for w in observed) if schedule.get("valid") else None)
        result["schedule_mean"] = (sum(w["xray_ms"] + w["tun2socks_ms"] for w in observed) * 100 /
                                   sum(w["ms"] for w in observed) if schedule.get("valid") else None)
        yield result, rows


def write(path, rows):
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 7) if isinstance(v, float) else v for k, v in row.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("inputs", nargs="+", help="Run number, runner year and ab-results.json separated by commas")
    args = parser.parse_args()
    results, windows = [], []
    for arg in args.inputs:
        run, runner, file = arg.split(",", 2)
        for result, rows in parse(Path(file), int(run), int(runner)):
            results.append(result)
            windows.extend(rows)
    args.out.mkdir(exist_ok=True, parents=True)
    write(args.out / "windows-udp.csv", results)
    write(args.out / "windows-intervals.csv", windows)
    if len(results) != 8 * len(args.inputs) or not all(r["passed"] for r in results):
        raise SystemExit("One or more checks failed. See windows-udp.csv.")


if __name__ == "__main__":
    main()
