"""Same-host, fresh-process Mac UDP control/gather pilots. No cross-arm gate averaging.

Restore flat Actions artifacts with:
    python3 -B tool/fixtures/intel_attribution/udp_abba.py ARTIFACT --restore EMPTY_DIR
Each restored A1/B1/B2/A2 directory has the standard pilot names. The restored
fanout-abba.json includes contrasts even for early archives without them.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import time

from intel_history import require
from udp_soak import gather_receipt
from udp_spike import records


PLAN = (("A1", "credit-pilot-ipv4"), ("B1", "credit-pilot-gather-ipv4"),
        ("B2", "credit-pilot-gather-ipv4"), ("A2", "credit-pilot-ipv4"))
MODE = "credit-abba-ipv4"
MANIFEST = "fanout-abba.json"
SHARED = ("runner.txt", "inputs.txt")
FILES = ("video-ipv4-guard.log", "video-ipv4-guard.txt", "video-ipv4-guard-before.txt",
         "video-ipv4-guard-after.txt", "spike-control.log", "video.json", "video.csv",
         "spike.csv", "aligned.csv", "soak.json", "process.log")


def digest(path):
    with path.open("rb") as f:
        h = sha256()
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()


def inspect(folder, profile):
    """Use the unmodified pilot's outcome, then check identity and same-arm controls."""
    source = json.loads((folder/"fanout-soak.json").read_bytes())
    trial, = json.loads((folder/"fanout-video.json").read_bytes())
    raw = folder/"fanout-video-ipv4-guard.log"
    require(source["profile"] == trial["soak"] == profile and trial["mode"] == "ipv4-guard"
            and digest(raw) == source["log_sha256"] == trial["sha256"], "wrong pilot evidence")
    frames = records(raw.read_text(), "FV_SPIKE=")
    gather = gather_receipt(frames, "-gather-" in profile)
    require(gather is not None and gather == source.get("gather"), "unverified gather switch")
    ctrl = records((folder/"fanout-spike-control.log").read_text(), "")
    start, stop = frames[0]["time"], frames[-4]["time"]
    work = [v for v in ctrl if v["kind"] == "work" and start <= v["from"] <= v["to"] <= stop]
    require(ctrl[0]["kind"] == "start" and ctrl[-1]["kind"] == "stop" and work
            and ctrl[0]["t"] <= start < stop < frames[-1]["time"] <= ctrl[-1]["t"], "bad host control")
    total = trial["total"]
    active = source["overview"]["active"]
    guard = trial["guard"]
    require(total["planned_seconds"] == 180 and total["planned_packets"] == 180*4096
            and trial["group_comparison"] == "spill-credit-single" and guard["read8_buffer"] is False
            and guard["read8_before"] == guard["read8_after"] == trial["path"]["xray_rcvbuf"]
            and all(s["go"]["pressure64_enabled"] is False and s["go"]["gomaxprocs"] == 1
                    for s in frames), "wrong pilot configuration")
    gate = (source["passed"] is True and not source["issues"] and trial["passed"] is True
            and trial["status"] == 0 and total["sent"] == total["received"] == 180*4096
            and active["peak_pct"] < 50 and source["five_second_cpu"]["raw_peak"] < 50
            and total["mbit_s"] >= 41.93 and trial["channels"]["queue_peak"] == 256)
    result = dict(source_passed=source["passed"], gate=gate, issues=source["issues"],
                  rcvbuf=guard["read8_after"], host_work=len(work),
                  socket_us=median(v["socket_us"] for v in work), hash_us=median(v["hash_us"] for v in work),
                  cpu_pct=total["remaining_cpu_pct"], peak_1s_pct=active["peak_pct"],
                  peak_5s_pct=source["five_second_cpu"]["raw_peak"], hev_pct=total["hev_cpu_pct"],
                  peak_rss_bytes=total["peak_rss_bytes"], gc_cycles=active["gc_cycles"],
                  read8_calls=trial["read8"]["read8_calls"], group_scalar=trial["group"]["group_scalar"],
                  guard_waits=guard["guard_waits"], reader_ns=guard["reader_ns"], gather=gather,
                  **{k: total[k] for k in ("sent", "received", "lost", "duplicates", "reordered",
                     "bad_packets", "mbit_s", "max_gap_ms", "latency_p99_ms", "latency_p100_ms")})
    json.dumps(result, allow_nan=False)
    return result, ctrl[0]["t"], ctrl[-1]["t"]


def launch(folder, profile):
    # Each child retains the original bounded probe, netstat and host-control
    # cleanup. Reset all experimental switches inside udp_video.measure().
    with (folder/"fanout-process.log").open("x") as stream:
        return subprocess.run([sys.executable, "-B", Path(__file__).with_name("udp_spike.py"), folder, "--run"],
                              env=dict(os.environ, FV_QUEUE_RELIEF=profile), stdout=stream,
                              stderr=subprocess.STDOUT).returncode


def contrasts(arms):
    """Signed B minus A differences. No pooling, host adjustment or gate override."""
    data = {a["arm"]: a["receipt"] for a in arms if "receipt" in a}
    fields = ("cpu_pct", "peak_1s_pct", "peak_5s_pct", "hev_pct", "peak_rss_bytes", "mbit_s",
              "max_gap_ms", "latency_p99_ms", "socket_us", "hash_us", "read8_calls", "group_scalar")
    return {f"{b}-{a}": {key: data[b][key]-data[a][key] for key in fields}
            for a, b in (("A1", "B1"), ("A2", "B2")) if a in data and b in data}


def execute(out, invoke):
    require(not any(out.glob("fanout-abba*")) and not any(out.glob("abba-*")),
            "ABBA requires a fresh output directory")
    common = {k: digest(out/k) for k in SHARED}
    binaries = {k: digest(out/k) for k in ("channels", "host-control")}
    manifest = dict(mode=MODE, shared=common, binaries=binaries, passed=False, arms=[])
    first = time.monotonic()
    prior, buffer = None, None
    for name, profile in PLAN:
        folder = out/("abba-"+name)
        entry = dict(arm=name, profile=profile, start_s=time.monotonic()-first,
                     status=None, files={}, errors=[], passed=False)
        manifest["arms"].append(entry)
        print("Starting", name, profile, flush=True)
        try:
            folder.mkdir()
            for binary, expected in binaries.items():
                os.link(out/binary, folder/binary)
                require(digest(folder/binary) == expected, "changed executable")
            entry["status"] = invoke(folder, profile)
            receipt, start, stop = inspect(folder, profile)
            entry["receipt"] = receipt
            if prior is not None and start <= prior:
                entry["errors"].append("overlapping or repeated host clock")
            if buffer is not None and buffer != receipt["rcvbuf"]:
                entry["errors"].append("receive buffer changed")
            prior = max(prior or 0, stop)
            if buffer is None:
                buffer = receipt["rcvbuf"]
        except (ValueError, KeyError, TypeError, ArithmeticError, IndexError, OSError, subprocess.SubprocessError) as exc:
            entry["errors"].append(f"{type(exc).__name__}: {exc}")
        # Preserve evidence independently, even on a failed gate or missing
        # final JSON. upload-artifact already collects these top-level names.
        for suffix in FILES:
            source = folder/("fanout-"+suffix)
            try:
                dest = out/f"fanout-abba-{name}-{suffix}"
                os.link(source, dest)
                entry["files"][suffix] = digest(dest)
            except OSError as exc:
                entry["errors"].append(f"{suffix}: {type(exc).__name__}")
        entry["end_s"] = time.monotonic()-first
        entry["passed"] = (not entry["errors"] and entry["status"] == 0 and entry["receipt"]["gate"])
        manifest["passed"] = len(manifest["arms"]) == len(PLAN) and all(a["passed"] for a in manifest["arms"])
        manifest["contrasts"] = contrasts(manifest["arms"])
        tmp = out/(MANIFEST+".tmp")
        tmp.write_text(json.dumps(manifest, indent=2, allow_nan=False)+"\n")
        tmp.replace(out/MANIFEST)
        print(name, "PASS" if entry["passed"] else "FAIL", entry["errors"], entry.get("receipt"), flush=True)
    return manifest


def restore(folder, out):
    """Restore partial evidence too. Missing arms and hashes are never silently skipped."""
    manifest = json.loads((folder/MANIFEST).read_bytes())
    arms = manifest["arms"]
    require(manifest["mode"] == MODE and tuple((a["arm"], a["profile"]) for a in arms) == PLAN,
            "incomplete ABBA order")
    require(manifest["passed"] is all(a["passed"] is True for a in arms), "ABBA gate disagreement")
    # bb8d029e produced the same receipts without the derived pair deltas.
    # Only a missing field is legacy. Never replace a contradictory value.
    legacy = "contrasts" not in manifest
    expected_contrasts = contrasts(arms)
    require(legacy or manifest["contrasts"] == expected_contrasts, "ABBA contrast mismatch")
    manifest["contrasts"] = expected_contrasts
    require(not out.exists() or not any(out.iterdir()), "restore requires an empty destination")
    files = []
    for arm in arms:
        name = arm["arm"]
        require(set(arm["files"]) <= set(FILES), "unknown evidence file")
        if arm["passed"]:
            require(set(arm["files"]) == set(FILES) and not arm["errors"] and arm["status"] == 0
                    and arm["receipt"]["gate"] is True, "incomplete passing arm")
        for shared in SHARED:
            files.append((folder/shared, out/name/shared, manifest["shared"][shared]))
        for suffix, expected in arm["files"].items():
            files.append((folder/f"fanout-abba-{name}-{suffix}", out/name/("fanout-"+suffix), expected))
    require(all(digest(src) == expected for src, _, expected in files), "ABBA file hash mismatch")
    for src, dest, _ in files:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as target:
            target.write(src.read_bytes())
    prior, buffer = None, None
    for arm in arms:
        if "receipt" not in arm or set(arm["files"]) != set(FILES):
            continue
        receipt, start, stop = inspect(out/arm["arm"], arm["profile"])
        require(receipt == arm["receipt"], "ABBA receipt mismatch")
        if arm["passed"]:
            require((prior is None or start > prior) and (buffer is None or buffer == receipt["rcvbuf"]),
                    "ABBA replay clock or buffer changed")
        # Replay the original comparison even if a failed arm changed the
        # baseline. A failed campaign remains a failure after restoration.
        prior = stop if legacy else max(prior or 0, stop)
        if legacy or buffer is None:
            buffer = receipt["rcvbuf"]
    (out/MANIFEST).write_text(json.dumps(manifest, indent=2, allow_nan=False)+"\n")
    return manifest


def run(out):
    require(all(os.getenv(k) == v for k, v in dict(
        GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted", GITHUB_JOB="macos-released-default",
        RUNNER_OS="macOS", GITHUB_REF="refs/heads/fr/macos-connected-progress-cpu",
        SCOPE="macos-udp-fanout-spike", FV_QUEUE_RELIEF=MODE, FV_UDP_CHANNELS="true",
        FV_UDP_NATIVE_WAIT="false", FV_CHANNEL_PROCS="false", FV_SENDER_TRACE="true",
        FV_SENDER_SLICES="true").items()), "requires an isolated ABBA runner")
    return execute(out, launch)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--run", action="store_true")
    action.add_argument("--restore", type=Path)
    args = parser.parse_args()
    result = run(args.folder) if args.run else restore(args.folder, args.restore)
    print("ABBA", [(a["arm"], a["passed"]) for a in result["arms"]])
    if args.run and not result["passed"]:
        raise SystemExit(1)
