"""Synthetic, locally generated receipts only. No ETW session is started."""
from copy import deepcopy
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import report_udp_seconds as export
import runtime_udp_schedule as schedule
from test_report_udp_sustained import data


def pilot(first_cpu=(1., 1.)):
    d = data(first_cpu=first_cpu)
    samples = d["samples"]["udp"]
    for row in samples:
        row["scheduler_counter"] *= 10  # 1000 Hz
    samples[1]["scheduler_counter"] += 1
    samples[-1]["scheduler_counter"] += 1
    u = d["udp"]
    bins = [dict(begin=i*1000, end=(i+1)*1000, xray_ticks=200, tun2socks_ticks=100)
            for i in range(180)]
    bins.append(dict(begin=180000, end=180001, xray_ticks=1, tun2socks_ticks=1))
    parts = deepcopy(bins)
    parts[5:6] = [dict(begin=5000, end=5001, xray_ticks=1, tun2socks_ticks=0),
                  dict(begin=5001, end=6000, xray_ticks=199, tun2socks_ticks=100)]
    u["schedule_seconds"] = dict(frequency=1000, first=100000, bins=bins, intersections=parts)
    for index, ms, x, t in ((0, 5001, 1001, 500), (1, 4999, 999, 500), (-1, 5001, 1001, 501)):
        u["schedule"]["windows"][index].update(ms=ms, xray_ms=x, tun2socks_ms=t, cpu_pct=100.*(x+t)/ms)
    u["checks"].update(scheduler_second_coverage=True, scheduler_second_cpu=True)
    return d


class SecondGrid(unittest.TestCase):
    def test_fractional_edges_and_drain_are_auditable(self):
        d = pilot()
        rows = export.rows(d, "7", "windows-2025")
        self.assertEqual(len(rows), 181)
        self.assertEqual(sum(r["duration_ticks"] for r in rows), 180001)
        self.assertEqual(sum(r["xray_ticks"] for r in rows), 36001)
        self.assertEqual(sum(r["tun2socks_ticks"] for r in rows), 18001)
        self.assertTrue(all(r["cpu_pct"] == 30. and r["full"] and r["eligible"] for r in rows[:-1]))
        self.assertEqual((rows[5]["first_5s_window"], rows[5]["last_5s_window"]), (1, 2))
        self.assertEqual((rows[10]["first_5s_window"], rows[10]["last_5s_window"]), (3, 3))
        tail = rows[-1]
        self.assertEqual(tail["duration_ticks"], 1)
        self.assertEqual(tail["cpu_pct"], 200.)
        self.assertTrue(tail["passed"] and tail["ge50"])
        self.assertFalse(tail["eligible"] or tail["full"])
        # If completion is late, the same fractional bin cannot be dropped.
        d["udp"]["measured_s"] = 180.001
        rows = schedule.second_rows(d["udp"], d["samples"]["udp"], 1000)
        self.assertTrue(rows[-1]["eligible"])
        self.assertFalse(schedule.second_checks(rows)["scheduler_second_cpu"])

    def test_subwindow_exact_threshold_and_missing_worker(self):
        for delta, covered in ((199, True), (200, True), (-200, False)):
            d = pilot()
            u = d["udp"]
            for key in ("bins", "intersections"):
                rows = u["schedule_seconds"][key]
                rows[0]["xray_ticks"] += delta
                rows[1]["xray_ticks"] -= delta
                if delta == 200:
                    # Preserve positive ticks on both workers in every bin.
                    rows[1]["xray_ticks"] += 1
                    rows[2]["xray_ticks"] -= 1
            if delta != 199:
                with self.assertRaisesRegex(ValueError, "inconsistent scheduler_second"):
                    export.rows(d, "8", "windows-2022")
                u["checks"].update(scheduler_second_coverage=covered, scheduler_second_cpu=False)
                d["passed"] = False
            rows = export.rows(d, "8", "windows-2022")
            self.assertTrue(u["checks"]["scheduler_cpu"])
            self.assertEqual(rows[0]["ge50"], delta == 200)
            self.assertEqual(rows[0]["passed"], delta == 199)

    def test_corruptions_fail_even_if_combined_cpu_is_unchanged(self):
        for change in (
                lambda d: d.update(frequency=1001),
                lambda d: d.update(first=100001),
                lambda d: d["bins"].pop(),
                lambda d: d["bins"][0].update(xray_ticks=200.),
                lambda d: d["bins"][0].update(xray_ticks=199, tun2socks_ticks=101),
                lambda d: d["intersections"][5].update(xray_ticks=True),
                lambda d: d["intersections"][5].update(end=5002),
                lambda d: d["intersections"][5].update(xray_ticks=0, tun2socks_ticks=1),
                lambda d: d["intersections"].pop(5),
                lambda d: d["intersections"].append(None)):
            d = pilot()
            change(d["udp"]["schedule_seconds"])
            with self.assertRaises(ValueError):
                export.rows(d, "9", "windows-2025")

    def test_no_legacy_inference_or_gate_removal(self):
        # Legacy receipts remain valid at 5 s only.
        with self.assertRaisesRegex(ValueError, "No verified 1 s"):
            export.rows(data(first_cpu=(1., 1.)), "10", "windows-2022")
        d = pilot()
        del d["udp"]["checks"]["scheduler_second_cpu"]
        with self.assertRaisesRegex(ValueError, "scheduler_second_cpu"):
            export.rows(d, "10", "windows-2022")
        d = pilot()
        del d["udp"]["schedule_seconds"]
        with self.assertRaisesRegex(ValueError, "missing 1 s"):
            export.rows(d, "10", "windows-2022")

    def test_csv_retains_failed_process_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            source = path / "test.json"
            source.write_text(json.dumps(pilot((1.375, 1.375))))
            with patch("sys.argv", ["report", str(path), f"11:windows-2025:{source}"]):
                with self.assertRaisesRegex(SystemExit, "failed gates"):
                    export.main()
            with (path / "windows-seconds.csv").open(newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 181)
            self.assertTrue(all(r["failures"] == "cpu qpc_cpu" and r["passed"] == "False" for r in rows))
            self.assertEqual(rows[-1]["eligible"], "False")
