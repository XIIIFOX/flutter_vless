import unittest

from report_udp_trends import block_summary


def fixture():
    trial = dict(platform="iPhone 13 Pro Max", trial="test", mode="one", flags="source cpu")
    rows = [dict(trial, start_s=str(i*60), end_s=str((i+1)*60), verified="245760",
                 mbit_s="41.94304", tcp_windows="0", worker_gap_windows="0",
                 cpu_pct="40", cpu_peak_pct="47", etw_pct="", etw_peak_pct="",
                 rss_mib="", peak_rss_mib="", private_mib="", go_alloc_bytes="",
                 go_gc_count=str(100+i)) for i in range(10)]
    return trial, rows


class TrendTests(unittest.TestCase):
    def test_keep_source_and_peak(self):
        trial, rows = fixture()
        rows[8].update(cpu_peak_pct="50.002144", worker_gap_windows="1")
        report = block_summary(trial,rows,[13,15],[1.75,2.25])
        self.assertEqual(report["flags"], "source cpu")
        self.assertEqual(report["peak_cpu_pct"], 50.002144)
        self.assertEqual(report["median_minute_cpu_pct"], 40)
        self.assertEqual(report["worker_gap_windows"], 1)
        self.assertIsNone(report["peak_rss_mib"])
        self.assertEqual(report["median_footprint_mib"], 14)
        self.assertEqual(report["median_go_live_mib"], 2)
        self.assertIsNone(report["median_go_alloc_mib"])

    def test_reject_inconsistent_coverage(self):
        for field in ("trial", "flags", "start_s", "etw_pct", "go_gc_count"):
            trial, rows = fixture()
            rows[3][field] = "1"
            with self.subTest(field=field), self.assertRaises(ValueError):
                block_summary(trial,rows,[13],[2])
