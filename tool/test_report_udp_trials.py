"""Regression checks for the cross-platform UDP measurement index."""
import csv
import tempfile
import unittest
from pathlib import Path

from report_udp_trials import mac_mode, paired, row, render


def trial(seconds=3600, **changes):
    count = seconds * 4096
    fields = dict(sent=count, unsent=0, duplicates=0, reordered=0, passed="True")
    data = dict(verified=count, missing=0, bad=0, speed=41.94304, gap=999.999,
                mean=20., peak=49.99, memory=55, windows=[49.98, 25.], rates=[41.8, 42.1])
    for key, value in changes.items():
        (fields if key in fields else data)[key] = value
    return row("example", "1", "test", fields, seconds, **data)


class TrialIndexTests(unittest.TestCase):
    def test_strict_boundaries_and_original_failures(self):
        for change, code in ((dict(peak=50.), "cpu"), (dict(peak=51., windows=[50.]), "cpu"),
                             (dict(scheduler_peak=50.), "cpu"), (dict(short_peak=50.), "cpu"),
                             (dict(speed=41.929999), "speed"), (dict(gap=1000.), "stall"),
                             (dict(reordered=1), "delivery"), (dict(bad=1), "delivery"),
                             (dict(tcp="200/TimeoutError/200"), "tcp"), (dict(passed="False"), "source"),
                             (dict(worker_gaps=1), "worker_coverage")):
            with self.subTest(change=change):
                self.assertIn(code, trial(**change)["flags"].split())
        self.assertNotIn("speed", trial(speed=41.93)["flags"].split())

    def test_aggregate_speed_does_not_hide_low_windows(self):
        result = trial(60, peak=100., windows=[45., 48.])
        self.assertIn("short", result["flags"].split())
        self.assertIn("cpu", result["flags"].split())
        self.assertEqual((result["cpu_full_peak_pct"], result["cpu_full_ge50"]), (48., 0))
        self.assertEqual((result["min_full_mbit_s"], result["full_below_41_93"]), (41.8, 1))
        self.assertEqual(next(csv.DictReader(render([result]).splitlines()))["etw_peak_pct"], "")

    def test_missing_and_unsent_are_distinct(self):
        result = trial(60, sent=245755, verified=245751, missing=4, unsent=5)
        self.assertEqual((result["missing"], result["unsent"]), (4, 5))
        self.assertIn("delivery", result["flags"].split())
        for change in (dict(missing=4), dict(sent=0), dict(speed=float("nan")), dict(windows=[51.]),
                       dict(rates=[]), dict(passed="unknown"), dict(scheduler_peak=float("inf"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                trial(**change)

    def test_reduced_queue_is_not_an_ordinary_trial(self):
        r = dict(mode="ipv4-read8")
        self.assertEqual(mac_mode(r), "ipv4-read8")
        limited = dict(r, group_comparison="spill-pressure", pressure64_enabled="True")
        self.assertEqual(mac_mode(limited), "ipv4-read8/pressure64")
        for bad in (dict(r, pressure64_enabled="True"), dict(limited, pressure64_enabled="False")):
            with self.assertRaises(ValueError):
                mac_mode(bad)

    def test_job_alone_is_not_a_mac_trial_id(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            fields = ["run", "arch", "mode"]
            table = "run,arch,mode\n1,arm64,ipv4\n1,x86_64,ipv4\n1,arm64,ipv6\n"
            (folder/"windows.csv").write_text(table)
            (folder/"trials.csv").write_text(table)
            self.assertEqual(len(list(paired(folder, "trials", "windows", fields))), 3)
            for path in ("trials", "windows"):
                (folder/(path+".csv")).write_text(table + "1,arm64,extra\n")
                with self.assertRaises(ValueError):
                    list(paired(folder, "trials", "windows", fields))
                (folder/(path+".csv")).write_text(table)


if __name__ == "__main__":
    unittest.main()
