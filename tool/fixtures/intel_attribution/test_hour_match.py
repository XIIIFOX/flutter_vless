"""Offline checks for Mac UDP pair selection, alignment and edge retention."""
import contextlib
import io
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from hour_match import analyze, decorate, events, match, pairs
from test_soak_peak import tick
from test_udp_soak import fixture
from udp_soak import report
from udp_video import measure


def sequence(factor="reads"):
    rows = [tick(i, start_s=i-1, end_s=i, reads=.2, heads=.05, cost=300, work_samples=0)
            for i in range(1, 121)]
    for sample in (70, 80, 90, 91, 92, 93, 100, 110):
        rows[sample-1]["work_samples"] = 4
    for sample in (70, 80, 100, 110):
        high = sample > 90
        d = rows[sample-1]
        d["cpu_pct"] = 45 if high else 20
        if factor == "reads":
            d["reads"] = .4 if high else .1
        else:
            d["cost"] = d["socket_us"] = d["hash_us"] = 600 if high else 100
    return rows


class HourMatchTests(unittest.TestCase):
    def test_pairs_disjoint_and_independent_of_cpu(self):
        for kind in ("reads", "cost"):
            rows = sequence(kind)
            picked = pairs(rows, kind)
            self.assertEqual(len(picked), 2)
            self.assertEqual(len({i for pair in picked for i in pair}), 4)
            self.assertEqual(match(rows, kind)["cpu_shift"][0]["median"], 25)
            for r in rows:
                r["cpu_pct"] = 100-r["cpu_pct"]
            self.assertEqual(pairs(rows, kind), picked)
            self.assertEqual(match(rows, kind)["common_shift"][0]["median"], -25)

    def test_both_rates_gc_host_and_minutes(self):
        for changes in (dict(sent=4300), dict(received=4300), dict(cycles=1), dict(late_overlap_ms=151),
                        dict(hash_us=481), dict(socket_us=361), dict(reader_context="after"), dict(spill_sent=1)):
            rows = sequence()
            for i in (99, 109):
                rows[i].update(changes)
            self.assertEqual(pairs(rows, "reads"), [], changes)
        rows = sequence()
        for i in (99, 109):
            rows[i].update(hash_us=480, socket_us=360)
        self.assertEqual(len(pairs(rows, "reads")), 2)
        rows = sequence("cost")
        for i in (99, 109):
            rows[i]["heads"] += .021
        self.assertEqual(pairs(rows, "cost"), [])
        rows = sequence()
        for i in (99, 109):
            rows[i]["sample"] += 60
        self.assertEqual(pairs(rows, "reads"), [])
        with self.assertRaisesRegex(ValueError, "misnumbered"):
            match(rows, "reads")

    def test_shift_control_fixed_cohort_and_no_wrap(self):
        rows = sequence()
        rows[114].update(state="end", dt=.002, cpu_pct=92)
        result = match(rows, "reads")
        self.assertEqual(result["cpu_shift"][0]["n"], 2)
        self.assertEqual(result["cpu_shift"][5], dict(n=1, median=0, positive=0))
        self.assertTrue(all(v["n"] == 1 for v in result["common_shift"].values()))
        rows[104]["end_s"] += .2
        result = match(rows, "reads")
        self.assertIsNone(result["cpu_shift"][5])
        self.assertIsNone(result["common_shift"][0])
        # Sample 105 is +5 for 100 and -5 for 110.
        self.assertEqual(result["cpu_shift"][-5]["n"], 1)
        self.assertEqual(result["cpu_shift"][-1]["n"], 2)

    def test_ticker_overlap_and_gather_high_water_mark(self):
        rows = [tick(i, read8_packets=80, queue_heads=5) for i in (1, 2)]
        frames = [dict(time=i, go=dict(read8_calls=16*i, read8_multi=12*i, group_scalar=4*i,
                       mb_one=4*i, mb_eight_plus=i, queue_empty=5*i, gather_calls=4*i,
                       gather_joined=3*i, gather_max=80000 if i else 0)) for i in range(3)]
        late = [dict(kind="late_tick", due=.98, to=1.02), dict(kind="late_tick", due=1.1, to=1.2)]
        retry = dict(gather_calls=8, gather_joined=6, gather_max=80000)
        decorate(rows, frames, late, retry)
        self.assertAlmostEqual(rows[0]["late_overlap_ms"], 20)
        self.assertAlmostEqual(rows[1]["late_overlap_ms"], 120)
        self.assertEqual(rows[0]["new_max_ns"], 80000)
        self.assertIsNone(rows[1]["new_max_ns"])
        self.assertEqual(rows[1]["initial_singletons_approx"], 7)
        with self.assertRaisesRegex(ValueError, "ticker"):
            decorate(rows, frames, late[::-1], retry)

    def test_fractional_tail_exact_threshold_and_bin_boundaries(self):
        rows = [tick(1, start_s=0, end_s=1, cpu_pct=49.999999),
                tick(2, start_s=1, end_s=2, cpu_pct=50),
                tick(3, start_s=2, end_s=2.001, cpu_pct=80, state="end", dt=.001)]
        windows = [dict(window=1, seconds=2, elapsed_s=2, remaining_cpu_pct=45,
                        max_gap_ms=200, max_send_gap_ms=20),
                   dict(window=2, seconds=.001, elapsed_s=2.001, remaining_cpu_pct=80,
                        max_gap_ms=0, max_send_gap_ms=0)]
        bins = [1]*10 + [2] + [4]*8 + [3, 0]
        total = dict(sent_by_100ms=bins, received_by_100ms=bins)
        full, tail = events(rows, windows, total)
        self.assertEqual((full["sample"], full["window"], full["full_bins"]), (2, 1, 10))
        self.assertEqual(full["min_received_100ms"], 2)
        self.assertEqual((tail["window"], tail["full_bins"], tail["min_received_100ms"]), (2, 0, None))
        rows[1].update(start_s=math.nextafter(1., math.inf), end_s=math.nextafter(2., 0.))
        part = next(events(rows, windows, total))
        self.assertEqual((part["full_bins"], part["min_sent_100ms"]), (8, 4))

    def test_shift_that_hits_opposite_anchor_is_not_an_independent_control(self):
        rows = sequence()
        for i, j in ((99, 74), (109, 84)):
            for key in ("work_samples", "cpu_pct", "reads"):
                rows[i][key], rows[j][key] = rows[j][key], rows[i][key]
        result = match(rows, "reads")
        self.assertEqual(result["cpu_shift"][0]["n"], 2)
        self.assertTrue(all(v is None for v in result["common_shift"].values()))

    def test_enabled_gather_and_replayed_receipt(self):
        profile = "credit-pilot-gather-ipv6"
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), patch.dict(
                os.environ, dict(FV_UDP_CHANNELS="true", FV_SENDER_TRACE="true", FV_SENDER_SLICES="true",
                                 FV_QUEUE_RELIEF=profile), clear=True):
            folder = Path(tmp)
            fixture(folder, family="ipv6")
            (folder/"runner.txt").write_text("arm64\n")
            log = folder/"fanout-video-ipv6-guard.log"
            lines = log.read_text().splitlines()
            for i, line in enumerate(lines):
                if not line.startswith("FV_SPIKE="):
                    continue
                frame = json.loads(line[9:])
                n = frame["verified"]//4096
                frame["go"].update(gather_enabled=True, gather_calls=n, gather_joined=n, gather_extra=n*7,
                                   gather_ns=n*70000, gather_max=70000 if n else 0)
                lines[i] = "FV_SPIKE=" + json.dumps(frame)
            log.write_text("\n".join(lines))
            self.assertTrue(measure(folder, False, drain=True, recovery=True))
            self.assertTrue(report(folder, profile))
            data = analyze(folder)
            self.assertEqual(data["gather"]["gather_joined"], 180)
            self.assertEqual(data["events"][0]["initial_singletons_approx"], 1)
            path = folder/"fanout-soak.json"
            saved = json.loads(path.read_text())
            saved["gather"]["gather_joined"] -= 1
            path.write_text(json.dumps(saved))
            with self.assertRaisesRegex(ValueError, "gather receipt"):
                analyze(folder)

    def test_replay_incomplete_clock_and_hash(self):
        profile = "credit-pilot-ipv4"
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), patch.dict(
                os.environ, dict(FV_UDP_CHANNELS="true", FV_SENDER_TRACE="true", FV_SENDER_SLICES="true",
                                 FV_QUEUE_RELIEF=profile), clear=True):
            folder = Path(tmp)
            fixture(folder)
            (folder/"runner.txt").write_text("x86_64\n")
            self.assertTrue(measure(folder, False, drain=True, recovery=True))
            self.assertTrue(report(folder, profile))
            self.assertTrue(analyze(folder)["complete_clock"])
            log = folder/"fanout-video-ipv4-guard.log"
            log.write_text("\n".join(line for line in log.read_text().splitlines()
                           if not line.startswith("FV_SPIKE=") or json.loads(line[9:])["time"] != 12))
            with self.assertRaisesRegex(ValueError, "source hash"):
                analyze(folder)
            self.assertTrue(measure(folder, False, drain=True, recovery=True))
            self.assertFalse(report(folder, profile))
            result = analyze(folder)
            self.assertFalse(result["complete_clock"] or result["source_passed"])
            self.assertTrue(result["events"])
            self.assertIsNone(result["fragmentation"])
            self.assertIsNone(result["fixed_cost"])


if __name__ == "__main__":
    unittest.main()
