"""Audit local Android VPN UDP receipts. Retain failed trials and their original metrics."""
import argparse
import csv
import json
from pathlib import Path
import re

from build import CANDIDATE_HASH, NATIVE, QUEUE_HASH

ROLES = ("tun", "client", "server")
DIAGNOSTIC = ("pause", "guard", "readback", "tuned")
WITH_COUNTERS = (*DIAGNOSTIC, "candidate")
PRESSURE_MODES = ("burst", "buffer", "paced", "both", "steady", "narrow")
SIZE = 1280
RATE = 4096
NS = 10**9


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def counter(value):
    return type(value) is int and value >= 0


def pressure(r, trial):
    p = r.get("pressure")
    if p is None:
        return
    mode = p["mode"]
    check(r["arm"] == "candidate" and mode in PRESSURE_MODES, "unexpected pressure arm")
    request = 262144 if mode in ("buffer", "both", "steady") else 8192 if mode == "narrow" else 0
    paced = mode in ("paced", "both", "steady")
    check(p["server_request"] == request and p["paced"] is paced and p["server_readback"] is None,
          "server configuration or unsupported readback claim")
    check(counter(p["standalone_before"]) and p["standalone_before"] > 0 and
          p["standalone_after"] == (2*request if request else p["standalone_before"]),
          "independent socket control failed")
    planned = p["planned_pause_ms"]
    check(counter(planned) and counter(p["pause_ns"]) and
          ((planned == 0 and p["pause_ns"] == 0) if mode == "steady" else
           (planned in (45, 136) and planned*10**6 <= p["pause_ns"] <= (planned+20)*10**6)),
          "unexpected source pause")
    for role, expected in (("send", r["sent"]), ("sink", r["verified"])):
        meter = p[role]
        check(meter["total"] == expected and counter(meter["max10"]) and counter(meter["max100"]) and
              0 < meter["max10"] <= meter["max100"] <= expected, "incomplete rolling observations")
        for ms in (10, 100):
            trial[f"{role}_max_{ms}ms"] = meter["max" + str(ms)]
    trial.update(pressure=mode, server_request=request, standalone_before=p["standalone_before"],
                 standalone_after=p["standalone_after"], planned_pause_ms=planned,
                 source_pause_ms=p["pause_ns"]/1e6,
                 paced=paced, by_deadline=max(r["end_ns"], r["last_ns"]) <= r["start_ns"] + r["seconds"]*NS)
    trial["passed"] = trial["passed"] and trial["by_deadline"]


def audit(name, r):
    seconds = r["seconds"]
    check(type(seconds) is int and seconds % 5 == 0 and 5 <= seconds <= 3600, "duration")
    check(r["arm"] in ("stock", "patched", *WITH_COUNTERS) and r["qualified"] is True and
          r["xray_ws"] is True and r["workerAlive"] is True, "path or liveness")
    check(re.fullmatch(r"[a-f0-9]{64}", r["apk_sha256"]), "APK identity")
    if r["arm"] == "candidate":
        check(r.get("worker_sha256") == CANDIDATE_HASH, "clean worker digest")
    if r["arm"] not in DIAGNOSTIC:
        check("capacity" not in r, "unexpected instrumented receiver")
    check(all(counter(r[k]) for k in ("planned", "sent", "verified", "missing", "firstMissing", "bad",
                                      "reordered", "duplicates", "max_gap_ns", "send_gap_ns",
                                      "start_ns", "end_ns", "last_ns", "sink_capacity")), "summary counters")
    rows = r["samples"]
    hz, page = r["ticks_hz"], r["page_bytes"]
    check(type(hz) is int and hz > 0 and page in (4096, 16384), "units")
    check(len(rows) >= seconds + 2 and rows[0]["verified_bytes"] == 0 and
          rows[-1]["verified_bytes"] == r["verified"] * SIZE, "missing samples or drain")
    check(0 <= r["start_ns"] - rows[0]["ns"] < NS / 5 and
          r["start_ns"] < r["last_ns"] <= rows[-1]["ns"] and
          r["start_ns"] < r["end_ns"] <= rows[-1]["ns"], "clock")
    for row in rows:
        check(all(counter(row[k]) for k in ("ns", "read_ns", "verified_bytes")) and
              all(counter(row[role][k]) for role in ROLES for k in ("ticks", "rss_pages")), "sample counters")
    for a, b in zip(rows, rows[1:]):
        check(b["ns"] > a["ns"] and b["verified_bytes"] >= a["verified_bytes"] and
              b["verified_bytes"] % SIZE == 0, "sample order")
        for role in ROLES:
            check(b[role]["ticks"] >= a[role]["ticks"] >= 0 and
                  b[role]["rss_pages"] > 0 and a[role]["rss_pages"] > 0, "worker counters")
    check(r["planned"] == seconds * RATE and r["planned"] >= r["sent"] >= r["verified"] >= 0 and
          r["missing"] == r["sent"] - r["verified"] and 0 <= r["firstMissing"] <= r["sent"], "ID balance")
    check(r["missing"] > 0 or r["firstMissing"] == r["sent"], "inconsistent missing ID")
    common = dict(trial=name, arm=r["arm"])
    intervals = []
    for step in (1, 5):
        for i in range(0, seconds, step):
            a, b = rows[i], rows[i+step]
            elapsed = (b["ns"] - a["ns"]) / NS
            line = dict(common, step_s=step, end_s=i+step, elapsed_s=elapsed, elapsed_ns=b["ns"] - a["ns"],
                        read_ns=b["read_ns"],
                        verified=(b["verified_bytes"] - a["verified_bytes"]) // SIZE)
            line["sent"] = b["sent"] - a["sent"] if "sent" in b and "sent" in a else None
            line["max_send_gap_so_far_ns"] = b.get("send_gap_ns")
            line["max_gap_so_far_ns"] = b.get("max_gap_ns")
            for role in ROLES:
                delta = b[role]["ticks"] - a[role]["ticks"]
                line[role + "_ticks"] = delta
                line[role + "_pct"] = delta * 100 / (hz * elapsed)
                line[role + "_rss_mib"] = b[role]["rss_pages"] * page / 2**20
            line["cpu_pct"] = line["tun_pct"] + line["client_pct"]
            line["rss_mib"] = line["tun_rss_mib"] + line["client_rss_mib"]
            line["ge50"] = int(2 * NS * (line["tun_ticks"] + line["client_ticks"]) >= hz * line["elapsed_ns"])
            intervals.append(line)
    one = intervals[:seconds]
    first, last = rows[0], rows[seconds]
    duration = (last["ns"] - first["ns"]) / NS
    elapsed = max(seconds, (max(r["end_ns"], r["last_ns"]) - r["start_ns"]) / NS)
    trial = dict(common, seconds=seconds, ticks_hz=hz, verified=r["verified"], planned=r["planned"],
                 sent=r["sent"], missing=r["missing"], unsent=r["planned"] - r["sent"],
                 duplicates=r["duplicates"], bad=r["bad"], reordered=r["reordered"],
                 first_missing=r["firstMissing"] if r["missing"] else "",
                 received_mbps=r["verified"] * SIZE * 8 / elapsed / 1e6,
                 last_send_ms=(r["end_ns"] - r["start_ns"])/1e6,
                 last_verified_ms=(r["last_ns"] - r["start_ns"])/1e6,
                 max_gap_ms=r["max_gap_ns"]/1e6, max_send_gap_ms=r["send_gap_ns"]/1e6,
                 cpu_elapsed_s=duration, cpu_windows=seconds, after_last_sample=r["verified"]-last["verified_bytes"]//SIZE,
                 max_read_ms=max(x["read_ns"] for x in rows) / 1e6, sink_capacity=r["sink_capacity"])
    for role in ROLES:
        trial[role + "_mean_pct"] = (last[role]["ticks"] - first[role]["ticks"]) * 100 / (hz * duration)
        trial[role + "_peak_pct"] = max(x[role+"_pct"] for x in one)
        trial[role + "_start_rss_mib"] = first[role]["rss_pages"] * page / 2**20
        trial[role + "_end_rss_mib"] = last[role]["rss_pages"] * page / 2**20
        trial[role + "_peak_rss_mib"] = max(x[role]["rss_pages"] for x in rows) * page / 2**20
    trial["mean_pct"] = trial["tun_mean_pct"] + trial["client_mean_pct"]
    trial["peak_1s_pct"] = max(x["cpu_pct"] for x in one)
    trial["peak_5s_pct"] = max(x["cpu_pct"] for x in intervals[seconds:])
    trial["ge50_1s"] = sum(line["ge50"] for line in one)
    trial["ge50_5s"] = sum(line["ge50"] for line in intervals[seconds:])
    for bound in ("start", "end"):
        trial[bound + "_rss_mib"] = sum(trial[k + "_" + bound + "_rss_mib"] for k in ("tun", "client"))
    trial["peak_rss_mib"] = max(sum(x[k]["rss_pages"] for k in ("tun", "client")) for x in rows)*page/2**20
    # Keep all native tick growth in the drain visible, even for an incomplete final group.
    tail = sum(rows[-1][k]["ticks"] - last[k]["ticks"] for k in ("tun", "client"))
    trial["drain_ticks"] = tail
    trial["last_1s_with_drain_pct"] = one[-1]["cpu_pct"] + 100 * tail / (hz * one[-1]["elapsed_s"])
    trial["complete"] = (all(.8 <= x["elapsed_s"] <= 1.2 and x["verified"] > 0 for x in one)
                         and all(x["tun_pct"] > 0 and x["client_pct"] > 0 for x in intervals[seconds:])
                         and abs(duration - seconds) < .2)
    trial["passed"] = (trial["complete"] and trial["received_mbps"] >= 41.93 and r["planned"] == r["verified"]
                       and not (r["duplicates"] or r["bad"] or r["reordered"]) and r["highest"] == r["planned"]-1
                       and trial["ge50_1s"] == trial["ge50_5s"] == 0
                       and 2 * NS * (tail + one[-1]["tun_ticks"] + one[-1]["client_ticks"]) < hz * one[-1]["elapsed_ns"]
                       and trial["max_gap_ms"] < 1000)
    cap = r.get("capacity", {})
    trial.update(buffer_before=cap.get("before"), buffer_after=cap.get("after"),
                 trigger_us=cap.get("window_us"), induced_pause_us=cap.get("pause_us"))
    if r["arm"] in DIAGNOSTIC:
        check(cap["mode"] == r["arm"] and 0 <= cap["window_us"] <= 100000 and cap["before"] > 0,
              "controlled observation missing")
        if r["arm"] in ("tuned", "guard"):
            check(cap["before"] < cap["after"] == 524288, "buffer promotion unconfirmed")
        else:
            check(cap["before"] == cap["after"], "unexpected control change")
        if r["arm"] in ("pause", "guard"):
            check(40000 <= cap["pause_us"] <= 60000, "pause not controlled")
        else:
            check(cap["pause_us"] == 0, "unexpected pause")
    trial["apk_sha256"] = r["apk_sha256"]
    if r["arm"] in DIAGNOSTIC:
        trial["tun_sha256"] = QUEUE_HASH
    elif r["arm"] == "candidate":
        trial["tun_sha256"] = r["worker_sha256"]
    else:
        trial["tun_sha256"] = NATIVE["lib" + r["arm"] + ".so"]
    trial["xray_sha256"] = NATIVE["libxray.so"]
    pressure(r, trial)
    return trial, intervals


def diagnostic(path, row):
    trace = path.with_name(path.stem + "-drops.jsonl")
    if not trace.exists():
        check(row["arm"] not in WITH_COUNTERS, "missing socket counters")
        return []
    roles = ("origin", "server", "client", "tun", "sink")
    snapshots = []
    for line in trace.read_text().splitlines():
        raw = json.loads(line)
        check(all(type(raw.get(k)) is int and raw[k] >= 0 for k in ("InErrors", "RcvbufErrors")),
              "invalid device-wide UDP counters")
        drops = raw.get("drops", {})
        check(set(drops).issubset(roles) and all(type(n) is int and n >= 0 for n in drops.values()),
              "invalid per-socket drops")
        item = dict(trial=path.stem, stage=raw["stage"], guest_in_errors=raw["InErrors"],
                    guest_rcvbuf_errors=raw["RcvbufErrors"])
        item.update({role+"_drops": drops.get(role) for role in roles})
        item["socket_drop_total"] = sum(drops.values()) if len(drops) == len(roles) else None
        snapshots.append(item)
    if row["arm"] in WITH_COUNTERS:
        check(len(snapshots) >= 3 and snapshots[0]["stage"] == "before" and snapshots[-1]["stage"] == "after",
              "missing before/after UDP counters")
        live = [s for s in snapshots if s["socket_drop_total"] is not None]
        check(live, "no complete socket observation")
        for a, b in zip(live, live[1:]):
            check(all(a[k+"_drops"] <= b[k+"_drops"] for k in roles), "socket counter reset")
        for a, b in zip(snapshots, snapshots[1:]):
            check(a["guest_in_errors"] <= b["guest_in_errors"] and
                  a["guest_rcvbuf_errors"] <= b["guest_rcvbuf_errors"], "kernel counter reset")
    return snapshots


def annotate_drops(row, snapshots):
    complete = bool(snapshots and snapshots[0]["stage"] == "before" and snapshots[-1]["stage"] == "after")
    live = [s for s in snapshots if s["socket_drop_total"] is not None]
    row["socket_samples"] = len(live)
    row["last_live_socket_drops"] = live[-1]["socket_drop_total"] if live else None
    for key in ("guest_in_errors", "guest_rcvbuf_errors"):
        row[key + "_delta"] = snapshots[-1][key] - snapshots[0][key] if complete else None
    # Guest-wide errors may be unrelated to this package. Only its own sockets
    # can fail an otherwise complete trial by this additional check.
    if any(s["socket_drop_total"] for s in live):
        row["passed"] = False


def write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 6) if isinstance(v, float) else v for k,v in row.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("receipts", nargs="+", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    trials, intervals, drops = [], [], []
    seen = set()
    for path in args.receipts:
        receipt = json.loads(path.read_text(encoding="utf-8"))
        result, windows = audit(path.stem, receipt)
        check(not trials or ("pressure" in trials[0]) == ("pressure" in result),
              "report pressure experiments separately from regular trials")
        identity = (receipt["start_ns"], receipt["end_ns"])
        check(identity not in seen and all(t["trial"] != path.stem for t in trials), "duplicate trial")
        seen.add(identity)
        progress = path.with_name(path.stem + "-progress.jsonl")
        if progress.exists():
            check(receipt["samples"] == [json.loads(s) for s in progress.read_text().splitlines()],
                  "checkpoint mismatch")
        if result["arm"] in WITH_COUNTERS:
            check(progress.exists() and path.with_name(path.stem + "-drops.jsonl").exists(),
                  "missing instrumented trial data")
        observations = diagnostic(path, result)
        annotate_drops(result, observations)
        drops.extend(observations)
        intervals.extend(windows)
        trials.append(result)
        print(path.stem, "passed" if result["passed"] else "failed",
              result["verified"], "loss", result["missing"], "Mbit/s", round(result["received_mbps"], 5),
              "CPU", *[round(result[k], 3) for k in ("tun_mean_pct","client_mean_pct","mean_pct","peak_1s_pct","peak_5s_pct")],
              "RSS", round(result["peak_rss_mib"], 2))
    prefix = "android-udp-pressure" if "pressure" in trials[0] else "android-udp"
    write(args.out / f"{prefix}-trials.csv", trials)
    write(args.out / f"{prefix}-windows.csv", intervals)
    if drops:
        write(args.out / f"{prefix}-drops.csv", drops)
    if not all(row["passed"] for row in trials):
        raise SystemExit("Failed UDP trials retained in evidence")


if __name__ == "__main__":
    main()
