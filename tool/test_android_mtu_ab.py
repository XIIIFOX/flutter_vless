"""Offline regressions for the API 35 same-emulator MTU trials."""
import contextlib
import csv
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from fixtures import android_mtu_ab as ab


def dump(path, data):
    path.write_text(json.dumps(data))


def fixture(root, trial):
    folder = root / trial
    folder.mkdir()
    start = int(trial[:2]) * 300000
    mtu = int(trial[-4:])
    transport = ab.XHTTP if trial in ab.SCOPE_TRIALS else ab.TRANSPORTS[0]
    dump(folder / "summary.json", dict(passed=True, emulator="emulator-5554",
                                      checks=[dict(name="local-vless-soak", passed_tests=1, skipped_tests=0)]))
    dump(folder / "published-runtime.json", dict(tun_diagnostic_overlay=False, abi="x86_64", version="26.11.9-protect2",
                                                 entries={w: {"apk_sha256": "f"*64} for w in ab.WORKERS[1:]},
                                                 consumer="c"*40, aar_sha256="b"*64, installed_apk_sha256="1"*64))
    dump(folder / "vless-receipt.json", dict(transport=transport, seconds=180, requested_underlay="wifi",
                                            verified_bytes=900 * ab.MIB, started_ms=start, elapsed_ms=180000,
                                            head="a"*40))
    (folder / "vless-device.log").write_text(
        f"MtuTrial id={trial} name=tun0 index=18 mtu={mtu} longestBlockMs=260 startedAtMs={start}\n"
        f"MtuTransfer id={trial} startedAtMs={start} bodyAtMs={start} verifiedAtMs={start+180000} "
        f"eofStartMs={start+180000} eofAtMs={start+180000} bytes={ab.BYTES} peakMiB=80 "
        f"peakStartMs={start+15800} gapMs=201 gapEndMs={start+15999} gapWaitMs=190 "
        f"gapOffset={79*ab.MIB} gapBytes=8192\n")
    if trial in ab.SCOPE_TRIALS:
        allowed = "com.github.tfox.flutter_vless.test" if "-fixture-" in trial else "none"
        with (folder / "vless-device.log").open("a") as log:
            print(f"MtuScope id={trial} allowed={allowed} uid=10245 startedAtMs={start}", file=log)
    (folder / "vless-peer.log").write_text("".join(f"SUSTAINED SENT bytes={m * ab.MIB}\n" for m in range(50,901,50)))
    dump(folder / "vless-resource-coverage.json", dict(samples=37, failed_samples=0, transport=transport,
                                                      tun=dict(load_normalized_cpu_intervals=36)))
    with (folder / "vless-resources.jsonl").open("w") as stream:
        for i in range(37):
            workers = {w: dict(pid=k+10, start_ticks=k+30, cpu_ticks=i*ticks, rss_kib=1024*(k+1))
                       for k, (w, ticks) in enumerate(zip(ab.WORKERS, [1, 50, 100 if mtu == 1500 else 50]))}
            at = start + i * 5000
            tun = dict(ifname="tun0", ifindex=18, sysfs_identity="21:44", worker_pid=12,
                       worker_start_ticks=32, guest_uptime_ms=at,
                       rx=dict(bytes=26000000*i, packets=i*(19000 if mtu == 1500 else 8000), errors=0, dropped=0),
                       tx=dict(bytes=162000*i, packets=3000*i, errors=0, dropped=0))
            print(json.dumps(dict(guest_uptime_ms=at, ticks_per_second=100, workers=workers, tun=tun)), file=stream)
    return folder


class AndroidMtu(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_exact_paired_configuration_changes_and_no_route_edits(self):
        source = (ab.ROOT / ab.SERVICE).read_text()
        self.assertEqual(ab.variant(source, 1500), source)
        modified = ab.variant(source, 4000)
        changed = [(x,y) for x,y in zip(source.splitlines(), modified.splitlines()) if x != y]
        self.assertEqual(len(changed), 2)
        for before, after in changed:
            self.assertEqual(before.replace("1500", "4000"), after)
        with self.assertRaises(ValueError):
            ab.variant(source.replace(".setMtu(1500)", ".setMtu(1300)"), 4000)

    def test_controller_restores_checkout_when_a_run_fails(self):
        source = (ab.ROOT / ab.SERVICE).read_text()
        for path in (self.root / ab.SERVICE, self.root / "build/consumer" / ab.SERVICE):
            path.parent.mkdir(parents=True)
            path.write_text(source)
        env = dict(GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted", RUNNER_OS="Linux",
                   GITHUB_REF="refs/heads/fr/macos-connected-progress-cpu", ANDROID_SERIAL="emulator-5554",
                   ANDROID_VLESS_SOAK_SECONDS="180", ANDROID_VLESS_TUN_DIAGNOSTICS="false",
                   ANDROID_VLESS_TCP_CHURN="false", ANDROID_VLESS_SCAN="none", ANDROID_VLESS_CELLULAR="false",
                   ANDROID_VLESS_GUEST_SYN="false", ANDROID_CONSUMER_SHA="c"*40, FIXTURE_TRANSPORT=ab.TRANSPORTS[2],
                   RUNNER_TEMP=str(self.root))
        def fake(*args, **kwargs):
            if kwargs["env"]["ANDROID_VLESS_MTU_TRIAL"] == "02-4000":
                self.assertIn(".setMtu(4000)", (self.root / ab.SERVICE).read_text())
                raise RuntimeError("interrupted")
        with mock.patch.object(ab, "ROOT", self.root), mock.patch.dict(ab.os.environ, env, clear=True), \
                mock.patch.object(ab.subprocess, "run", side_effect=fake), self.assertRaisesRegex(RuntimeError, "interrupted"):
            ab.run()
        self.assertEqual((self.root / ab.SERVICE).read_text(), source)

    def test_paired_results_full_accounting_and_strict_cpu(self):
        folders = [fixture(self.root, trial) for trial in ab.TRIALS]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(ab.report(self.root))
        result = ab.read(self.root / "comparison.json")
        self.assertEqual([x["tun2socks_change_pct"] for x in result["pairs"]], [-50, -50])
        self.assertEqual(result["trials"][0]["cpu_mean_pct"]["combined"], 30.2)
        self.assertEqual(len(result["trials"][0]["windows"]), 36)
        path = folders[0] / "vless-resources.jsonl"
        samples = [json.loads(line) for line in path.read_text().splitlines()]
        samples[-1]["workers"][ab.WORKERS[2]]["cpu_ticks"] += 99
        path.write_text("".join(json.dumps(s)+"\n" for s in samples))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(ab.report(self.root))
        result = ab.read(self.root / "comparison.json")
        self.assertTrue(result["candidate_passed"])
        self.assertEqual(result["trials"][0]["cpu_peak_pct"]["combined"], 50)
        self.assertEqual(len(result["trials"]), 4)

    def test_scope_controller_one_scratch_build_no_checkout_edits_and_hosted_only(self):
        original = (ab.ROOT / ab.SERVICE).read_text()
        copies = [self.root / ab.SERVICE, self.root / "build/consumer" / ab.SERVICE]
        for path in copies:
            path.parent.mkdir(parents=True)
            path.write_text(original)
        env = dict(GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted", RUNNER_OS="Linux",
                   GITHUB_REF="refs/heads/fr/macos-connected-progress-cpu", ANDROID_SERIAL="emulator-5554",
                   ANDROID_VLESS_SOAK_SECONDS="180", ANDROID_VLESS_TUN_DIAGNOSTICS="false", ANDROID_VLESS_SMAPS="on",
                   ANDROID_VLESS_TCP_CHURN="false", ANDROID_VLESS_SCAN="none", ANDROID_VLESS_CELLULAR="false",
                   ANDROID_VLESS_GUEST_SYN="false", ANDROID_CONSUMER_SHA="c"*40, FIXTURE_TRANSPORT=ab.XHTTP,
                   RUNNER_TEMP=str(self.root))
        calls = []
        def record(*args, **kwargs):
            self.assertTrue(all(path.read_text() == original for path in copies))
            self.assertIn(ab.XHTTP, args[0])
            calls.append(kwargs["env"]["ANDROID_VLESS_MTU_TRIAL"])
        with mock.patch.object(ab, "ROOT", self.root), mock.patch.dict(ab.os.environ, env, clear=True), \
                mock.patch.object(ab.subprocess, "run", side_effect=record):
            for key, invalid in (("FIXTURE_TRANSPORT", ab.TRANSPORTS[1]), ("GITHUB_REF", "refs/heads/main"),
                                 ("ANDROID_SERIAL", "physical"), ("ANDROID_VLESS_TUN_DIAGNOSTICS", "true")):
                with mock.patch.dict(ab.os.environ, {key: invalid}), self.assertRaises(ValueError):
                    ab.run(scope=True)
            ab.run(scope=True)
        self.assertEqual(calls, ["01-all-1500", "02-all-1500", "03-fixture-1500", "04-all-1500", "05-fixture-1500"])
        src = (self.root / "build/android-xhttp-scope-host" / ab.SERVICE).read_text()
        self.assertEqual(ab.variant(src, 1500), src)
        self.assertIn("current.BLOCKED_APPS.isEmpty()", src)
        self.assertEqual(src.count("builder.addAllowedApplication(packageName)"), 1)
        self.assertLess(src.index("builder.addAllowedApplication"), src.index("builder.establish()"))
        self.assertLess(src.index("builder.establish()"), src.index("scopeRequest.writeText"))

    def test_scope_table_keeps_all_trials_and_failed_controls(self):
        folders = [fixture(self.root, trial) for trial in ab.SCOPE_TRIALS]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(ab.report(self.root, scope=True))
        path = folders[3] / "vless-resources.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        rows[3].pop("tun")
        rows[-1]["workers"][ab.WORKERS[2]]["cpu_ticks"] += 99
        rows[-1]["workers"][ab.WORKERS[2]]["rss_kib"] = 4096
        path.write_text("".join(json.dumps(r)+"\n" for r in rows))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(ab.report(self.root, scope=True))
        data = ab.read(self.root / "comparison.json")
        self.assertTrue(data["candidate_passed"])
        self.assertEqual([p["baseline"] for p in data["pairs"]], ["04-all-1500"]*2)
        self.assertEqual([p["candidate"] for p in data["pairs"]], ["03-fixture-1500", "05-fixture-1500"])
        windows = data["trials"][3]["windows"]
        self.assertEqual([i for i, row in enumerate(windows) if "tun" not in row], [2, 3])
        self.assertEqual(windows[4]["tun"]["rx"]["packets"], 19000)
        with (self.root / "comparison.csv").open() as stream:
            table = list(csv.DictReader(stream))
        self.assertTrue(all(None not in row and None not in row.values() for row in table))
        self.assertEqual([row["scope"] for row in table], ["all","all","fixture","all","fixture"])
        self.assertTrue(all(row["mtu"] == "1500" and row["body_ms"] == "180000" for row in table))
        self.assertEqual(table[3]["combined_peak_pct"], "50.0")
        self.assertEqual(table[3]["tun2socks_peak_rss_mib"], "4.0")
        self.assertEqual(table[3]["status"], "cpu body_samples")
        self.assertEqual(table[3]["tun_missing"], "1")
        self.assertEqual(table[3]["tx_packets"], "108000")
        self.assertEqual(table[3]["rx_packets_per_sec"], "3800.0")

    def test_scope_needs_established_mode_matching_clock_and_same_apk(self):
        folders = [fixture(self.root, trial) for trial in ab.SCOPE_TRIALS]
        receipt = folders[1] / "published-runtime.json"
        dump(receipt, {**ab.read(receipt), "installed_apk_sha256":"2"*64})
        with self.assertRaisesRegex(ValueError, "runtime"):
            ab.compare([ab.trial_result(f) for f in folders], scope=True)
        path = folders[2] / "vless-device.log"
        original = path.read_text()
        for change in ("allowed=none uid=10245", "allowed=com.github.tfox.flutter_vless.test uid=0"):
            path.write_text(original.replace("allowed=com.github.tfox.flutter_vless.test uid=10245", change))
            with self.assertRaisesRegex(ValueError, "scope"):
                ab.trial_result(folders[2])
        path.write_text(original.replace("uid=10245 startedAtMs=900000", "uid=10245 startedAtMs=899999"))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(ab.report(self.root, scope=True))
        with (self.root / "comparison.csv").open() as stream:
            table = list(csv.DictReader(stream))
        self.assertEqual(len(table), 5)
        self.assertEqual(table[2]["status"], "invalid")

    def test_reject_underdelivery_and_wrong_observation(self):
        folder = fixture(self.root, ab.TRIALS[0])
        path = folder / "vless-receipt.json"
        receipt = ab.read(path)
        dump(path, {**receipt, "verified_bytes": ab.BYTES - 1})
        with self.assertRaisesRegex(ValueError, "transfer"):
            ab.trial_result(folder)
        dump(path, receipt)
        path = folder / "vless-device.log"
        path.write_text(path.read_text().replace("mtu=1500", "mtu=4000"))
        with self.assertRaisesRegex(ValueError, "wrong MTU"):
            ab.trial_result(folder)

    def test_reject_mismatched_runtime_and_incomplete_trials(self):
        rows = [ab.trial_result(fixture(self.root, trial)) for trial in ab.TRIALS]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            ab.compare(rows[:2])
        rows[-1]["runtime"]["entries"][ab.WORKERS[-1]]["apk_sha256"] = "0"*64
        with self.assertRaisesRegex(ValueError, "runtime"):
            ab.compare(rows)

    def test_reject_missing_samples_replacement_and_tun_drops(self):
        folder = fixture(self.root, ab.TRIALS[0])
        path = folder / "vless-resources.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertFalse(ab.measure(rows[10:], 300000, 180000, "tun0", 18)["coverage_passed"])
        rows[-1]["workers"][ab.WORKERS[0]]["start_ticks"] += 1
        with self.assertRaisesRegex(ValueError, "worker restarted"):
            ab.measure(rows, 300000, 180000, "tun0", 18)
        rows[-1]["workers"][ab.WORKERS[0]]["start_ticks"] -= 1
        rows[-1]["tun"]["rx"]["dropped"] = 1
        path.write_text("".join(json.dumps(s)+"\n" for s in rows))
        self.assertFalse(ab.trial_result(folder)["gates"]["tun"])

    def test_slow_eof_keeps_both_speed_measurements_and_complete_cpu(self):
        folder = fixture(self.root, ab.TRIALS[0])
        receipt = folder / "vless-receipt.json"
        dump(receipt, {**ab.read(receipt), "elapsed_ms": 182075})
        log = folder / "vless-device.log"
        log.write_text(log.read_text().replace("eofAtMs=480000", "eofAtMs=482070"))
        path = folder / "vless-resources.jsonl"
        end = json.loads(path.read_text().splitlines()[-1])
        end["guest_uptime_ms"] = 482021
        end.pop("tun")
        del end["workers"][ab.WORKERS[-1]]
        with path.open("a") as output:
            print(json.dumps(end), file=output)
        coverage = folder / "vless-resource-coverage.json"
        dump(coverage, {**ab.read(coverage), "samples": 38})
        r = ab.trial_result(folder)
        self.assertEqual(r["timing"]["eof_wait_ms"], 2070)
        self.assertEqual(r["timing"]["body_mbit_s"], 41.94304)
        self.assertFalse(r["full_elapsed_speed_passed"])
        self.assertTrue(all(r["gates"].values()))
        self.assertEqual(r["cpu_covered_ms"], 180000)
        self.assertEqual(r["full_operation"]["excluded_cpu_intervals"], 1)
        self.assertEqual(r["full_operation"]["cpu_incomplete_samples"][0]["offset_ms"], 182021)

    def test_slow_payload_fails_original_threshold_and_cannot_hide_behind_setup(self):
        folder = fixture(self.root, ab.TRIALS[0])
        receipt = folder / "vless-receipt.json"
        dump(receipt, {**ab.read(receipt), "elapsed_ms": 182000})
        log = folder / "vless-device.log"
        log.write_text(log.read_text().replace("480000", "482000"))
        self.assertFalse(ab.trial_result(folder)["gates"]["speed"])
        log.write_text(log.read_text().replace("bodyAtMs=300000", "bodyAtMs=301000"))
        r = ab.trial_result(folder)
        self.assertGreater(r["timing"]["body_mbit_s"], ab.MIN_MBIT_S)
        self.assertFalse(r["gates"]["speed"])

    def test_one_mib_and_read_gap_are_separate_and_progress_is_strict(self):
        folder = fixture(self.root, ab.TRIALS[0])
        log = folder / "vless-device.log"
        baseline = log.read_text()
        for duration in (999, 1000, 1780):
            with self.subTest(duration=duration):
                log.write_text(baseline.replace("longestBlockMs=260", f"longestBlockMs={duration}"))
                r = ab.trial_result(folder)
                self.assertEqual(r["gates"]["progress"], duration < 1000)
                self.assertEqual(r["timing"]["slowest_block"],
                                 dict(mib_number=80, offset_bytes=79*ab.MIB, duration_ms=duration,
                                      start_from_body_ms=15800, end_from_body_ms=15800+duration))
                self.assertEqual(r["timing"]["longest_read_gap"],
                                 dict(duration_ms=201, end_from_body_ms=15999, read_wait_ms=190,
                                      offset_bytes=79*ab.MIB, read_bytes=8192))
        log.write_text(log.read_text().replace("gapWaitMs=190", "gapWaitMs=202"))
        with self.assertRaisesRegex(ValueError, "read timings"):
            ab.trial_result(folder)

    def test_interior_missing_observation_keeps_independent_windows_and_fails_coverage(self):
        folder = fixture(self.root, ab.TRIALS[0])
        path = folder / "vless-resources.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        rows[7]["workers"] = {}
        rows[7].pop("tun")
        rows[-1]["workers"][ab.WORKERS[2]]["cpu_ticks"] += 150
        path.write_text("".join(json.dumps(s)+"\n" for s in rows))
        r = ab.trial_result(folder)
        self.assertFalse(r["gates"]["coverage"])
        self.assertFalse(r["gates"]["cpu"])
        self.assertEqual(r["excluded_cpu_intervals"], 2)
        self.assertEqual(r["cpu_covered_ms"], 170000)
        self.assertEqual([row["end_ms"] for row in r["windows"]][5:7], [30000, 45000])

    def test_historical_replay_does_not_invent_body_start_or_overwrite_original(self):
        original = self.root / "comparison.json"
        original.write_text("old evidence")
        for key in ab.TRIALS:
            folder = fixture(self.root, key)
            log = folder / "vless-device.log"
            obs = log.read_text().splitlines()[0]
            started = ab.read(folder / "vless-receipt.json")["started_ms"]
            stamp = datetime(2026, 12, 15, 15, 0)
            def at(delta):
                return (stamp + timedelta(seconds=delta)).strftime("%m-%d %H:%M:%S.%f")[:18]
            log.write_text(f"{at(0)} SustainedStart seconds=180 startAt={started} transport={ab.TRANSPORTS[0]}\n"
                           + "".join(f"{at(i*10-.01)} SustainedProgress verifiedBytes={i*50*ab.MIB}\n"
                                     for i in range(1, 19))
                           + obs + "\n" + f"{at(180)} OwnedVlessDone transport={ab.TRANSPORTS[0]} seconds=180 "
                           f"bytes={ab.BYTES} elapsedMs=180000 startedAtMs={started}\n")
            with self.assertRaisesRegex(ValueError, "monotonic"):
                ab.trial_result(folder)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(ab.report(self.root, replay=True))
        data = ab.read(self.root / "comparison-replay.json")
        self.assertEqual(data["errors"], [])
        self.assertFalse(data["passed"])
        self.assertEqual(original.read_text(), "old evidence")
        timing = data["trials"][0]["timing"]
        self.assertIsNone(timing["body_ms"])
        self.assertIsNone(timing["eof_wait_ms"])
        self.assertEqual(timing["last_850_mib_ms"], 170000)


if __name__ == "__main__":
    unittest.main()
