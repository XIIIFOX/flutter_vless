#!/usr/bin/env python3
"""Validate fresh WS receipts and export numeric measurements, never guest identifiers."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
from statistics import median

ROLES = ("tun", "client", "server")
ARMS = ("published", "stock", "patched")
BLOCK_BYTES = 65536
BULK_BYTES = 4800 * BLOCK_BYTES


def require(condition, label):
    if not condition:
        raise ValueError(f"Invalid WS receipt: {label}")


def integer(value, minimum=0):
    require(type(value) is int and value >= minimum, "integer counter")
    return value


def churn(rows, count, trial):
    require(len(rows) == count * 200, "attempt count")
    results = []
    previous_ports = set()
    for wave in range(count):
        ports, totals = {}, Counter()
        completed, arrived, eof = [], [], []
        for index in range(200):
            number = wave * 200 + index
            row = rows[number]
            require(row["id"] == number, "attempt order")
            port = integer(row["port"], 1)
            require(port <= 65535 and port not in previous_ports, "port reused across waves")
            repeat = port in ports
            require(repeat == (100 <= index < 120), "repeat schedule")
            if repeat:
                require(ports[port] == index - 100, "repeat identity")
            ports[port] = index
            totals["late_max_ms"] = max(totals["late_max_ms"], integer(row["late_ms"]))
            success = row.get("verified") is True
            if success:
                require("failure" not in row and "error" not in row, "conflicting verdict")
                totals["repeat_ok" if repeat else "fresh_ok"] += 1
                totals["connect_max_ms"] = max(totals["connect_max_ms"], integer(row["connect_ms"]))
                completed.append(integer(row["total_ms"]))
                require(row["connect_ms"] <= completed[-1], "connect time")
                require(("payload_ms" in row) == ("wait_eof_ms" in row), "payload/EOF pair")
                if "payload_ms" in row:
                    arrived.append(integer(row["payload_ms"]))
                    eof.append(integer(row["wait_eof_ms"]))
                    require(arrived[-1] >= row["connect_ms"], "payload before connect")
                    require(arrived[-1] + eof[-1] <= completed[-1], "payload/EOF timestamps")
            else:
                require(row.get("failure") in ("bind", "connect", "exchange"), "failure stage")
                timeout = row["failure"] == "connect" and row["error"] == "SocketTimeoutException"
                totals["connect_timeouts" if timeout else "other_errors"] += 1
                totals["longest_failure_ms"] = max(totals["longest_failure_ms"], integer(row["total_ms"]))
        previous_ports.update(ports)
        require(not arrived or len(arrived) == len(completed), "partial payload timestamps")
        results.append(dict(trial=trial, wave=wave + 1, fresh=180, fresh_ok=totals["fresh_ok"],
                            repeated=20, repeat_ok=totals["repeat_ok"],
                            connect_timeouts=totals["connect_timeouts"], other_errors=totals["other_errors"],
                            max_failed_ms=totals["longest_failure_ms"], max_good_connect_ms=totals["connect_max_ms"],
                            max_late_ms=totals["late_max_ms"],
                            median_total_ms=median(completed) if completed else "",
                            timed=len(arrived), median_payload_ms=median(arrived) if arrived else "",
                            max_payload_ms=max(arrived) if arrived else "",
                            median_wait_eof_ms=median(eof) if eof else ""))
    return results


def analyze(data, trial):
    arm = data["arm"]
    require(arm in ARMS and data["xray_ws"] is True, "arm or transport")
    bulk = "verifiedBytes" in data
    hz = integer(data["ticks_hz"], 1)
    page = integer(data["page_bytes"], 1)
    require(data["workerAlive"] is True, "worker exited")
    records = data["samples"]
    require(len(records) >= 2 and records[0]["verified_bytes"] == 0, "missing start")
    for row in records:
        integer(row["ns"])
        require(integer(row["verified_bytes"]) % (BLOCK_BYTES if bulk else 16) == 0, "partial block")
        for role in ROLES:
            integer(row[role]["ticks"])
            integer(row[role]["rss_pages"], 1)
    summary = dict(trial=trial, arm=arm, bulk=int(bulk), ticks_hz=hz, page_bytes=page,
                   replies=integer(data["replies"]), peer_errors=integer(data["peerErrors"]))
    waves = []
    if bulk:
        verified = integer(data["verifiedBytes"])
        require(not data["rows"] and verified == BULK_BYTES, "incomplete bulk")
        start, end = integer(data["start_ms"]), integer(data["end_ms"])
        duration = integer(end - start, 1)
        require(integer(data["throughEOF_ms"]) >= duration, "EOF time")
        require(records[0]["ns"] // 1_000_000 <= start and
                records[-1]["ns"] // 1_000_000 >= start + data["throughEOF_ms"], "bulk coverage")
        summary.update(fresh=0, fresh_ok=0, repeated=0, repeat_ok=0, connect_timeouts=0, other_errors=0,
                       transfer_ms=duration, eof_ms=data["throughEOF_ms"], max_gap_ms=integer(data["maxGap_ms"]),
                       mbps=round(verified * 8 / duration / 1000, 5))
    else:
        waves = churn(data["rows"], 1 if arm == "published" else 6, trial)
        for key in ("fresh", "fresh_ok", "repeated", "repeat_ok", "connect_timeouts", "other_errors"):
            summary[key] = sum(row[key] for row in waves)
        verified = (summary["fresh_ok"] + summary["repeat_ok"]) * 16
        summary.update(transfer_ms=0, eof_ms=0, max_gap_ms=0, mbps=0)
    require(verified == records[-1]["verified_bytes"], "delivery cross-check")
    summary.update(verified_bytes=verified, max_read_us=round(max(integer(r["read_ns"]) for r in records) / 1000))
    windows = []
    over50 = 0
    for index, row in enumerate(records):
        if not index:
            continue
        previous = records[index - 1]
        delta = integer(row["ns"] - previous["ns"], 1)
        delivered = integer(row["verified_bytes"] - previous["verified_bytes"])
        window = dict(trial=trial, sample=index, elapsed_us=round((row["ns"] - records[0]["ns"]) / 1000),
                      interval_us=round(delta / 1000), read_us=round(integer(row["read_ns"]) / 1000),
                      verified_bytes=delivered, full_second=int(900_000_000 <= delta <= 1_100_000_000))
        for role in ROLES:
            ticks = integer(row[role]["ticks"] - previous[role]["ticks"])
            window[role + "_ticks"] = ticks
            window[role + "_rss_kib"] = integer(row[role]["rss_pages"], 1) * page // 1024
        window["vpn_ticks"] = window["tun_ticks"] + window["client_ticks"]
        window["vpn_rss_kib"] = window["tun_rss_kib"] + window["client_rss_kib"]
        if window["full_second"] and window["vpn_ticks"] * 2_000_000_000 >= hz * delta:
            over50 += 1
        for role in (*ROLES, "vpn"):
            window[role + "_cpu_pct"] = round(window[role + "_ticks"] * 100e9 / hz / delta, 4)
        windows.append(window)
    elapsed = integer(records[-1]["ns"] - records[0]["ns"], 1)
    full = [row for row in windows if row["full_second"]]
    require(full, "missing one-second windows")
    # Keep the one-second closing interval in the wall mean. For the requested
    # 60-second comparison use the nearest actual read, without interpolating
    # ticks. Retain the exact duration and bytes covered by that read.
    prefix = min(range(1, len(records)),
                 key=lambda i: abs(records[i]["ns"] - records[0]["ns"] - 60_000_000_000)) if bulk else 0
    span = records[prefix]["ns"] - records[0]["ns"]
    summary.update(sample_ms=round(elapsed / 1e6, 3), windows=len(windows), full_seconds=len(full),
                   over50=over50,
                   prefix_ms=round(span / 1e6, 3) if bulk else "",
                   prefix_bytes=records[prefix]["verified_bytes"] if bulk else "")
    for role in (*ROLES, "vpn"):
        total = sum(row[role + "_ticks"] for row in windows)
        prefix_ticks = sum(row[role + "_ticks"] for row in windows[:prefix])
        summary[role + "_prefix_pct"] = round(prefix_ticks * 100e9 / hz / span, 4) if bulk else ""
        summary[role + "_cpu_pct"] = round(total * 100e9 / hz / elapsed, 4)
        summary[role + "_peak_1s_pct"] = max(row[role + "_cpu_pct"] for row in full)
        roles = ("tun", "client") if role == "vpn" else (role,)
        rss = [sum(r[k]["rss_pages"] * page // 1024 for k in roles) for r in records]
        summary[role + "_rss_start_kib"] = rss[0]
        summary[role + "_rss_peak_kib"] = max(rss)
        summary[role + "_rss_end_kib"] = rss[-1]
    return summary, windows, waves


def candidate_checks(summary, windows):
    """Keep delivery and CPU failures visible even when the controls fail by design."""
    require(not summary["peer_errors"], "peer error")
    require(not summary["connect_timeouts"] and not summary["other_errors"], "failed exchange")
    expected = 1 if summary["bulk"] else summary["fresh"] + summary["repeated"]
    require(summary["replies"] == expected, "peer reply count")
    require(all(w["full_second"] for w in windows[:-1]) and windows[-1]["interval_us"] <= 1_100_000,
            "CPU sampling gap")
    require(summary["over50"] == 0, "CPU at or above 50%")
    if not summary["bulk"]:
        # 200 attempts per wave, at 10/s, from t=0 through t=19.9.
        require(summary["sample_ms"] >= expected // 200 * 19_900, "churn interval too short")
    if summary["bulk"]:
        require(summary["mbps"] >= 41.93, "throughput")
        require(summary["max_gap_ms"] < 1000, "stalled delivery")
        require(59_000 <= summary["prefix_ms"] <= 61_000, "60-second coverage")
        require(all(w["verified_bytes"] for w in windows if w["elapsed_us"] <= 60_000_000),
                "no progress during transfer")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-patched", action="store_true",
                        help="After export, require successful patched churn and bulk trials.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("receipts", type=Path, nargs="+")
    args = parser.parse_args()
    outputs = {"trials": [], "windows": [], "waves": []}
    checks = []
    observed = set()
    for number, path in enumerate(args.receipts, start=1):
        data = json.loads(path.read_text())
        summary, windows, waves = analyze(data, number)
        identity = (data["samples"][0]["ns"], data["samples"][-1]["ns"])
        require(identity not in observed, "duplicate trial")
        observed.add(identity)
        if args.check_patched and summary["arm"] == "patched":
            checks.append((summary, windows))
        outputs["trials"].append(summary)
        outputs["windows"].extend(windows)
        outputs["waves"].extend(waves)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in outputs.items():
        if rows:
            with (args.out / f"android-ws-{name}.csv").open("x", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
    if args.check_patched:
        require({summary["bulk"] for summary, _ in checks} == {0, 1}, "candidate workload missing")
        for summary, windows in checks:
            candidate_checks(summary, windows)


if __name__ == "__main__":
    main()
