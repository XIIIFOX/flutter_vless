"""Offline checks. No sockets, process inspection, or Windows services needed."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import runtime_udp_worker_ab as ab


def synthetic_run(probe, directory, report, psutil, minutes, rate, stalls, transport, *,
                  udp_downlink, udp_trial):
    assert minutes == 1 and rate == 4096 and not stalls and transport is None
    assert udp_downlink in ("udp-ipv4", "udp-ipv6")
    assert udp_downlink == report["transport"]
    report["cleanup"] = dict(policy_filters=0, workers_remaining=[])
    report["payload_bytes"] = 314572800
    report["udp"] = dict(limited=False, sent=245760, origin={"datagrams": 245760},
        verified=245760, missing=0, timeline={"missing_ids": 0}, received_mbps=41.94,
        checks={"cpu": True}, cycles={}, max_send_gap_ms=12, max_verification_gap_ms=15,
        mean_cpu_pct=18, peak_cpu_pct=30, peak_worker_rss_bytes=20000000)


class WorkerTrialTest(unittest.TestCase):
    def setUp(self):
        self.trial = ab.Trial(2, "udp-ipv6", "B", lambda pid: pid * 99)

    def test_trial_environment_scoped_and_inheritance_observed(self):
        control = ab.Trial(1, "udp-ipv4", "A", None)
        with patch.dict(os.environ, {"GOMAXPROCS": "6"}):
            self.assertNotIn("GOMAXPROCS", control.environment())
            self.assertEqual(self.trial.environment()["GOMAXPROCS"], "1")
            self.assertEqual(os.environ["GOMAXPROCS"], "6")
        workers = {name: Mock() for name in ab.ROLES}
        for worker in workers.values():
            worker.environ.return_value = {"GOMAXPROCS": "1", "other": "never-record"}
        report = {}
        self.trial.record(workers, report)
        self.assertTrue(report["gomaxprocs"]["inherited"])
        self.assertFalse(report["gomaxprocs"]["active_runtime_verified"])
        self.assertNotIn("never-record", json.dumps(report))
        workers["xray"].environ.return_value = {"GOMAXPROCS": "unknown-value"}
        self.trial.record(workers, report)
        self.assertFalse(report["gomaxprocs"]["inherited"])
        self.assertNotIn("unknown-value", json.dumps(report))

    def test_sample_tracks_both_workers(self):
        row = dict(processes={"xray": {"pid": 7}, "tun2socks": {"pid": 9}, "runtime_probe": {"pid": 42}})
        with patch.object(ab.soak, "sample", return_value=row):
            processes = self.trial.sample({}, 0, 0)["processes"]
        self.assertEqual(processes["xray"]["cycles"], 693)
        self.assertEqual(processes["tun2socks"]["cycles"], 891)
        self.assertNotIn("cycles", processes["runtime_probe"])

    def test_cycles_read_64_bits_and_close_handles_on_failure(self):
        reader = ab.ProcessCycles.__new__(ab.ProcessCycles)
        reader.open = Mock(return_value=4)
        reader.close = Mock(return_value=True)

        def query(handle, pointer):
            pointer._obj.value = 2 ** 48
            return True

        reader.query = query
        self.assertEqual(reader(123), 2 ** 48)
        reader.open.assert_called_once_with(0x1000, False, 123)
        reader.close.assert_called_once_with(4)
        reader.close.reset_mock()
        reader.query = Mock(side_effect=OSError("test failure"))
        with self.assertRaises(OSError):
            reader(123)
        reader.close.assert_called_once_with(4)

    def test_cycles_do_not_overwrite_zero_cpu(self):
        rows = [dict(sample_ms=0.1, processes={name: dict(pid=i, cpu_seconds=0, cycles=10)
                     for i, name in enumerate(ab.ROLES)}) for _ in range(2)]
        rows[1]["processes"]["xray"]["cycles"] += 500
        rows[1]["processes"]["tun2socks"].update(cycles=210, cpu_seconds=0.125)
        result = dict(checks={"cpu_coverage": True}, windows=[dict(verified=100, end_s=5, cpu_pct=2.5)])
        report = dict(samples={"udp": rows}, udp=result, gomaxprocs={"inherited": True})
        self.trial.finish(report)
        self.assertEqual(result["cycles"]["zero_tick_windows"], {"xray": [5], "tun2socks": []})
        self.assertEqual(result["cycles"]["per_verified"], 7)
        self.assertEqual(result["windows"][0]["cpu_pct"], 2.5)
        self.assertFalse(result["checks"]["worker_cpu_coverage"])
        self.assertTrue(result["checks"]["cycle_coverage"])
        rows[1]["processes"]["tun2socks"]["cycles"] = 10
        self.trial.finish(report)
        self.assertFalse(result["checks"]["cycle_coverage"])
        rows[1]["processes"]["xray"]["pid"] += 10
        with self.assertRaises(AssertionError):
            self.trial.finish(report)


@patch.dict(os.environ, {"GITHUB_SHA": "abc"})
@patch.object(ab, "hashes", return_value=dict(ab.PINNED, probe="test"))
class SequenceTest(unittest.TestCase):
    def test_sequence_and_unique_receipts(self, hashes):
        with tempfile.TemporaryDirectory() as tmp, patch.object(ab.soak, "run", synthetic_run):
            summary = ab.compare(Path(tmp), None, None)
            self.assertTrue(summary["passed"])
            for family in ("udp-ipv4", "udp-ipv6"):
                self.assertEqual([x["arm"] for x in summary["trials"] if x["transport"] == family], list("ABBA"))
            self.assertEqual(len(list(Path(tmp).glob("udp-ab-*-results.json"))), 8)
            self.assertEqual(json.loads((Path(tmp) / "ab-results.json").read_text()), summary)

    def test_no_retry_or_dropping_bad_windows(self, hashes):
        def fake(*args, **kwargs):
            synthetic_run(*args, **kwargs)
            result = args[2]["udp"]
            if kwargs["udp_trial"].name.startswith("udp-ab-01"):
                result["origin"]["datagrams"] -= 1
            if kwargs["udp_trial"].name.startswith("udp-ab-02"):
                result["checks"]["cpu"] = False
            if kwargs["udp_trial"].name.startswith("udp-ab-03"):
                result["limited"] = True

        with tempfile.TemporaryDirectory() as tmp, patch.object(ab.soak, "run", fake):
            summary = ab.compare(Path(tmp), None, None)
            self.assertFalse(summary["passed"])
            self.assertEqual([x["passed"] for x in summary["trials"]], [False] * 3 + [True] * 5)

    def test_abort_after_cleanup_failure(self, hashes):
        def fake(*args, **kwargs):
            synthetic_run(*args, **kwargs)
            args[2]["cleanup"]["policy_filters"] = 1

        with tempfile.TemporaryDirectory() as tmp, patch.object(ab.soak, "run", fake):
            with self.assertRaises(AssertionError):
                ab.compare(Path(tmp), None, None)
            summary = json.loads((Path(tmp) / "ab-results.json").read_text())
            self.assertFalse(summary["passed"])
            self.assertEqual(len(summary["trials"]), 1)

    def test_runtime_changes_are_fatal(self, hashes):
        hashes.side_effect = [ab.PINNED, {}]
        with tempfile.TemporaryDirectory() as tmp, patch.object(ab.soak, "run") as run:
            with self.assertRaises(AssertionError):
                ab.compare(Path(tmp), None, None)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
