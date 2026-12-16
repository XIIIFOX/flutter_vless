"""Reconcile published proxy routing and Wintun TCP controls outside the UDP index.

Input is a directory of RUN.json Actions receipts and RUN/ARTIFACT subdirectories
containing the selected JSON files and matching sibling ARTIFACT.zip archives.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
import zipfile


STRATEGIES = ("random", "roundRobin", "leastLoad", "leastPing")
TRANSPORTS = ("vless-websocket-tls", "vless-xhttp-h2-tls", "vless-raw-reality-vision")
RUNNERS = ("windows-2022", "windows-2025", "macos-26-intel", "macos-26")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def proxy(rows, runner, run, paced=False, conclusion="success"):
    present = {v["strategy"] for v in rows}
    aborted = [s for s in present if not any(w["strategy"]==s and w["phase"] in ("pass","slow") for w in rows)]
    if aborted:
        order = ("random","roundRobin","leastPing","leastLoad")
        require(paced and conclusion == "failure" and aborted == [rows[-1]["strategy"]]
                and present == set(order[:len(present)]) and aborted[0] == order[len(present)-1],
                "partial proxy matrix")
    else:
        require(present == set(STRATEGIES), "proxy matrix")
    require(runner in RUNNERS, "unknown proxy runner")
    for strategy in STRATEGIES:
        if strategy not in present:
            continue
        events = [v for v in rows if v["strategy"] == strategy]
        start, = [v for v in events if v["phase"] == "startup"]
        end = next((v for v in events if v["phase"] in ("pass","slow")),None)
        stop, = [v for v in events if v["phase"] == "stop"]
        recovery = [v for v in events if v["phase"] == "recovery"]
        require(len(recovery) == int(bool(end) and strategy in ("leastLoad", "leastPing")), "recovery evidence")
        require([v["phase"] for v in events] == ["startup"] + 6*["load"] +
                len(recovery)*["recovery"] + ([end["phase"]] if end else []) + ["stop"], "proxy phase order")
        prev, count, verified = 0, 0, 0
        group = []
        for w in (v for v in events if v["phase"] == "load"):
            t = w["end_s"]
            n = w["verified_bytes"]
            cpu = w["cpu_one_core"]*100
            require(prev == w["start_s"] < t and n > 0 and (w["completed_total"]-count)*2**20 == n
                    and 0 <= cpu < math.inf and w["memory_bytes"] > 0, "proxy interval")
            require(("target_bytes_per_second" in w) == paced, "unexpected proxy pacing")
            if paced:
                require(w["target_bytes_per_second"] == 5*2**20 and n == 50*2**20
                        and prev*1e6 < w["last_read_us"] <= round(t*1e6)
                        and 0 < w["max_gap_us"] < 1000000 and cpu < 50
                        and round(t*1e6)-w["last_read_us"] < 1000000, "proxy load gate")
            group.append(dict(run=run, runner=runner, strategy=strategy, start_s=prev, end_s=t,
                              cpu_pct=cpu, memory_mib=w["memory_bytes"]/2**20, verified_bytes=n,
                              mbit_s=n*8e-6/(t-prev), first_verified_ms=start["first_verified_ms"],
                              paced=paced, max_gap_ms=w["max_gap_us"]/1000 if paced else None,
                              last_read_s=w["last_read_us"]/1e6 if paced else None,
                              completed_total=w["completed_total"], stop_ms=stop["stop_ms"],
                              failover_ms=recovery[0]["failover_ms"] if recovery else None,
                              recovery_ms=recovery[0]["recovery_ms"] if recovery else None))
            prev, count, verified = t, w["completed_total"], verified+n
        rate_ok = verified*8e-6/prev >= (41.93 if paced else 12)
        require((end and verified == end["verified_bytes"] and ((rate_ok and end["phase"]=="pass")
                or (not rate_ok and paced and conclusion=="failure" and end["phase"]=="slow"))) or
                (not rate_ok and not end and strategy in aborted), "proxy volume")
        require(prev >= 60 or conclusion == "failure", "unreported short proxy run")
        for item in group:
            item.update(workflow=conclusion, duration_ok=prev >= 60, rate_ok=rate_ok,
                        completed=bool(end), matrix_size=len(present), strategy_s=prev,
                        strategy_mbit_s=verified*8e-6/prev)
        yield from group


def churn(d, run, sha, transport, runner):
    require(runner in RUNNERS[:2], "Windows runner")
    require(transport in TRANSPORTS and d["transport"] == transport and d["head"] == sha
            and d["passed"] is True and d["cleanup"] == {"policy_filters":0, "workers_remaining":[]},
            "Wintun run identity or cleanup")
    samples, waves = d["churn_samples"], d["churn_series"]
    require(len(waves) == 3 and samples[0]["phase"] == "baseline" and len(samples) == 22,
            "Wintun phases")
    before = samples[0]
    for i, series in enumerate(waves, 1):
        require(len(series["flows"]) == series["connections"] == 200 and
                series["upload_bytes"] == 200*5120 and series["download_bytes"] == 200*8192 and
                {v["id"] for v in series["flows"]} == {f"series-{i}-{n}" for n in range(200)},
                "Wintun TCP volume")
        lifetimes = [r["duration_ms"] for r in series["flows"]]
        lags = sorted(r["start_lag_ms"] for r in series["flows"])
        require(lags[189] < 250 and max(lags) == series["start_lag_max_ms"] < 750,
                "Wintun TCP cadence")
        require(min(lifetimes) > 0 and statistics.median(lifetimes) == series["median_lifetime_ms"],
                "Wintun lifetime")
        for j, phase in enumerate(("load-5","load-10","load-15","load-20","idle-5","idle-30","idle-60")):
            w = samples[1+7*(i-1)+j]
            elapsed = w["seconds"] - before["seconds"]
            require(elapsed > 0 and w["phase"] == f"series-{i}-{phase}", "Wintun timeline")
            parts, rss = {}, 0
            for role in ("xray","tun2socks"):
                old, cur = before["processes"][role], w["processes"][role]
                require(cur["pid"] == old["pid"] and cur["cpu_seconds"] >= old["cpu_seconds"]
                        and cur["rss_bytes"] > 0, "Wintun worker")
                parts[role] = (cur["cpu_seconds"]-old["cpu_seconds"])*100/elapsed
                rss += cur["rss_bytes"]
            yield dict(run=run, runner=runner, transport=transport, series=i, phase=phase,
                       tcp_phases=d.get("tcp_phases", False),
                       start_s=before["seconds"], end_s=w["seconds"], cpu_pct=sum(parts.values()),
                       xray_pct=parts["xray"], tun_pct=parts["tun2socks"], rss_mib=rss/2**20,
                       go_alloc_bytes=w["xray_go"]["alloc"], gc_count=w["xray_go"]["numgc"],
                       wave_connections=series["connections"], wave_median_ms=statistics.median(lifetimes),
                       wave_ge1s=sum(t >= 1000 for t in lifetimes),
                       wave_max_ms=max(lifetimes), wave_start_lag_max_ms=series["start_lag_max_ms"])
            before = w


def stages(d, run, runner):
    # Share all phase/receipt/clock checks with the concurrent UDP runs.
    sys.path.insert(0, str(Path(__file__).resolve().parent / "windows"))
    try:
        from report_udp_sustained import phase_rows
    finally:
        sys.path.pop(0)
    sample = dict(concurrent=dict(tcp_phases=d.get("tcp_phases"), waves=d["churn_series"]),
                  transport=d["transport"], passed=d["passed"])
    for row in phase_rows(sample, run, runner):
        row["transport"] = row.pop("udp")
        yield row


def export(folder, runs, dest):
    reports = {"tcp-controls": [], "proxy-controls": [], "tcp-control-phases": []}
    sources = []
    for run in runs:
        require(run.isdecimal() and run not in [str(r["id"]) for r in sources], "duplicate run")
        r = json.loads((folder/(run+".json")).read_bytes())
        require(str(r["id"]) == run and r["head_branch"] == "fr/macos-connected-progress-cpu"
                and r["status"] == "completed" and r["conclusion"] in ("success","failure"), "control workflow")
        sources.append(r)
        names = {ar["name"] for ar in r["artifacts"]}
        require(len(names) == len(r["artifacts"]) and names in (
            {"released-proxy-"+runner for runner in RUNNERS},
            {"windows-wintun-"+transport for transport in TRANSPORTS}), "incomplete control set")
        for ar in sorted(r["artifacts"], key=lambda a:a["name"]):
            name = ar["name"]
            path = folder / run / (name+".zip")
            require("sha256:"+hashlib.sha256(path.read_bytes()).hexdigest() == ar["digest"], "archive digest")
            with zipfile.ZipFile(path) as archive:
                def get(filename):
                    member, = [entry for entry in archive.infolist() if Path(entry.filename).name == filename]
                    require(member.file_size < 5000000, "unexpected JSON size")
                    return archive.read(member)
                if name.startswith("released-proxy-"):
                    meta = json.loads(get("proxy-runtime.json"))
                    require(meta["consumer"] == "b7ae98ffa8b56822d889fdfdb7728025785d29f5", "consumer mismatch")
                    rows = [json.loads(line) for line in get("results.jsonl").splitlines()]
                    runner = name[len("released-proxy-"):]
                    if runner.startswith("windows"):
                        require(meta["arch"] == "AMD64" and meta["binary_sha256"] == meta["core_sha256"]
                                == "09e0fdcbf410abb9a0707be8f8ccbbe280a16e1b68a9fae4ab8eba6a914d72b8",
                                "Windows runtime")
                    else:
                        require(meta["arch"] == ("arm64" if runner == "macos-26" else "x86_64")
                                and meta["static_library_sha256"] ==
                                "899a0e0ec3f406764d97d0d25d0c8dcbcf6e29bde156111a50c2dbee4ef877e4",
                                "macOS runtime")
                    paced = "paced_fixture" in meta
                    if paced:
                        require(meta["paced_fixture"] in {
                                "1726a81199b007767799cc6027c9d168d2002815e713470d4e173818c789038d",
                                "109149aa59d5e6e83fc33ac5a118e36ee6cfa462f1d35e134844b16d4593f70e",
                                "db67467ee2043ad2e60a8c071ce4caa9835fb1d6271fe28e6dc3185a49dbc8b9"},
                                "unexpected paced fixture")
                    reports["proxy-controls"].extend(proxy(rows, runner, run, paced, r["conclusion"]))
                else:
                    require(r["conclusion"] == "success", "failed transport workflow")
                    data = json.loads(get("soak-results.json"))
                    reports["tcp-controls"].extend(churn(data, run, r["head_sha"],
                                                          name[len("windows-wintun-"):], r["runner"]))
                    reports["tcp-control-phases"].extend(stages(data, run, r["runner"]))
    for name, rows in reports.items():
        if name == "tcp-control-phases" and not rows:
            require(not (dest/(name+".csv")).exists(), "stale transport phases")
            continue
        require(rows, "missing " + name)
        with (dest/(name+".csv")).open("w", newline="") as stream:
            writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k:round(v,6) if isinstance(v,float) else v for k,v in row.items()})
    (dest/"desktop-controls.json").write_text(json.dumps(sources, indent=2)+"\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("runs", nargs="+")
    args = cli.parse_args()
    export(args.folder, args.runs, args.out)
