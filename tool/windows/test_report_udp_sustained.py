"""Synthetic-only negative controls. Never export these rows as device evidence."""
import unittest

import report_udp_sustained as report
from test_runtime_udp_sustained import receipt


def data(seconds=180):
    d = receipt(seconds)
    count = seconds // 5
    def sample(i):
        worker = dict(pid=4, rss_bytes=(5+i)*1024**2, private_bytes=1024, handles=20, threads=2)
        return dict(seconds=i*5., payload_bytes=i*5*4096*1280,
                    processes={"xray": worker, "tun2socks": dict(worker, pid=5)})
    d.update(load_minutes=seconds//60, arm="B", transport="udp-ipv4", head="test", tun_sha256="test",
             hashes=report.ab.PINNED, gomaxprocs=dict(expected="1", inherited=True),
             cleanup=dict(policy_filters=0, workers_remaining=[], capture_routes_and_addresses_clear=True),
             samples={"udp": [sample(i) for i in range(count+1)], "post_load_idle": [sample(0)]})
    d["concurrent"]["transport"] = report.load.TCP
    for w in d["concurrent"]["waves"]:
        w.update(started_s=w["offset"]+.01, flows=[dict(duration_ms=320.)]*200)
    d["receive_buffer"].update(status="ok", before=131072, requested=524288, burst=32, family=4)
    d["origin_socket"].update(requested=524288, xray_readback=None)
    u = d["udp"]
    u.update(unsent=0, duplicates=0, reordered=0, bad=0, planned=seconds*4096, measured_s=seconds,
             max_send_gap_ms=3., max_verification_gap_ms=8., first_in_group_p99_ms=6.,
             received_mbps=41.94304, mean_cpu_pct=45., peak_cpu_pct=56.)
    u["origin"].update(before_counter_missing=0, after_counter_missing=0)
    u["schedule"].update(valid=True, lost_events=0)
    for w in u["schedule"]["windows"]:
        w.update(ms=5000, xray_ms=1000, tun2socks_ms=500, cpu_pct=30.)
    for w in u["windows"]:
        w.update(seconds=5, cpu_pct=45., cpu_covered=True, sent=20480, verified=20480,
                 workers={role: dict(cycles=1, zero_ticks_with_cycles=False, cpu_seconds=1.125)
                          for role in report.ROLES})
    u["checks"]["cpu"] = False
    d["passed"] = report.load.assess(d, seconds)
    return d


class Tables(unittest.TestCase):
    def test_synthetic_hour_and_shorter_controls(self):
        for seconds in (180,3600):
            summary, windows, go, waves = report.tables(data(seconds), "1", "windows-2022")
            self.assertEqual(len(windows), seconds//5)
            self.assertEqual(len(go), len(report.load.stats_times(seconds))+3)
            self.assertEqual(len(waves), 3)
            self.assertEqual(summary[0]["etw_mean"], 30.)
            self.assertEqual(summary[0]["failures"], "cpu")
            self.assertFalse(summary[0]["passed"])
            self.assertEqual(windows[-1]["rss_mib"], 2*(seconds//5 + 5))
            self.assertEqual({w["wave"] for w in windows}, {0, 1, 2, 3})

    def test_portable_arm_has_no_diagnostic_queue_file(self):
        import runtime_udp_portable
        for seconds in (180, 3600):
            d = data(seconds)
            del d["receive_buffer"]
            del d["udp"]["checks"]["receive_buffer"]
            d["portable"] = dict(arms={"B": dict(tun_sha256=d["tun_sha256"])}, runtime_socket_readback=False,
                                 tests=list(runtime_udp_portable.TESTS))
            self.assertFalse(report.load.assess(d, seconds))  # Existing raw CPU failure.
            self.assertTrue(d["udp"]["checks"]["portable_build"])
            summary, *_ = report.tables(d, "3", "windows-2022")
            self.assertEqual(summary[0]["worker"], "portable")
            d["portable"]["tests"] = []
            with self.assertRaises(ValueError):
                report.tables(d, "3", "windows-2022")

    def test_incomplete_scheduler_does_not_report_cpu(self):
        d = data()
        u = d["udp"]
        u["schedule"]["lost_events"] = 1
        u["checks"].update(scheduler_coverage=False, scheduler_cpu=False)
        report.load.assess(d, 180)
        summary, windows, _, _ = report.tables(d, "2", "windows-2025")
        self.assertIsNone(summary[0]["etw_peak"])
        self.assertIsNone(windows[0]["schedule_cpu_pct"])
        self.assertGreater(windows[0]["process_cpu_pct"], 0)

    def test_inconsistent_totals_are_rejected(self):
        for field in ("missing", "verified", "received_mbps"):
            d = data()
            d["udp"][field] += 1
            with self.assertRaises(ValueError):
                report.tables(d, "1", "windows-2025")
        d = data()
        d["samples"]["udp"][5]["processes"]["xray"]["pid"] += 1
        with self.assertRaises(ValueError):
            report.tables(d, "1", "windows-2025")


if __name__ == "__main__":
    unittest.main()
