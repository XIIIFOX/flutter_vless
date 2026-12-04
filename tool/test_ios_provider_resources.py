import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from summarize_ios_provider_resources import FIELDS, load, summarize


def sample(seconds, *, pid=7, cpu=0, generation=1, ready=1, running=1, up=0, down=0):
    return [seconds * 10**9, pid, cpu, 16 * 2**20, generation, ready, running,
            up // 100, up, down // 1500, down]


class IOSProviderResourcesTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def snapshot(self, name, rows, incomplete=""):
        path = self.directory / name
        with path.open("w", newline="") as output:
            csv.writer(output).writerows([FIELDS, *rows])
            output.write(incomplete)
        return path

    def test_merges_usb_copies_and_reports_forwarding_and_inbound_pause(self):
        first = sample(10)
        second = sample(15, cpu=500_000, down=20_000_000, up=10_000)
        third = sample(20, cpu=1_000_000, down=20_000_000, up=20_000)
        fourth = sample(25, cpu=2_000_000, down=20_000_000, up=30_000)
        fifth = sample(30, cpu=2_100_000, down=20_000_000, up=30_000)
        earlier = self.snapshot("a.csv", [first, second], "20000000000,7")
        later = self.snapshot("b.csv", [first, second, third, fourth, fifth])
        report = summarize(load([later, earlier]), active_min_mbps=25.0)
        self.assertEqual(report["samples"], 5)
        self.assertEqual(report["process_cpu"]["mean_pct_one_core"], 10.5)
        self.assertEqual(report["active_cpu"], {
            "windows": 1, "seconds": 5.0, "mean_pct_one_core": 10.0, "peak_pct_one_core": 10.0,
        })
        self.assertEqual(report["phys_footprint_mib"]["peak"], 16)
        self.assertEqual(report["longest_zero_down_positive_up_seconds"], 10)
        self.assertEqual(report["idle_windows"], 1)
        self.assertEqual(report["tunnel_forwarded_bytes"], {"up_bytes": 30_000, "down_bytes": 20_000_000})

    def test_gaps_restarts_and_counter_resets_are_unknown(self):
        receipt = self.snapshot("a.csv", [
            sample(0, up=100), sample(5, cpu=1000, up=200),
            sample(15, cpu=1100, up=300), sample(20, cpu=1200, up=400),
            sample(25, cpu=1300, up=500), sample(30, pid=8, up=100),
            sample(35, pid=8, cpu=2000, generation=2, ready=0),
            sample(40, pid=8, cpu=3000, generation=2, ready=0),
            sample(45, pid=8, cpu=4000, generation=2, up=100, down=100),
            sample(50, pid=8, cpu=5000, generation=2),
        ])
        report = summarize(load([receipt]), active_min_mbps=25.0)
        self.assertEqual([window["status"] for window in report["windows"]], [
            "forwarding", "sample_gap", "forwarding", "forwarding", "transition",
            "transition", "forwarding_not_ready", "transition", "counter_reset",
        ])
        self.assertEqual(report["unknown_progress_windows"], 6)
        self.assertEqual(report["longest_zero_down_positive_up_seconds"], 10)
        self.assertEqual(report["process_cpu"]["seconds"], 45)
        self.assertEqual(report["transitions"][0], {"elapsed_seconds": 30, "pid": 8})
        self.assertEqual(report["tunnel_forwarded_bytes"], {"up_bytes": 300, "down_bytes": 0})

    def test_rejects_malformed_snapshot_or_conflicting_sample(self):
        original = self.snapshot("a.csv", [sample(0), sample(5)])
        conflicting = self.snapshot("b.csv", [sample(5, cpu=10)])
        with self.assertRaisesRegex(ValueError, "conflicting samples"):
            load([original, conflicting])
        malformed = self.snapshot("c.csv", [sample(5, ready=2)])
        with self.assertRaisesRegex(ValueError, "invalid forwarding state"):
            load([original, malformed])

    def test_rejects_process_cpu_counter_regression(self):
        receipt = self.snapshot("a.csv", [sample(0, cpu=100), sample(5, cpu=10)])
        with self.assertRaisesRegex(ValueError, "process CPU counter decreased"):
            summarize(load([receipt]), active_min_mbps=25.0)


if __name__ == "__main__":
    unittest.main()
