"""Offline regression checks for the Android Xray tuple report."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import report_ws


def sample(second, blocks, tun_ticks, client_ticks, server_ticks=0):
    return dict(ns=second * 1_000_000_000, read_ns=10_000,
                tun=dict(ticks=tun_ticks, rss_pages=1024),
                client=dict(ticks=client_ticks, rss_pages=2048),
                server=dict(ticks=server_ticks, rss_pages=4096),
                verified_bytes=blocks * report_ws.BLOCK_BYTES)


def bulk():
    readings = [sample(s, min(s, 60) * 80, 5 * s, 2 * s, 75 * s) for s in range(62)]
    return dict(arm="patched", xray_ws=True, workerAlive=True, rows=[], replies=1,
                peerErrors=0, ticks_hz=100, page_bytes=4096, samples=readings,
                start_ms=0, end_ms=60_000, throughEOF_ms=61_000, maxGap_ms=25,
                verifiedBytes=report_ws.BULK_BYTES)


def wave(number=0):
    return [dict(id=number*200+i, port=32000+number*200+(i-100 if 100 <= i < 120 else i),
                 late_ms=0, connect_ms=1, payload_ms=4, wait_eof_ms=1001, total_ms=1005,
                 verified=True) for i in range(200)]


class ReceiptTest(unittest.TestCase):
    def checked(self, data):
        result, windows, _ = report_ws.analyze(data, 1)
        report_ws.candidate_checks(result, windows)
        return result

    def test_sums_concurrent_measurements_only(self):
        data = bulk()
        data["samples"][1]["tun"]["rss_pages"] += 512
        data["samples"][2]["client"]["rss_pages"] += 256
        data["samples"][60]["client"]["ticks"] += 1
        result = self.checked(data)
        self.assertEqual(result["vpn_rss_peak_kib"], (1024+2048+512)*4)
        self.assertEqual(result["vpn_peak_1s_pct"], 8)
        self.assertEqual(result["server_peak_1s_pct"], 75)
        self.assertEqual(result["vpn_cpu_pct"], 7)
        self.assertEqual(result["vpn_prefix_pct"], 7.0167)
        self.assertEqual(result["mbps"], 41.94304)
        self.assertEqual(result["eof_ms"], 61000)

    def test_unobserved_or_invalid_readings(self):
        for fault in ("time", "bytes", "partial", "ticks", "dead", "coverage", "gap"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                data = bulk()
                rows = data["samples"]
                if fault == "time":
                    rows[2]["ns"] = rows[1]["ns"]
                if fault == "bytes":
                    rows[-1]["verified_bytes"] -= report_ws.BLOCK_BYTES
                if fault == "partial":
                    rows[1]["verified_bytes"] += 1
                if fault == "ticks":
                    rows[10]["tun"]["ticks"] = 0
                if fault == "dead":
                    data["workerAlive"] = False
                if fault == "coverage":
                    rows.pop()
                if fault == "gap":
                    del rows[5]
                self.checked(data)

    def test_rejects_bad_candidate_after_exporting_diagnostics(self):
        for fault in ("cpu", "stall", "peer", "delivery", "progress"):
            with self.subTest(fault=fault):
                data = bulk()
                if fault == "cpu":
                    for reading in data["samples"][1:]:
                        reading["tun"]["ticks"] += 43
                if fault == "stall":
                    data["maxGap_ms"] = 1000
                if fault == "peer":
                    data["peerErrors"] = 1
                if fault == "delivery":
                    data["replies"] = 0
                if fault == "progress":
                    data["samples"][10]["verified_bytes"] = data["samples"][9]["verified_bytes"]
                result, windows, _ = report_ws.analyze(data, 1)
                if fault == "cpu":
                    self.assertEqual(result["over50"], 1)
                    self.assertEqual(result["vpn_peak_1s_pct"], 50)
                with self.assertRaises(ValueError):
                    report_ws.candidate_checks(result, windows)

    def test_reuse_and_eof(self):
        rows = wave()
        for index in range(100, 120):
            row = rows[index]
            rows[index] = dict(id=index, port=row["port"], late_ms=0, total_ms=8009,
                               failure="connect", error="SocketTimeoutException")
        result, = report_ws.churn(rows, 1, 1)
        self.assertEqual(result["fresh_ok"], 180)
        self.assertEqual(result["connect_timeouts"], 20)
        self.assertEqual(result["repeat_ok"], 0)
        self.assertEqual(result["median_wait_eof_ms"], 1001)
        self.assertEqual(result["median_payload_ms"], 4)

    def test_inconsistent_port_or_timestamp(self):
        for fault in ("swapped", "cross_wave", "mixed", "orphan", "order", "missing"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                rows = wave() + wave(1)
                if fault == "swapped":
                    rows[100]["port"] = rows[1]["port"]
                if fault == "cross_wave":
                    rows[200]["port"] = rows[0]["port"]
                    rows[300]["port"] = rows[0]["port"]
                if fault == "mixed":
                    del rows[2]["payload_ms"], rows[2]["wait_eof_ms"]
                if fault == "orphan":
                    del rows[2]["payload_ms"]
                if fault == "order":
                    rows[0]["payload_ms"] = 0
                if fault == "missing":
                    rows.pop()
                report_ws.churn(rows, 2, 1)

    def test_cli_duplicate_and_missing_workload(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            path = folder / "test.json"
            path.write_text(json.dumps(bulk()))
            args = ["report_ws.py", "--check-patched", "--out", str(folder / "output"), str(path)]
            with patch("sys.argv", args + [str(path)]), self.assertRaisesRegex(ValueError, "duplicate"):
                report_ws.main()
            with patch("sys.argv", args), self.assertRaisesRegex(ValueError, "workload missing"):
                report_ws.main()
            with (folder / "output/android-ws-trials.csv").open() as report:
                row, = csv.DictReader(report)
                self.assertEqual(row["arm"], "patched")
                self.assertEqual(row["verified_bytes"], str(report_ws.BULK_BYTES))

    def test_candidate_workloads_and_negative_control(self):
        readings = [sample(s, 0, s, s) for s in range(121)]
        for index, row in enumerate(readings):
            row["verified_bytes"] = index * 10 * 16
        data = dict(arm="patched", xray_ws=True, workerAlive=True, rows=sum((wave(i) for i in range(6)), []),
                    replies=1200, peerErrors=0, ticks_hz=100, page_bytes=4096, samples=readings)
        result = self.checked(data)
        self.assertEqual(result["repeat_ok"], 120)
        self.assertEqual(result["vpn_peak_1s_pct"], 2)
        result["sample_ms"] = 1000
        with self.assertRaisesRegex(ValueError, "interval too short"):
            report_ws.candidate_checks(result, report_ws.analyze(data, 1)[1])
        control = bulk()
        control.update(arm="published", replies=0, peerErrors=1)
        for row in control["samples"]:
            row["ns"] += 1
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            args = ["report_ws.py", "--check-patched", "--out", str(folder / "output")]
            for index, trial in enumerate([bulk(), data, control]):
                path = folder / f"{index}.json"
                path.write_text(json.dumps(trial))
                args.append(str(path))
            with patch("sys.argv", args):
                report_ws.main()
            with (folder / "output/android-ws-trials.csv").open() as report:
                rows = list(csv.DictReader(report))
                self.assertEqual(rows[1]["repeat_ok"], "120")
                self.assertEqual(rows[2]["peer_errors"], "1")


if __name__ == "__main__":
    unittest.main()
