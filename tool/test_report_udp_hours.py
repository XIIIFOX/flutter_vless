"""Unit tests for sustained UDP minute tables."""
import unittest
from pathlib import Path
from report_udp_hours import phone_minutes
from report_udp_trials import added_phones

from report_udp_hours import summarize


def run(platform="windows-2025"):
    return dict(trial="example", platform=platform, mode="test", flags="source delivery", etw_peak_pct=75.0)


def win(**changes):
    values = dict(seconds=5, process_cpu_pct=10, schedule_ms=5000, schedule_cpu_pct=20, verified=20480,
                  wave="0", rss_mib=55, private_mib=70, xray_zero_ticks="False", tun2socks_zero_ticks="False")
    return dict(values, **changes)


class MinuteTests(unittest.TestCase):
    def test_phone_minutes_use_real_packets_and_do_not_clip_boundary_cpu(self):
        extra = Path(__file__).resolve().parents[1]/"doc/release/evidence/udp-progress-2026-12-16"
        journals = {}
        trials = {r["trial"]:r for r in added_phones(extra,set(),journals)}
        samples,side = journals["s41"]
        rows = list(phone_minutes(trials["s41"],samples,side))
        self.assertEqual(len(rows),3)
        self.assertEqual(sum(r["verified"] for r in rows),737280)
        self.assertTrue(all(r["flags"] == "short" and r["mbit_s"] == 41.94304 for r in rows))
        self.assertLess(sum(r["sampled_s"] for r in rows),180)
        self.assertTrue(all(r["rss_mib"] is None and r["cpu_1s_peak_pct"] is None for r in rows))
        self.assertEqual([r["go_gc_count"] for r in rows],["41","73","105"])
        # A crossing interval affects both peak checks. The mean is based
        # solely on complete CPU samples inside each 60-second bucket.
        crossing = next(b for b in side["brackets"] if float(b["start_s"])<60<float(b["end_s"]))
        crossing.update(cpu="52.125",missed_at_edges="1")
        side["minutes"].append(dict(trial="s41",minute="4",tail="True",sent="1",received="1",mbit_s=""))
        changed = list(phone_minutes(trials["s41"],samples,side))
        self.assertEqual([r["cpu_pct"] for r in rows],[r["cpu_pct"] for r in changed])
        self.assertEqual([r["worker_gap_windows"] for r in changed],[1,1,0])
        self.assertEqual([r["cpu_peak_pct"] for r in changed[:2]],[52.125,52.125])

    def test_wave_retained_and_process_time_distinct_from_scheduler(self):
        rows = [win() for _ in range(12)]
        rows[-1] = win(seconds=6, schedule_ms=5250, process_cpu_pct=80, schedule_cpu_pct=75,
                       wave="3", rss_mib=95, verified=18000, xray_zero_ticks="True")
        t = summarize(run(), rows, 0, counters={"seconds":13, "alloc":456, "numgc":33})
        self.assertEqual(t["verified"], 11*20480 + 18000)
        self.assertEqual(t["flags"], "source delivery")
        self.assertEqual((t["tcp_windows"], t["worker_gap_windows"], t["quiet_windows"]), (1, 1, 11))
        self.assertAlmostEqual(t["cpu_pct"], (55*10 + 6*80)/61)
        self.assertAlmostEqual(t["etw_pct"], (55*20 + 5.25*75)/60.25)
        self.assertEqual((t["cpu_peak_pct"], t["etw_peak_pct"], t["peak_rss_mib"]), (80, 75, 95))
        self.assertEqual(t["quiet_us_per_packet"], 20*5000*10/20480)
        self.assertAlmostEqual(t["mbit_s"], (11*20480 + 18000) * 1280*8/61e6)
        self.assertEqual((t["go_sample_s"], t["go_alloc_bytes"], t["go_gc_count"]), (13, 456, 33))

    def test_do_not_synthesize_windows_cpu_or_empty_delivery(self):
        windows = [win(verified=0)] * 12
        for etw in (None, 20):
            t = summarize(dict(run(), etw_peak_pct=etw), windows, 0)
            self.assertEqual((t["verified"], t["zero_payload_windows"], t["quiet_windows"]), (0, 12, 0))
            self.assertIsNone(t["quiet_us_per_packet"])
            self.assertEqual(t["etw_pct"], etw)
        with self.assertRaises(ValueError):
            summarize(run(), windows[:-1], 0)

    def test_android_retains_short_spike_and_uses_nanoseconds(self):
        trial = dict(run("Android emulator"), etw_peak_pct=None)
        block = [dict(elapsed_ns=5_000_000_000, cpu_pct=10, verified=20480, rss_mib=56)]*24
        fine = [dict(cpu_pct=12)]*119 + [dict(cpu_pct=52)]
        t = summarize(trial, block, 12, ticks=fine)
        self.assertEqual((t["cpu_pct"], t["cpu_1s_peak_pct"], t["start_s"], t["end_s"]), (10, 52, 60, 120))
        self.assertEqual(t["quiet_us_per_packet"], 10*5*10000/20480)
        self.assertIsNone(t["go_alloc_bytes"])
        self.assertIsNone(t["worker_gap_windows"])
        self.assertIsNone(t["etw_pct"])
        with self.assertRaises(ValueError):
            summarize(trial, block, 12, ticks=fine[:-1])

    def test_android_excludes_overlapping_tails_only_from_quiet_cost(self):
        trial = dict(run("Android emulator"), etw_peak_pct=None)
        base = dict(elapsed_ns=5_000_000_000, cpu_pct=10, verified=20480, rss_mib=56,
                    wave="0", tcp_overlap=False)
        # A delayed FIN can fall in the next minute even with no new TCP attempts.
        block = [dict(base) for _ in range(24)]
        block[11].update(wave="1", tcp_overlap=True, cpu_pct=20)
        block[12].update(tcp_overlap=True, cpu_pct=35, verified=20000)
        ticks = [dict(cpu_pct=12)]*120
        begin = summarize(trial, block, 0, ticks=ticks)
        end = summarize(trial, block, 12, ticks=ticks)
        for r in (begin,end):
            self.assertEqual((r["tcp_windows"],r["quiet_windows"]), (1,11))
            self.assertEqual(r["quiet_us_per_packet"],10*5*10000/20480)
        self.assertEqual(end["verified"], 11*20480+20000)
        self.assertEqual(end["cpu_peak_pct"],35)


if __name__ == "__main__":
    unittest.main()
