"""Export sanitized sustained UDP tables, preserving all failed gates and tail packets."""
import argparse
import json
import math
from pathlib import Path
import statistics

from report_udp_origin import check, write
import runtime_udp_schedule as schedule
import runtime_udp_sustained as load
import runtime_udp_worker_ab as ab

MIB = 1024 ** 2
ROLES = ("xray", "tun2socks")


def totals(sample):
    result = {}
    for field in ("rss_bytes", "private_bytes", "handles", "threads"):
        total = sum(sample["processes"][role][field] for role in ROLES)
        if field.endswith("_bytes"):
            result[field[:-6] + "_mib"] = total / MIB
        else:
            result[field] = total
    return result


def near_wave(a, b, waves):
    return next((i for i, w in enumerate(waves, 1)
                 if w["started_s"] < b and w["ended_s"] > a), 0)


def tables(data, run, runner):
    u = data["udp"]
    concurrent = data["concurrent"]
    seconds = data["load_minutes"] * 60
    check(seconds in load.WAVES and data["arm"] == "B" and concurrent["transport"] == load.TCP, "unexpected profile")
    check(ab.PINNED.items() <= data["hashes"].items(), "input hash")
    check(data["gomaxprocs"]["expected"] == "1" and data["gomaxprocs"]["inherited"], "Go settings")
    check(data["cleanup"] == dict(policy_filters=0, workers_remaining=[], capture_routes_and_addresses_clear=True),
          "teardown")
    outer = data["origin_socket"]
    if data.get("portable"):
        import runtime_udp_portable
        check(seconds == 180 and data["portable"]["tests"] == list(runtime_udp_portable.TESTS) and
              data["portable"]["runtime_socket_readback"] is False, "unverified portable worker")
    else:
        buf = data["receive_buffer"]
        check(buf["status"] == "ok" and 0 < buf["before"] < buf["after"] == buf["requested"] == 524288
              and buf["burst"] == 32 and buf["family"] == int(data["transport"][-1]), "tun2socks admission")
    check(outer["requested"] == 524288 and outer["before"] and outer["after"] and
          outer["xray_readback"] is None, "Xray witness")
    check(u["sent"] + u["unsent"] == u["planned"] == 4096 * seconds and
          u["verified"] + u["missing"] == u["sent"] and
          u["verified"] * 1280 == data["payload_bytes"], "UDP volume")
    check(u["timeline"]["missing_ids"] == u["missing"] == u["origin"]["before_counter_missing"] +
          u["origin"]["after_counter_missing"], "Xray counter balance")
    check(math.isclose(u["received_mbps"], data["payload_bytes"] * 8 / 1e6 / u["measured_s"]), "goodput")
    samples, raw = data["samples"]["udp"], u["windows"]
    check(len(raw) == len(samples) - 1 == seconds // 5, "process coverage")
    check(all(len({s["processes"][role]["pid"] for s in samples}) == 1 for role in ROLES), "restart")
    check(sum(w["verified"] for w in raw) == u["cycles"]["sampled_packets"] <= u["verified"], "sampled packets")
    scheduled = u["schedule"]
    valid = schedule.validate(scheduled, seconds=seconds)
    check(valid == u["checks"]["scheduler_coverage"], "scheduler disagreement")
    check(data["passed"] == all(u["checks"].values()), "original decision")
    checks = dict(u["checks"])
    check(load.assess(data, seconds) == data["passed"] and checks == u["checks"], "recomputed gates")
    common = dict(run=run, runner=runner, ip=data["transport"], duration_s=seconds,
                  worker="portable" if data.get("portable") else "instrumented")
    windows = []
    for i, (a, b, w) in enumerate(zip(samples, samples[1:], raw)):
        dt = b["seconds"] - a["seconds"]
        check(math.isclose(dt, w["seconds"]) and dt > 0, "window time")
        check(w["verified"]*1280 == b["payload_bytes"] - a["payload_bytes"], "sampled delivery")
        row = dict(common, start_s=a["seconds"], end_s=b["seconds"], seconds=dt,
                   wave=near_wave(a["seconds"], b["seconds"], concurrent["waves"]),
                   sent=w["sent"], verified=w["verified"], mbps=w["verified"]*1280*8/1e6/dt,
                   process_cpu_pct=w["cpu_pct"], process_coverage=w["cpu_covered"], **totals(b))
        e = scheduled["windows"][i] if valid else {}
        row.update(schedule_ms=e.get("ms"), schedule_cpu_pct=e.get("cpu_pct"))
        for role in ROLES:
            worker = w["workers"][role]
            row[role + "_cpu_pct"] = worker["cpu_seconds"] * 100 / dt
            row[role + "_sched_pct"] = e[role + "_ms"]*100/e["ms"] if valid else None
            row[role + "_cycles"] = worker["cycles"]
            row[role + "_zero_ticks"] = worker["zero_ticks_with_cycles"]
            row[role + "_rss_mib"] = b["processes"][role]["rss_bytes"] / MIB
            row[role + "_private_mib"] = b["processes"][role]["private_bytes"] / MIB
        windows.append(row)
    summary = dict(common, head=data["head"], tun_sha256=data["tun_sha256"], passed=data["passed"],
                   failures=" ".join(sorted(k for k, v in checks.items() if not v)))
    summary.update({k: u[k] for k in ("sent", "verified", "missing", "unsent", "duplicates", "reordered",
                   "bad", "received_mbps", "max_send_gap_ms", "max_verification_gap_ms", "first_in_group_p99_ms",
                   "mean_cpu_pct", "peak_cpu_pct")})
    summary.update(missing_before_counter=u["origin"]["before_counter_missing"],
                   missing_after_counter=u["origin"]["after_counter_missing"],
                   after_last_sample=u["verified"]-u["cycles"]["sampled_packets"],
                   raw_ge50=sum(w["cpu_pct"] >= 50 for w in raw),
                   etw_valid=valid, etw_reason=scheduled.get("reason"), etw_events_lost=scheduled.get("lost_events"))
    for name in ("mean", "peak", "ge50", "wave_peak", "steady_peak"):
        summary["etw_" + name] = None
    if valid:
        time_ms = sum(w["schedule_ms"] for w in windows)
        summary.update(etw_mean=sum(w["schedule_cpu_pct"]*w["schedule_ms"] for w in windows)/time_ms,
                       etw_peak=max(w["schedule_cpu_pct"] for w in windows),
                       etw_ge50=sum(w["schedule_cpu_pct"] >= 50 for w in windows))
        for name, during in (("wave", True), ("steady", False)):
            summary[f"etw_{name}_peak"] = max((w["schedule_cpu_pct"] for w in windows
                                                if bool(w["wave"]) == during), default=None)
    for field in ("rss_mib", "private_mib", "handles", "threads"):
        summary["initial_" + field] = totals(samples[0])[field]
        summary["warm_" + field] = statistics.median(w[field] for w in windows[12:24])
        summary["late_" + field] = statistics.median(w[field] for w in windows[-12:])
        summary["peak_" + field] = max(totals(s)[field] for s in samples)
        summary["idle_" + field] = totals(data["samples"]["post_load_idle"][-1])[field]
    go, waves = [], []
    for label, obs in ([("before", concurrent["before"])] + [("load", r) for r in concurrent["go"]]
                       + [("after", concurrent["after"]), ("idle", concurrent["idle"])]):
        row = dict(common, stage=label, offset=obs.get("offset"), seconds=obs.get("started_s"))
        for key in ("alloc", "sys", "totalalloc", "numgc", "pausetotalns", "liveobjects", "numgoroutine", "error"):
            row[key] = obs.get(key)
        go.append(row)
    for i, wave in enumerate(concurrent["waves"], 1):
        times = sorted(r["duration_ms"] for r in wave.get("flows", []))
        row = dict(common, wave=i)
        for key in ("offset", "started_s", "ended_s", "connections", "upload_bytes", "download_bytes",
                    "median_lifetime_ms", "start_lag_max_ms", "error"):
            row[key] = wave.get(key)
        row["p95_ms"] = times[math.ceil(.95 * len(times))-1] if times else None
        row["worst_ms"] = max(times, default=None)
        waves.append(row)
    return [summary], windows, go, waves


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("inputs", nargs="+", help="run:runner:receipt.json")
    args = parser.parse_args()
    outputs = [[], [], [], []]
    for spec in args.inputs:
        run, runner, path = spec.split(":", 2)
        check(run.isdecimal() and runner in ("windows-2022", "windows-2025"), "run identity")
        check(not any(r["run"] == run for r in outputs[0]), "duplicate run")
        for group, rows in zip(outputs, tables(json.loads(Path(path).read_bytes()), run, runner)):
            group.extend(rows)
    args.out.mkdir(exist_ok=True, parents=True)
    for kind, rows in zip(("sustained", "intervals", "go", "waves"), outputs):
        if rows:
            write(args.out / f"windows-{kind}.csv", rows)
    if not all(row["passed"] and row["duration_s"] == 3600 for row in outputs[0]):
        raise SystemExit("Measurements exported with failed gates or a pilot duration")


if __name__ == "__main__":
    main()
