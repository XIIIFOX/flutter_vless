"""Offline regressions for the API 35 same-emulator MTU trials."""
import contextlib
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
    transport = ab.TRANSPORTS[0]
    dump(folder / "summary.json", dict(passed=True, emulator="emulator-5554",
                                      checks=[dict(name="local-vless-soak", passed_tests=1, skipped_tests=0)]))
    dump(folder / "published-runtime.json", dict(tun_diagnostic_overlay=False, abi="x86_64", version="26.11.9-protect2",
                                                 entries={w: {"apk_sha256": "f"*64} for w in ab.WORKERS[1:]},
                                                 consumer="c"*40, aar_sha256="b"*64))
    dump(folder / "vless-receipt.json", dict(transport=transport, seconds=180, requested_underlay="wifi",
                                            verified_bytes=900 * ab.MIB, started_ms=start, elapsed_ms=180000,
                                            head="a"*40))
    (folder / "vless-device.log").write_text(f"MtuTrial id={trial} name=tun0 index=18 mtu={mtu} "
                                            f"longestBlockMs=260 startedAtMs={start}\n")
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
        with self.assertRaisesRegex(ValueError, "coverage"):
            ab.measure(rows[10:], 300000, 180000, "tun0", 18)
        rows[-1]["workers"][ab.WORKERS[0]]["start_ticks"] += 1
        with self.assertRaisesRegex(ValueError, "worker restarted"):
            ab.measure(rows, 300000, 180000, "tun0", 18)
        rows[-1]["workers"][ab.WORKERS[0]]["start_ticks"] -= 1
        rows[-1]["tun"]["rx"]["dropped"] = 1
        path.write_text("".join(json.dumps(s)+"\n" for s in rows))
        self.assertFalse(ab.trial_result(folder)["gates"]["tun"])


if __name__ == "__main__":
    unittest.main()
