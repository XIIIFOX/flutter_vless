"""Cross-check full UDP CPU windows against the second provider log.

Usage: python3 -B provider_windows.py iphone-udp.csv PRIVATE_ROOT OUTPUT.csv
Keep raw identifiers, file paths and absolute uptime out of the report.
"""
import argparse
import csv
import json
from pathlib import Path

from report_udp_cpu import require, summary, write


def crosscheck(trial, clocks, provider, start, end, rows):
    """Match boundaries without interpolation or pairing different intervals."""
    edges = [c for c in clocks if start <= c["uptime_ns"] / 1e9 <= end]
    require(rows and len(edges) == len(rows) + 1 and provider, "incomplete boundary list")
    require(all(b["uptime_ns"] > a["uptime_ns"] for a, b in zip(provider, provider[1:])),
            "unordered provider samples")
    paired = [min(provider, key=lambda p: abs(p["uptime_ns"] - c["uptime_ns"])) for c in edges]
    shifts = [(p["uptime_ns"] - c["uptime_ns"]) / 1e6 for c, p in zip(edges, paired)]
    # This additional diagnostic applies only to captures with co-sampled
    # clocks. Larger skews need an explicit investigation, never an estimate.
    require(max(map(abs, shifts)) <= 10, "provider boundary skew over 10 ms")
    result = []
    for i, (w, a, b) in enumerate(zip(rows, paired, paired[1:])):
        require(w["start_s"] == edges[i]["uptime_ns"] / 1e9 - start and
                w["end_s"] == edges[i+1]["uptime_ns"] / 1e9 - start, "unmatched CPU window")
        dt = (b["uptime_ns"] - a["uptime_ns"]) / 1e9
        require(dt > 0 and a["pid"] == b["pid"] and a["generation"] == b["generation"],
                "different provider or duplicate boundary")
        values = {k: b[k] - a[k] for k in ("cpu_us", "up_packets", "up_bytes", "down_packets", "down_bytes")}
        require(min(values.values()) >= 0, "provider counter regression")
        pct = values.pop("cpu_us") / (dt * 10000)
        result.append(dict(trial=trial, window=i+1, start_s=w["start_s"], end_s=w["end_s"],
                           shift_start_ms=shifts[i], shift_end_ms=shifts[i+1], provider_dt=dt,
                           cpu_pct=w["cpu"], provider_cpu_pct=pct, cpu_delta_pp=pct-w["cpu"],
                           go_pct=w["go"], hev_pct=w["hev"], missed=w["missed_at_edges"],
                           ready=a["ready"] == b["ready"] == 1, hev_running=a["hev_running"] == b["hev_running"] == 1,
                           footprint_mib=b["footprint_bytes"] / 1048576, **values))
    return result


def export(index, root, out):
    with index.open() as f:
        trials = [r["trial"] for r in csv.DictReader(f)]
    require(len(set(trials)) == len(trials) > 0, "invalid trial index")
    rows = []
    for name in trials:
        path = root / name
        _, windows = summary(path)  # checks the PID and generation against both receipts
        data = json.loads((path / "receipt.json").read_bytes())
        with (path / "provider.csv").open() as f:
            provider = [{k: int(v) for k, v in row.items()} for row in csv.DictReader(f)]
        rows.extend(crosscheck(name, data["goAfter"]["cpu"], provider,
                               data["transferStartedAt"], data["lastBodyAt"], windows))
    write(out, rows)
    print(len(trials), "trials,", len(rows), "paired CPU intervals")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("index", "root", "out"):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    export(args.index, args.root, args.out)
