"""Hosted API 35 MTU ABBA and XHTTP app scope controls, plus historical ABBA replay."""
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SERVICE = Path("packages/flutter_vless_android/android/src/main/kotlin/com/github/tfox/"
               "flutter_vless/xray/service/XrayVPNService.kt")
TRIALS = ("01-1500", "02-4000", "03-4000", "04-1500")
SCOPE_TRIALS = ("01-all-1500", "02-all-1500", "03-fixture-1500", "04-all-1500", "05-fixture-1500")
XHTTP = "vless-xhttp-h2-tls"
TRANSPORTS = ("vless-raw-reality-vision", "vless-websocket-tls", "vless-xhttp-h2-tls")
WORKERS = ("com.github.tfox.flutter_vless.test:RunSoLibXrayDaemon", "libxray.so", "libtun2socks.so")
ROLES = ("daemon", "xray", "tun2socks")
MIB = 1024 ** 2
SECONDS = 180
BYTES = SECONDS * 5 * MIB
MIN_MBIT_S = .99 * 5 * MIB * 8 / 1e6


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def variant(original, mtu):
    # This never touches a published execution binary, route, DNS, MTU of a
    # physical interface, transport, SOCKS parameters, or backpressure policy.
    require(mtu in (1500, 4000), "unsupported MTU")
    for needle in (".setMtu(1500)", r"\nmtu: 1500\nloglevel: error\n"):
        require(original.count(needle) == 1, "unexpected builder or worker config")
        original = original.replace(needle, needle.replace("1500", str(mtu)))
    return original


def stage_scope(root):
    # One test APK for the whole sequence. Only a separate, disposable build
    # tree sees this hook. No change to either checkout or the two workers.
    source = (root / SERVICE).read_text()
    establish = '        tun = builder.establish() ?: error("TUN establishment denied")'
    require(source == (root / "build/consumer" / SERVICE).read_text() == variant(source, 1500) and
            source.count(establish) == 1 and "addAllowedApplication" not in source and
            ".allowBypass(" not in source, "unexpected scope fixture source")
    replacement = """        check(Build.VERSION.SDK_INT == 35 && packageName == "com.github.tfox.flutter_vless.test")
        check(current.BLOCKED_APPS.isEmpty() && current.REMARK == "Owned VLESS test")
        val scopeRequest = File(noBackupFilesDir, "xhttp-scope")
        val allowed = when (scopeRequest.readText()) {
            "all" -> "none"
            "fixture" -> {
                builder.addAllowedApplication(packageName)
                packageName
            }
            else -> error("Missing XHTTP scope request")
        }
""" + establish + """
        scopeRequest.writeText("allowed=$allowed uid=${android.os.Process.myUid()}")"""
    host = root / "build/android-xhttp-scope-host"
    shutil.copytree(root, host, symlinks=True,
                    ignore=shutil.ignore_patterns(".git", "build", ".gradle", ".dart_tool", "__pycache__"))
    target = host / SERVICE
    require(target.resolve().is_relative_to(host.resolve()) and target.read_text() == source,
            "invalid scope scratch service")
    target.write_text(source.replace(establish, replacement))


def run(scope=False):
    env = os.environ
    expected = dict(GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted", RUNNER_OS="Linux",
                    GITHUB_REF="refs/heads/fr/macos-connected-progress-cpu", ANDROID_SERIAL="emulator-5554",
                    ANDROID_VLESS_SOAK_SECONDS=str(SECONDS), ANDROID_VLESS_TUN_DIAGNOSTICS="false",
                    ANDROID_VLESS_TCP_CHURN="false", ANDROID_VLESS_SCAN="none", ANDROID_VLESS_CELLULAR="false",
                    ANDROID_VLESS_GUEST_SYN="false")
    if scope:
        expected.update(FIXTURE_TRANSPORT=XHTTP, ANDROID_VLESS_SMAPS="on")
    require(all(env.get(k) == v for k, v in expected.items()), "only the isolated hosted MTU fixture may run")
    require(re.fullmatch("[0-9a-f]{40}", env["ANDROID_CONSUMER_SHA"]) and env["FIXTURE_TRANSPORT"] in TRANSPORTS,
            "select one transport and an exact published consumer")
    source = ROOT / SERVICE
    original = source.read_text()
    require(original == (ROOT / "build/consumer" / SERVICE).read_text(), "unexpected service overlay")
    (ROOT / "build/android-mtu-ab").mkdir()
    if scope:
        stage_scope(ROOT)
    core = Path(env["RUNNER_TEMP"]) / "android-vless-core/xray"
    current = original
    try:
        for trial in (SCOPE_TRIALS if scope else TRIALS):
            print("Starting Android MTU trial", trial, flush=True)
            desired = original if scope else variant(original, int(trial[-4:]))
            require(source.read_text() == current, "concurrent service edit")
            if desired != current:
                source.write_text(desired)
                current = desired
            # One runner action, one guest. Each completed launch uninstalls
            # the fixture and checks cleanup before the next package install.
            subprocess.run(["bash", "tool/test_android_security_emulator.sh", "--local-vless-transport",
                            env["FIXTURE_TRANSPORT"], "--vless-fixture-core", str(core)],
                           check=True, env=dict(env, ANDROID_VLESS_MTU_TRIAL=trial), cwd=ROOT)
    finally:
        if current != original and source.read_text() == current:
            source.write_text(original)


def read(path):
    return json.loads(path.read_text())


def measure(samples, start, duration, name, index):
    end = start + duration
    rows = [s for s in samples if start <= s["guest_uptime_ms"] <= end]
    require(len(rows) >= 2, "no complete CPU window")
    identity = {}
    iface = None
    tun = []
    windows = []
    incomplete = []
    complete = []
    previous = None
    for pos, s in enumerate(rows):
        if pos:
            require(rows[pos-1]["guest_uptime_ms"] < s["guest_uptime_ms"], "CPU timestamps out of order")
        for w in WORKERS:
            if w in s["workers"]:
                worker = s["workers"][w]
                current = (worker["pid"], worker["start_ticks"])
                require(identity.setdefault(w, current) == current, "worker restarted")
        if "tun" in s:
            t = s["tun"]
            require((t["ifname"], t["ifindex"]) == (name, index) and
                    (t["worker_pid"], t["worker_start_ticks"]) == identity.get(WORKERS[-1]), "wrong guest interface")
            require(iface is None or iface == t["sysfs_identity"], "TUN generation changed")
            iface = t["sysfs_identity"]
            if start <= t["guest_uptime_ms"] <= end:
                tun.append(t)
        missing = [w for w in WORKERS if w not in s["workers"] or
                   any(s["workers"][w].get(k) is None for k in ("cpu_ticks", "rss_kib"))]
        if missing:
            # Never turn an unavailable process into a zero or join the two
            # neighbouring intervals into a long window that hides a peak.
            incomplete.append(dict(offset_ms=s["guest_uptime_ms"] - start, missing=missing,
                                   boundary=pos in (0, len(rows)-1)))
            previous = None
            continue
        workers = [s["workers"][w] for w in WORKERS]
        complete.append(s)
        if previous is not None:
            dt = s["guest_uptime_ms"] - previous["guest_uptime_ms"]
            hz = s["ticks_per_second"]
            require(0 < dt <= 10000 and hz == previous["ticks_per_second"] > 0, "missing or irregular CPU window")
            ticks = [s["workers"][w]["cpu_ticks"] - previous["workers"][w]["cpu_ticks"] for w in WORKERS]
            require(min(ticks) >= 0, "worker CPU reset")
            cpu = {role: value * 100000 / hz / dt for role, value in zip(ROLES, ticks)}
            windows.append(dict(end_ms=s["guest_uptime_ms"] - start, dt_ms=dt,
                                cpu_pct={**cpu, "combined": sum(ticks) * 100000 / hz / dt},
                                tun2socks_rss_mib=workers[-1]["rss_kib"] / 1024,
                                rss_mib=sum(w["rss_kib"] for w in workers) / 1024))
            # TUN and process reads have different timestamps. Only pair
            # adjacent, observed endpoints, never merge across a missing poll.
            a, b = previous.get("tun"), s.get("tun")
            if a and b and start <= a["guest_uptime_ms"] < b["guest_uptime_ms"] <= end:
                windows[-1]["tun"] = dict(
                    start_ms=a["guest_uptime_ms"] - start, end_ms=b["guest_uptime_ms"] - start,
                    **{d: {k: b[d][k] - a[d][k] for k in ("bytes", "packets", "errors", "dropped")}
                       for d in ("rx", "tx")})
        previous = s
    covered = sum(w["dt_ms"] for w in windows)
    require(covered > 0, "no complete CPU window")
    require(len(tun) >= 2, "no owned TUN counters")
    sampled = tun[-1]["guest_uptime_ms"] - tun[0]["guest_uptime_ms"]
    counters = {}
    for direction in ("rx", "tx"):
        for a, b in zip(tun, tun[1:]):
            require(b["guest_uptime_ms"] > a["guest_uptime_ms"] and
                    all(b[direction][key] >= a[direction][key] for key in ("bytes", "packets", "errors", "dropped")),
                    "TUN counter reset")
        delta = {key: tun[-1][direction][key] - tun[0][direction][key]
                 for key in ("bytes", "packets", "errors", "dropped")}
        require(delta["packets"] > 0 and delta["bytes"] > 0, "no TUN traffic")
        counters[direction] = dict(delta, bytes_per_packet=delta["bytes"] / delta["packets"],
                                   packets_per_sec=delta["packets"] * 1000 / sampled)
    roles = (*ROLES, "combined")
    means = {k: sum(w["cpu_pct"][k] * w["dt_ms"] for w in windows) / covered for k in roles}
    peaks = {k: max(w["cpu_pct"][k] for w in windows) for k in roles}
    return dict(cpu_mean_pct=means, cpu_peak_pct=peaks, windows=windows, cpu_covered_ms=covered,
                peak_summed_rss_mib=max(sum(s["workers"][w]["rss_kib"] for w in WORKERS) for s in complete) / 1024,
                tun2socks_peak_rss_mib=max(s["workers"][WORKERS[-1]]["rss_kib"] for s in complete) / 1024,
                tun2socks_end_rss_mib=complete[-1]["workers"][WORKERS[-1]]["rss_kib"] / 1024,
                missing_tun_samples_ms=[s["guest_uptime_ms"] - start for s in rows if "tun" not in s],
                cpu_incomplete_samples=incomplete, excluded_cpu_intervals=len(rows)-1-len(windows),
                coverage_passed=(covered >= .90*duration and sampled >= .90*duration and
                                 all(x["boundary"] for x in incomplete)),
                tun=counters, tun_covered_ms=sampled, tun_observations=len(tun), cpu_observations=len(complete))


def rate(duration_ms, size=BYTES):
    return size * 8 / duration_ms / 1000


def timing(text, trial, r, replay, longest):
    start = r["started_ms"]
    end = start + r["elapsed_ms"]
    if not replay:
        # All timestamps share Android's SystemClock.elapsedRealtime time base.
        markers = re.findall(rf"MtuTransfer id={trial} startedAtMs=(\d+) bodyAtMs=(\d+) verifiedAtMs=(\d+) "
                             r"eofStartMs=(\d+) eofAtMs=(\d+) bytes=(\d+) peakMiB=(\d+) peakStartMs=(\d+) "
                             r"gapMs=(\d+) gapEndMs=(\d+) gapWaitMs=(\d+) gapOffset=(\d+) gapBytes=(\d+)", text)
        require(len(markers) == 1, "missing or duplicate monotonic MTU transfer")
        (observed_start, body, verified, wait, eof, size, number, peak_start,
         gap, gap_end, gap_wait, offset, count) = map(int, markers[0])
        require(size == BYTES and observed_start == start <= body < verified <= wait <= eof <= end,
                "inconsistent MTU timestamps")
        require(1 <= number <= BYTES // MIB and body <= peak_start < peak_start + longest <= verified and
                body <= gap_end - gap < gap_end <= verified and 0 <= gap_wait <= gap and
                0 < offset < offset + count <= BYTES and count <= MIB - offset % MIB, "invalid read timings")
        return dict(clock="elapsedRealtime", body_started_ms=body, setup_ms=body-start,
                    body_ms=verified-body, body_mbit_s=rate(verified-body),
                    to_verified_ms=verified-start, to_verified_mbit_s=rate(verified-start),
                    slowest_block=dict(mib_number=number, offset_bytes=(number-1)*MIB, duration_ms=longest,
                                       start_from_body_ms=peak_start-body, end_from_body_ms=peak_start-body+longest),
                    longest_read_gap=dict(duration_ms=gap, end_from_body_ms=gap_end-body,
                                          read_wait_ms=gap_wait, offset_bytes=offset, read_bytes=count),
                    final_check_ms=wait-verified, eof_wait_ms=eof-wait, after_eof_ms=end-eof,
                    after_verified_ms=end-verified)

    # Historical logcat records have only wall-clock timestamps for body
    # progress. They cannot establish exact monotonic body start or EOF time.
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if
              f"SustainedStart seconds={SECONDS} startAt={start} transport={r['transport']}" in line]
    stop = [i for i, line in enumerate(lines) if
            f"OwnedVlessDone transport={r['transport']} seconds={SECONDS} bytes={BYTES} "
            f"elapsedMs={r['elapsed_ms']} startedAtMs={start}" in line]
    require(len(starts) == len(stop) == 1 and starts[0] < stop[0], "unmatched logcat boundaries")
    group = lines[starts[0]:stop[0]+1]
    checkpoints = [line for line in group if "SustainedProgress verifiedBytes=" in line]
    require([int(line.rsplit("=", 1)[1]) for line in checkpoints] == list(range(50*MIB, BYTES+1, 50*MIB)),
            "incomplete logcat checkpoints")

    def stamp(line):
        return datetime.strptime("2000-" + line[:18], "%Y-%m-%d %H:%M:%S.%f")

    ref = stamp(group[0])
    offsets = [round((stamp(line)-ref).total_seconds()*1000) for line in checkpoints + [group[-1]]]
    require(offsets[0] > 0 and all(b > a for a, b in zip(offsets, offsets[1:])) and
            abs(offsets[-1] - r["elapsed_ms"]) <= 50, "unreliable logcat timeline")
    last = offsets[-2]
    observed = last - offsets[0]
    return dict(clock="logcat_estimate", body_started_ms=None, body_ms=None, body_mbit_s=None, eof_wait_ms=None,
                to_verified_ms=last, to_verified_mbit_s=rate(last), after_verified_ms=offsets[-1]-last,
                first_50_mib_ms=offsets[0], last_850_mib_ms=observed, last_850_mib_mbit_s=rate(observed, 850*MIB),
                clock_residual_ms=offsets[-1]-r["elapsed_ms"])


def trial_result(folder, replay=False):
    trial = folder.name
    summary = read(folder / "summary.json")
    require(summary["passed"] is True and summary["emulator"] == "emulator-5554" and summary["checks"] ==
            [dict(name="local-vless-soak", passed_tests=1, skipped_tests=0)], "failed instrumentation or cleanup")
    rt = read(folder / "published-runtime.json")
    require(rt["tun_diagnostic_overlay"] is False and rt["abi"] == "x86_64" and
            rt["version"] == "26.11.9-protect2" and all(w in rt["entries"] for w in WORKERS[1:]),
            "published workers required")
    r = read(folder / "vless-receipt.json")
    require(r["transport"] in TRANSPORTS and r["seconds"] == SECONDS and r["requested_underlay"] == "wifi" and
            r["verified_bytes"] == BYTES and 179000 <= r["elapsed_ms"] <= 185000, "invalid transfer receipt")
    sent = re.findall(r"^SUSTAINED SENT bytes=(\d+)$", (folder / "vless-peer.log").read_text(), re.M)
    require(list(map(int, sent)) == list(range(50*MIB, BYTES+1, 50*MIB)), "incomplete peer progress")
    text = (folder / "vless-device.log").read_text()
    observations = re.findall(rf"MtuTrial id={trial} name=(tun\d+) index=(\d+) mtu=(\d+) "
                              r"longestBlockMs=(\d+) startedAtMs=(\d+)", text)
    require(len(observations) == 1, "missing or duplicate MTU observation")
    name, index, mtu, longest, started = observations[0]
    require(int(started) == r["started_ms"] and int(mtu) == int(trial[-4:]), "wrong MTU trial")
    samples = [json.loads(line) for line in (folder / "vless-resources.jsonl").read_text().splitlines()]
    coverage = read(folder / "vless-resource-coverage.json")
    require(coverage["samples"] == len(samples) and coverage["failed_samples"] == 0 and
            coverage["transport"] == r["transport"] and coverage["tun"]["load_normalized_cpu_intervals"] > 0,
            "invalid worker/TUN coverage")
    times = timing(text, trial, r, replay, int(longest))
    full = measure(samples, r["started_ms"], r["elapsed_ms"], name, int(index))
    # Replay can align only from request start through the final observed
    # checkpoint. Do not invent the unobserved historical header timestamp.
    result = measure(samples, times["body_started_ms"] or r["started_ms"],
                     times["body_ms"] or times["to_verified_ms"], name, int(index))
    result.update(r, trial=trial, mtu=int(mtu), longest_mib_read_ms=int(longest),
                  timing=times, full_operation=full,
                  runtime={k: rt[k] for k in ("consumer", "aar_sha256", "version", "entries")})
    result["mbit_s"] = rate(r["elapsed_ms"])
    result["full_elapsed_speed_passed"] = result["mbit_s"] >= MIN_MBIT_S
    result["gates"] = dict(speed=None if replay else
                           min(times["to_verified_mbit_s"], times["body_mbit_s"]) >= MIN_MBIT_S,
                           progress=0 < int(longest) < 1000,
                           coverage=all(m["coverage_passed"] for m in (full, result)),
                           cpu=max(m["cpu_peak_pct"]["combined"] for m in (full, result)) < 50,
                           tun=all(not (v["errors"] or v["dropped"]) for m in (full, result)
                                   for v in m["tun"].values()))
    if trial in SCOPE_TRIALS:
        mode = trial.split("-")[1]
        markers = re.findall(rf"MtuScope id={trial} allowed=([a-z0-9._]+) uid=(\d+) startedAtMs=(\d+)", text)
        allowed = "none" if mode == "all" else "com.github.tfox.flutter_vless.test"
        require(not replay and r["transport"] == XHTTP and len(markers) == 1 and
                markers[0][0] == allowed and int(markers[0][1]) >= 10000 and markers[0][2] == started,
                "wrong or missing established VPN scope")
        require(re.fullmatch("[0-9a-f]{64}", rt["installed_apk_sha256"]), "missing APK identity")
        result.update(scope=mode, allowed_application=allowed, fixture_uid=int(markers[0][1]))
        result["runtime"]["installed_apk_sha256"] = rt["installed_apk_sha256"]
        # Do not extrapolate a missing interior TUN observation from a pair
        # of CPU samples. Preserve the raw rows and the original thresholds.
        result["gates"]["body_samples"] = not (result["cpu_incomplete_samples"] or result["missing_tun_samples_ms"])
    return result


def compare(rows, scope=False):
    require([r["trial"] for r in rows] == list(SCOPE_TRIALS if scope else TRIALS), "incomplete trial sequence")
    for a, b in zip(rows, rows[1:]):
        require(all(a[k] == b[k] for k in ("transport", "runtime", "head")), "non-identical build or runtime")
        require(a["started_ms"] + a["elapsed_ms"] < b["started_ms"], "guest time reset or overlapping trials")
    pairs = []
    # Compare both isolated trials with the intervening all-apps trial.
    # Warm-ups retain all gates but are not the matched reference.
    indices = ((3, 2), (3, 4)) if scope else ((0, 1), (3, 2))
    for base, candidate in indices:
        a, b = rows[base], rows[candidate]
        def pct(k):
            return 100 * (b["cpu_mean_pct"][k] / a["cpu_mean_pct"][k] - 1)
        pairs.append(dict(baseline=a["trial"], candidate=b["trial"], combined_change_pct=pct("combined"),
                          tun2socks_change_pct=pct("tun2socks"), xray_change_pct=pct("xray"),
                          rx_packets_per_sec_change_pct=100*(b["tun"]["rx"]["packets_per_sec"] /
                                                             a["tun"]["rx"]["packets_per_sec"] - 1),
                          to_verified_speed_change_pct=100*(b["timing"]["to_verified_mbit_s"] /
                                                           a["timing"]["to_verified_mbit_s"] - 1),
                          speed_change_pct=100*(b["mbit_s"] / a["mbit_s"] - 1)))
    return dict(pairs=pairs, candidate_passed=all(all(rows[i]["gates"].values()) for _, i in indices),
                passed=all(all(row["gates"].values()) for row in rows))


def scope_table(root, rows):
    by_trial = {r["trial"]: r for r in rows}
    with (root / "comparison.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["trial", "status", "scope", "mtu", "verified_bytes", "body_ms", "verified_ms",
                         "elapsed_ms", "body_mbit_s", "longest_mib_ms", "read_gap_ms", "combined_mean_pct",
                         "combined_peak_pct", "full_peak_pct", "daemon_mean_pct", "xray_mean_pct",
                         "tun2socks_mean_pct", "tun2socks_peak_pct", "tun2socks_peak_rss_mib", "tun2socks_end_rss_mib",
                         "rx_packets_per_sec", "tx_packets_per_sec", "rx_bytes", "tx_bytes", "rx_packets",
                         "tx_packets", "rx_errors", "tx_errors", "rx_dropped", "tx_dropped",
                         "cpu_covered_ms", "tun_covered_ms", "cpu_missing", "tun_missing"])
        for trial in SCOPE_TRIALS:
            if trial not in by_trial:
                writer.writerow([trial, "invalid"])
                continue
            row = by_trial[trial]
            times, mean, peak = row["timing"], row["cpu_mean_pct"], row["cpu_peak_pct"]
            failed = [key for key, value in row["gates"].items() if not value]
            writer.writerow([trial, " ".join(failed) or "passed", row["scope"], row["mtu"], row["verified_bytes"],
                             times["body_ms"], times["to_verified_ms"], row["elapsed_ms"], times["body_mbit_s"],
                             row["longest_mib_read_ms"], times["longest_read_gap"]["duration_ms"], mean["combined"],
                             peak["combined"], row["full_operation"]["cpu_peak_pct"]["combined"],
                             mean["daemon"], mean["xray"], mean["tun2socks"], peak["tun2socks"],
                             row["tun2socks_peak_rss_mib"], row["tun2socks_end_rss_mib"],
                             *(row["tun"][d][k] for k in ("packets_per_sec", "bytes", "packets", "errors", "dropped")
                               for d in ("rx", "tx")), row["cpu_covered_ms"], row["tun_covered_ms"],
                             len(row["cpu_incomplete_samples"]), len(row["missing_tun_samples_ms"])])


def report(root, replay=False, scope=False):
    data = {"trials": [], "errors": [], "passed": False, "historical_logcat_replay": replay}
    for trial in (SCOPE_TRIALS if scope else TRIALS):
        try:
            row = trial_result(root / trial, replay)
            data["trials"].append(row)
            print(trial, row["cpu_mean_pct"], row["cpu_peak_pct"], row["gates"])
        except (ValueError, KeyError, TypeError, OSError) as exc:
            data["errors"].append(f"{trial}: {exc}")
    if not data["errors"]:
        try:
            data.update(compare(data["trials"], scope=scope))
        except (ValueError, ZeroDivisionError) as exc:
            data["errors"].append(str(exc))
    output = "comparison-replay.json" if replay else "comparison.json"
    (root / output).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    if scope:
        scope_table(root, data["trials"])
    for err in data["errors"]:
        print(err, file=sys.stderr)
    return data["passed"]


if __name__ == "__main__":
    if sys.argv[1:] in (["run"], ["run-scope"]):
        run(scope=sys.argv[1] == "run-scope")
    elif len(sys.argv) == 3 and sys.argv[1] in ("report", "replay", "report-scope"):
        sys.exit(0 if report(Path(sys.argv[2]), replay=sys.argv[1] == "replay", scope=sys.argv[1] == "report-scope") else 1)
    else:
        sys.exit("usage: android_mtu_ab.py run[-scope] | report[-scope] ARTIFACT_ROOT | replay ARTIFACT_ROOT")
