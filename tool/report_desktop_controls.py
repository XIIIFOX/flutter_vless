"""Reconcile published proxy routing and Wintun TCP controls outside the UDP index.

Input is a directory of RUN.json Actions receipts and RUN/ARTIFACT subdirectories
containing the selected JSON files and matching sibling ARTIFACT.zip archives.
"""
import argparse
import csv
import hashlib
from itertools import groupby
import json
import math
from pathlib import Path
import re
import statistics
import sys
import zipfile


STRATEGIES = ("random", "roundRobin", "leastLoad", "leastPing")
# The fixture runs in this order. Keep the existing CSV presentation order.
PROXY_ORDER = ("random", "roundRobin", "leastPing", "leastLoad")
SLOW_FIXTURE = "1726a81199b007767799cc6027c9d168d2002815e713470d4e173818c789038d"
WINDOWS_CORE = "09e0fdcbf410abb9a0707be8f8ccbbe280a16e1b68a9fae4ab8eba6a914d72b8"
HEAP_STAGES = ("baseline", "natural_end", "after_gc_1", "after_gc_2")
TRANSPORTS = ("vless-websocket-tls", "vless-xhttp-h2-tls", "vless-raw-reality-vision")
RUNNERS = ("windows-2022", "windows-2025", "macos-26-intel", "macos-26")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def proxy(rows, runner, run, paced=False, conclusion="success"):
    present = tuple(name for name, _ in groupby(rows, key=lambda w: w["strategy"]))
    require(present and present == PROXY_ORDER[:len(present)], "proxy order")
    aborted = [s for s in present if not any(w["strategy"] == s and w["phase"] in ("pass", "slow")
                                            for w in rows)]
    # Older fixtures stopped on the first slow transfer, before route and
    # recovery checks. New fixtures explicitly record slow and continue.
    require((not aborted and present == PROXY_ORDER) or
            (paced and conclusion == "failure" and aborted == [present[-1]]
             and not any(w["phase"] == "slow" for w in rows)), "partial proxy matrix")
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
            require(prev == w["start_s"] < t < math.inf and n > 0 and (w["completed_total"]-count)*2**20 == n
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
        require((end and verified == end["verified_bytes"] and ((rate_ok and end["phase"] == "pass")
                or (not rate_ok and paced and conclusion == "failure" and end["phase"] == "slow"))) or
                (not rate_ok and not end and strategy in aborted), "proxy volume")
        require(prev >= 60 or conclusion == "failure", "unreported short proxy run")
        for item in group:
            item.update(workflow=conclusion, duration_ok=prev >= 60, rate_ok=rate_ok,
                        completed=bool(end), matrix_size=len(present), strategy_s=prev,
                        strategy_mbit_s=verified*8e-6/prev)
        yield from group


def incomplete_proxy(rows, runner, run):
    """Keep control events separate when no CPU interval can be substantiated."""
    strategy = rows[-1]["strategy"]
    events = [w for w in rows if w["strategy"] == strategy]
    start, stop = events[0], events[-1]
    count = len(events) - 2
    require(count in (0, 6) and [w["phase"] for w in events] == ["startup"] + count*["load"] + ["stop"]
            and all(type(x) is int and x >= 0 for x in
                    (start.get("ready_ms"), start.get("first_verified_ms"), stop.get("stop_ms")))
            and start["ready_ms"] <= start["first_verified_ms"], "incomplete proxy event sequence")
    return dict(run=run, runner=runner, strategy=strategy, workflow="failure", completed=False,
                load_windows=count, ready_ms=start["ready_ms"], first_verified_ms=start["first_verified_ms"],
                stop_ms=stop["stop_ms"], reason="below_rate_before_completion" if count else "no_load_windows")


def check_heap(profiles, failed):
    # A failed pprof invocation leaves a prefix of completed stages. The
    # next raw profile is saved before the external analyser is started.
    count = len(profiles)
    require((1 <= count < 4 if failed else count == 4) and
            set(profiles) == set(HEAP_STAGES[:count]), "XHTTP heap stages")
    for stage in HEAP_STAGES[:count]:
        p = profiles[stage]
        require(all(type(p.get(k)) is int and p[k] >= 0 for k in
                    ("HeapAlloc", "HeapInuse", "HeapIdle", "HeapReleased", "HeapObjects", "StackInuse", "NumGC"))
                and p["HeapAlloc"] > 0, "XHTTP heap counters")
    if not failed:
        require(profiles["after_gc_2"]["NumGC"] >= profiles["natural_end"]["NumGC"] + 2,
                "XHTTP forced GC")


def verify_profiler_timeout(get, profiles):
    check_heap(profiles, True)
    stage = HEAP_STAGES[len(profiles)]
    for name in HEAP_STAGES[:len(profiles)+1]:
        require(get(f"xray-{name}.pprof").startswith(b"\x1f\x8b"), "XHTTP heap file")
    trace = get("transport-console.log").decode("utf-8-sig", errors="replace")
    require("in capture_xray_heap" in trace and re.search(
        r"subprocess\.TimeoutExpired: Command .*?'go', 'tool', 'pprof', '-top'.*?xray-baseline\.pprof"
        rf".*?xray-{stage}\.pprof.*?timed out after 30(?:\.0+)? seconds", trace),
        "unconfirmed XHTTP profiler timeout")


def check_wave(series, number, phased, failed):
    """Reconstruct phase_result, including an aborted final wave."""
    flows = series["flows"]
    require(len(flows) == 200 and {v["id"] for v in flows} == {f"series-{number}-{i}" for i in range(200)},
            "Wintun TCP volume")
    complete = [f for f in flows if "error" not in f and (not phased or
                (f.get("origin_receipts") == 1 and "origin_write_ms" in f))]
    n = len(complete)
    require(series["connections"] == n and series["upload_bytes"] == n*5120 and
            series["download_bytes"] == n*8192, "Wintun TCP volume")
    lags = sorted(r["start_lag_ms"] for r in flows)
    require(all(math.isfinite(x) for x in lags) and max(lags) == series["start_lag_max_ms"],
            "Wintun TCP cadence")
    error = None
    if n < 200:
        error = next((f["error"] for f in flows if "error" in f), "ReceiptError")
    elif lags[189] >= 250 or max(lags) >= 750:
        error = "CadenceError"
    require(failed == ("error" in series) == (error is not None) and series.get("error") == error,
            "Wintun TCP failure")
    durations = [f["duration_ms"] for f in flows]
    median = statistics.median(f["duration_ms"] for f in complete) if complete else None
    require(all(0 < t < math.inf for t in durations) and series["median_lifetime_ms"] == median,
            "Wintun lifetime")
    return durations


def churn(d, run, sha, transport, runner, peer=None, failed=False):
    require(runner in RUNNERS[:2], "Windows runner")
    require(transport in TRANSPORTS and d["transport"] == transport and d["head"] == sha,
            "Wintun run identity")
    samples, waves = d["churn_samples"], d["churn_series"]
    wave_failed = failed and bool(waves) and "error" in waves[-1]
    # measure() stores the full failing wave, then raises BEFORE adding
    # its bytes to the cumulative total or collecting any idle samples.
    require(1 <= len(waves) <= 3 and (wave_failed or len(waves) == 3) and
            len(samples) == 1 + 7*len(waves) - (3 if wave_failed else 0) and
            samples[0]["phase"] == "baseline", "Wintun phases")
    require("client_uplink_only_s" not in d and
            d.get("payload_bytes") == (len(waves) - int(wave_failed))*200*8192 and
            d.get("load_minutes") == 3 and d.get("transfers_per_second") == 5 and
            d.get("planned_worker_stalls") is False, "Wintun test settings")
    if failed:
        require(d["passed"] is False and (wave_failed or transport == "vless-xhttp-h2-tls")
                and d.get("tcp_phases") is True
                and "cleanup" not in d and "tunnel_downlink_bytes" not in d and "tunnel_uplink_bytes" not in d,
                "unexpected failed transport")
    else:
        require(d["passed"] is True and d.get("cleanup") == {"policy_filters":0, "workers_remaining":[]} and
                d.get("tunnel_downlink_bytes", 0) >= d["payload_bytes"] and d.get("tunnel_uplink_bytes", 0) >= 600*5120,
                "Wintun cleanup or traffic counters")
    if transport == "vless-xhttp-h2-tls":
        check_heap(d.get("xray_heap_profiles", {}), failed)
        if wave_failed:
            require(set(d["xray_heap_profiles"]) == {"baseline"}, "heap stage after failed TCP wave")
    if peer is not None:
        control = d.get("tcp_peer_control")
        require(type(peer) is int and peer in (1, 2) and type(d.get("peer_uplink_only_s")) is int
                and d["peer_uplink_only_s"] == peer and d.get("tcp_phases") is True and
                isinstance(control, dict) and all(type(value) is int for value in control.values()) and
                control == dict(freedom_user_level=1, clients=40, socket_timeout_s=6,
                   series=3, rate=10, seconds=20, origin_hold_ms=320, request_bytes=5120, response_bytes=8192),
                "Wintun peer policy control")
    else:
        require("tcp_peer_control" not in d and "peer_uplink_only_s" not in d, "unexpected peer control")
    require(len({samples[0]["processes"][role]["pid"] for role in ("xray", "tun2socks")}) == 2,
            "Wintun worker identity")
    counters = [w["xray_go"] for w in samples]
    require(all(b["numgc"] >= a["numgc"] and b["totalalloc"] >= a["totalalloc"]
                for a, b in zip(counters, counters[1:])) and counters[-1]["totalalloc"] > counters[0]["totalalloc"],
            "Wintun Go counters")
    before = samples[0]
    for i, series in enumerate(waves, 1):
        aborted = wave_failed and i == len(waves)
        lifetimes = check_wave(series, i, d.get("tcp_phases"), aborted)
        phases = ("load-5", "load-10", "load-15", "load-20", "idle-5", "idle-30", "idle-60")
        for j, phase in enumerate(phases[:4] if aborted else phases):
            w = samples[1+7*(i-1)+j]
            elapsed = w["seconds"] - before["seconds"]
            require(0 < elapsed < math.inf and w["phase"] == f"series-{i}-{phase}" and
                    w["payload_bytes"] == (i - 1 + int(j >= 4))*200*8192, "Wintun timeline")
            parts, rss = {}, 0
            for role in ("xray","tun2socks"):
                old, cur = before["processes"][role], w["processes"][role]
                require(cur["pid"] == old["pid"] and 0 <= old["cpu_seconds"] <= cur["cpu_seconds"] < math.inf
                        and cur["rss_bytes"] > 0, "Wintun worker")
                parts[role] = (cur["cpu_seconds"]-old["cpu_seconds"])*100/elapsed
                rss += cur["rss_bytes"]
            yield dict(run=run, runner=runner, transport=transport, series=i, phase=phase,
                       tcp_phases=d.get("tcp_phases", False), transport_passed=d["passed"],
                       cleanup_confirmed="cleanup" in d, peer_uplink_only_s=peer,
                       start_s=before["seconds"], end_s=w["seconds"], cpu_pct=sum(parts.values()),
                       xray_pct=parts["xray"], tun_pct=parts["tun2socks"], rss_mib=rss/2**20,
                       go_alloc_bytes=w["xray_go"]["alloc"], gc_count=w["xray_go"]["numgc"],
                       wave_attempts=len(lifetimes), wave_error=series.get("error"),
                       wave_connections=series["connections"], wave_median_ms=series["median_lifetime_ms"],
                       wave_upload_bytes=series["upload_bytes"], wave_download_bytes=series["download_bytes"],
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
                  transport=d["transport"], passed=d["passed"],peer_uplink_only_s=d.get("peer_uplink_only_s"))
    for row in phase_rows(sample, run, runner):
        row["transport"] = row.pop("udp")
        row["transport_passed"] = d["passed"]
        yield row


def unstarted_proxy(r, names):
    seen = set()
    for job in r.get("unstarted_jobs", []):
        runner = job["runner"]
        require(r["conclusion"] == "failure" and job["conclusion"] == "cancelled"
                and job["steps"] == 0 and type(job["id"]) is int and job["id"] > 0
                and runner in RUNNERS and runner not in seen and "released-proxy-" + runner not in names
                and names and all(name.startswith("released-proxy-") for name in names),
                "invalid cancellation receipt")
        seen.add(runner)
        yield dict(run=str(r["id"]), runner=runner, strategy="", workflow="failure", completed=False,
                   load_windows=0, ready_ms="", first_verified_ms="", stop_ms="", reason="cancelled_before_steps")


def export(folder, runs, dest):
    reports = {"tcp-controls": [], "proxy-controls": [], "tcp-control-phases": [], "proxy-incomplete": []}
    sources = []
    for run in runs:
        require(run.isdecimal() and run not in [str(r["id"]) for r in sources], "duplicate run")
        r = json.loads((folder/(run+".json")).read_bytes())
        require(str(r["id"]) == run and r["head_branch"] == "fr/macos-connected-progress-cpu"
                and r["status"] == "completed" and r["conclusion"] in ("success","failure"), "control workflow")
        sources.append(r)
        names = {ar["name"] for ar in r["artifacts"]}
        cancelled = list(unstarted_proxy(r, names))
        reports["proxy-incomplete"].extend(cancelled)
        accounted = names | {"released-proxy-"+row["runner"] for row in cancelled}
        require(len(names) == len(r["artifacts"]) and accounted in (
            {"released-proxy-"+runner for runner in RUNNERS},
            {"windows-wintun-"+transport for transport in TRANSPORTS},
            {f"windows-wintun-{t}-peer{p}" for t in TRANSPORTS for p in (1,2)}), "incomplete control set")
        failed_keys = r.get("failed_transports", [])
        if any(name.startswith("windows-wintun-") for name in names):
            require(isinstance(failed_keys, list) and all(type(k) is str for k in failed_keys)
                    and len(set(failed_keys)) == len(failed_keys)
                    and all("windows-wintun-" + k in names for k in failed_keys)
                    and (r["conclusion"] == "failure") == bool(failed_keys), "transport conclusion")
        else:
            require(not failed_keys, "unexpected failed transport")
        fixtures = set()
        for ar in sorted(r["artifacts"], key=lambda a:a["name"]):
            name = ar["name"]
            path = folder / run / (name+".zip")
            require("sha256:"+hashlib.sha256(path.read_bytes()).hexdigest() == ar["digest"], "archive digest")
            with zipfile.ZipFile(path) as archive:
                def get(filename):
                    member, = [entry for entry in archive.infolist() if Path(entry.filename).name == filename]
                    require(member.file_size < 5000000, "unexpected archive member size")
                    return archive.read(member)
                if name.startswith("released-proxy-"):
                    meta = json.loads(get("proxy-runtime.json"))
                    require(meta["consumer"] == "b7ae98ffa8b56822d889fdfdb7728025785d29f5", "consumer mismatch")
                    rows = [json.loads(line) for line in get("results.jsonl").splitlines()]
                    runner = name[len("released-proxy-"):]
                    if runner.startswith("windows"):
                        require(meta["arch"] == "AMD64" and meta["binary_sha256"] == meta["core_sha256"]
                                == WINDOWS_CORE,
                                "Windows runtime")
                    else:
                        require(meta["arch"] == ("arm64" if runner == "macos-26" else "x86_64")
                                and meta["static_library_sha256"] ==
                                "899a0e0ec3f406764d97d0d25d0c8dcbcf6e29bde156111a50c2dbee4ef877e4",
                                "macOS runtime")
                    paced = "paced_fixture" in meta
                    fixtures.add(meta.get("paced_fixture"))
                    require(len(fixtures) == 1, "mixed proxy fixtures")
                    if paced:
                        require(meta["paced_fixture"] in {
                                SLOW_FIXTURE,
                                "109149aa59d5e6e83fc33ac5a118e36ee6cfa462f1d35e134844b16d4593f70e",
                                "db67467ee2043ad2e60a8c071ce4caa9835fb1d6271fe28e6dc3185a49dbc8b9"},
                                "unexpected paced fixture")
                        finished = [w for w in rows if w["phase"] in ("pass", "slow")]
                        if meta["paced_fixture"] == SLOW_FIXTURE:
                            if (r["conclusion"] == "failure" and len(rows) == 2 and
                                    all(w["strategy"] == PROXY_ORDER[0] for w in rows)):
                                reports["proxy-incomplete"].append(incomplete_proxy(rows, runner, run))
                                continue
                            require(len(finished) == len(PROXY_ORDER), "incomplete slow proxy evidence")
                        else:
                            require(not any(w["phase"] == "slow" for w in finished), "unexpected slow marker")
                    intervals = list(proxy(rows, runner, run, paced, r["conclusion"]))
                    reports["proxy-controls"].extend(intervals)
                    if any(not row["completed"] for row in intervals):
                        reports["proxy-incomplete"].append(incomplete_proxy(rows, runner, run))
                else:
                    runtime = json.loads(get("published-runtime-results.json"))
                    require(runtime["success"] is True and runtime["tag"] == "xray-windows-v26.11.9-r2"
                            and runtime["core_sha256"] == WINDOWS_CORE, "Wintun published runtime")
                    data = json.loads(get("soak-results.json"))
                    key = name[len("windows-wintun-"):]
                    transport, _, peer = key.partition("-peer")
                    failed = key in failed_keys
                    reports["tcp-controls"].extend(churn(data, run, r["head_sha"], transport,
                                                          r["runner"], int(peer) if peer else None, failed))
                    if failed and "error" in data["churn_series"][-1]:
                        waves = data["churn_series"]
                        expected = f"AssertionError: TCP wave {len(waves)} failed: {waves[-1]['error']}"
                        require(expected in get("transport-console.log").decode("utf-8-sig", errors="replace")
                                .splitlines(), "unconfirmed Wintun TCP failure")
                    elif failed:
                        verify_profiler_timeout(get, data["xray_heap_profiles"])
                    reports["tcp-control-phases"].extend(stages(data, run, r["runner"]))
    for name, rows in reports.items():
        if name in ("tcp-control-phases", "proxy-incomplete") and not rows:
            require(not (dest/(name+".csv")).exists(), "stale " + name)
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
