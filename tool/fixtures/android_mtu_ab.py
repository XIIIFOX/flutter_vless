"""Hosted API 35 ABBA replay. The report subcommand only reads saved trial receipts."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SERVICE = Path("packages/flutter_vless_android/android/src/main/kotlin/com/github/tfox/"
               "flutter_vless/xray/service/XrayVPNService.kt")
TRIALS = ("01-1500", "02-4000", "03-4000", "04-1500")
TRANSPORTS = ("vless-raw-reality-vision", "vless-websocket-tls", "vless-xhttp-h2-tls")
WORKERS = ("com.github.tfox.flutter_vless.test:RunSoLibXrayDaemon", "libxray.so", "libtun2socks.so")
ROLES = ("daemon", "xray", "tun2socks")
MIB = 1024 ** 2
SECONDS = 180
BYTES = SECONDS * 5 * MIB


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


def run():
    env = os.environ
    expected = dict(GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted", RUNNER_OS="Linux",
                    GITHUB_REF="refs/heads/fr/macos-connected-progress-cpu", ANDROID_SERIAL="emulator-5554",
                    ANDROID_VLESS_SOAK_SECONDS=str(SECONDS), ANDROID_VLESS_TUN_DIAGNOSTICS="false",
                    ANDROID_VLESS_TCP_CHURN="false", ANDROID_VLESS_SCAN="none", ANDROID_VLESS_CELLULAR="false",
                    ANDROID_VLESS_GUEST_SYN="false")
    require(all(env.get(k) == v for k, v in expected.items()), "only the isolated hosted MTU fixture may run")
    require(re.fullmatch("[0-9a-f]{40}", env["ANDROID_CONSUMER_SHA"]) and env["FIXTURE_TRANSPORT"] in TRANSPORTS,
            "select one transport and an exact published consumer")
    source = ROOT / SERVICE
    original = source.read_text()
    require(original == (ROOT / "build/consumer" / SERVICE).read_text(), "unexpected service overlay")
    (ROOT / "build/android-mtu-ab").mkdir()
    core = Path(env["RUNNER_TEMP"]) / "android-vless-core/xray"
    current = original
    try:
        for trial in TRIALS:
            print("Starting Android MTU trial", trial, flush=True)
            desired = variant(original, int(trial[-4:]))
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
    identity = None
    iface = None
    tun = []
    windows = []
    previous = None
    for s in rows:
        workers = [s["workers"][w] for w in WORKERS]
        current = [(worker["pid"], worker["start_ticks"]) for worker in workers]
        require(identity is None or current == identity, "worker restarted")
        identity = current
        if "tun" in s:
            t = s["tun"]
            require((t["ifname"], t["ifindex"]) == (name, index) and
                    (t["worker_pid"], t["worker_start_ticks"]) == identity[-1], "wrong guest interface")
            require(iface is None or iface == t["sysfs_identity"], "TUN generation changed")
            iface = t["sysfs_identity"]
            if start <= t["guest_uptime_ms"] <= end:
                tun.append(t)
        if previous is not None:
            dt = s["guest_uptime_ms"] - previous["guest_uptime_ms"]
            hz = s["ticks_per_second"]
            require(0 < dt <= 10000 and hz == previous["ticks_per_second"] > 0, "missing or irregular CPU window")
            ticks = [s["workers"][w]["cpu_ticks"] - previous["workers"][w]["cpu_ticks"] for w in WORKERS]
            require(min(ticks) >= 0, "worker CPU reset")
            cpu = {role: value * 100000 / hz / dt for role, value in zip(ROLES, ticks)}
            windows.append(dict(end_ms=s["guest_uptime_ms"] - start, dt_ms=dt,
                                cpu_pct={**cpu, "combined": sum(ticks) * 100000 / hz / dt},
                                rss_mib=sum(w["rss_kib"] for w in workers) / 1024))
        previous = s
    covered = sum(w["dt_ms"] for w in windows)
    require(covered >= 0.90 * duration, "insufficient CPU coverage")
    require(len(tun) >= 2, "no owned TUN counters")
    sampled = tun[-1]["guest_uptime_ms"] - tun[0]["guest_uptime_ms"]
    require(sampled >= 0.90 * duration, "insufficient TUN coverage")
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
                peak_summed_rss_mib=max(sum(s["workers"][w]["rss_kib"] for w in WORKERS) for s in rows) / 1024,
                tun=counters, tun_covered_ms=sampled, tun_observations=len(tun), cpu_observations=len(rows))


def trial_result(folder):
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
    observations = re.findall(rf"MtuTrial id={trial} name=(tun\d+) index=(\d+) mtu=(\d+) "
                              r"longestBlockMs=(\d+) startedAtMs=(\d+)", (folder / "vless-device.log").read_text())
    require(len(observations) == 1, "missing or duplicate MTU observation")
    name, index, mtu, longest, started = observations[0]
    require(int(started) == r["started_ms"] and int(mtu) == int(trial[-4:]), "wrong MTU trial")
    samples = [json.loads(line) for line in (folder / "vless-resources.jsonl").read_text().splitlines()]
    coverage = read(folder / "vless-resource-coverage.json")
    require(coverage["samples"] == len(samples) and coverage["failed_samples"] == 0 and
            coverage["transport"] == r["transport"] and coverage["tun"]["load_normalized_cpu_intervals"] > 0,
            "invalid worker/TUN coverage")
    result = measure(samples, r["started_ms"], r["elapsed_ms"], name, int(index))
    result.update(r, trial=trial, mtu=int(mtu), longest_mib_read_ms=int(longest),
                  runtime={k: rt[k] for k in ("consumer", "aar_sha256", "version", "entries")})
    result["mbit_s"] = BYTES * 8 / r["elapsed_ms"] / 1000
    result["gates"] = dict(speed=result["mbit_s"] >= .99 * 5 * MIB * 8 / 1e6,
                           progress=0 < int(longest) < 1000,
                           cpu=result["cpu_peak_pct"]["combined"] < 50,
                           tun=all(not (v["errors"] or v["dropped"]) for v in result["tun"].values()))
    return result


def compare(rows):
    require([r["trial"] for r in rows] == list(TRIALS), "incomplete ABBA sequence")
    for a, b in zip(rows, rows[1:]):
        require(all(a[k] == b[k] for k in ("transport", "runtime", "head")), "non-identical build or runtime")
        require(a["started_ms"] + a["elapsed_ms"] < b["started_ms"], "guest time reset or overlapping trials")
    pairs = []
    for a, b in ((rows[0], rows[1]), (rows[3], rows[2])):
        def pct(k):
            return 100 * (b["cpu_mean_pct"][k] / a["cpu_mean_pct"][k] - 1)
        pairs.append(dict(baseline=a["trial"], candidate=b["trial"], combined_change_pct=pct("combined"),
                          tun2socks_change_pct=pct("tun2socks"), xray_change_pct=pct("xray"),
                          rx_packets_per_sec_change_pct=100*(b["tun"]["rx"]["packets_per_sec"] /
                                                             a["tun"]["rx"]["packets_per_sec"] - 1),
                          speed_change_pct=100*(b["mbit_s"] / a["mbit_s"] - 1)))
    return dict(pairs=pairs, candidate_passed=all(all(row["gates"].values()) for row in rows[1:3]),
                passed=all(all(row["gates"].values()) for row in rows))


def report(root):
    data = {"trials": [], "errors": [], "passed": False}
    for trial in TRIALS:
        try:
            row = trial_result(root / trial)
            data["trials"].append(row)
            print(trial, row["cpu_mean_pct"], row["cpu_peak_pct"], row["gates"])
        except (ValueError, KeyError, TypeError, OSError) as exc:
            data["errors"].append(f"{trial}: {exc}")
    if not data["errors"]:
        try:
            data.update(compare(data["trials"]))
        except (ValueError, ZeroDivisionError) as exc:
            data["errors"].append(str(exc))
    (root / "comparison.json").write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    for err in data["errors"]:
        print(err, file=sys.stderr)
    return data["passed"]


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        run()
    elif len(sys.argv) == 3 and sys.argv[1] == "report":
        sys.exit(0 if report(Path(sys.argv[2])) else 1)
    else:
        sys.exit("usage: android_mtu_ab.py run | report ARTIFACT_ROOT")
