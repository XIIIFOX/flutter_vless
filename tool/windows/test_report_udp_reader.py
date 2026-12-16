"""Synthetic, socket-free tests of the Wintun reader report."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import report_udp_reader as reader
from test_runtime_udp_ring import fixture as ring
from test_runtime_udp_spawn import receipt


def fixture(*, hour=False, lost=True, pressure=False):
    d = receipt(hour=hour)
    d["client_receive_capacity"] = 2*reader.MIB
    for i, wave in enumerate(d["concurrent"]["waves"], 1):
        wave.update(upload_bytes=200*5120, download_bytes=200*8192, median_lifetime_ms=320)
        wave["flows"] = [dict(id=f"series-{i}-{j}", tuple_index=(i-1)*200+j+1,
                              duration_ms=320, elapsed_ms=320, start_lag_ms=10, origin_receipts=1,
                              origin_read_ms=2, origin_write_ms=310,
                              steps_ms=dict(connect=1, handshake=1, write=0, headers=310, body=1, eof=6, close=1))
                         for j in range(200)]
    if pressure:
        d["ring_mode"] = "queue"
        d["checkpoint_inputs"] += [f"{i:064x}" for i in (10, 11)]
        d["checkpoint"]["ring"] = ring()
    u = d["udp"]
    t = u["timeline"]
    t.update(receiver_pauses=[], sender_pauses=[])
    u["max_verification_gap_ms"] = 8.
    if lost:
        t["receiver_pauses"] = [
            dict(first_id_after_gap=6553, gap_ms=100., resumed_ms=2050.),
            dict(first_id_after_gap=9011, gap_ms=100., resumed_ms=2299.)]
        t["missing_ranges"] = [
            dict(first_id=3000, last_id=3000, first_send_ms=800., last_send_ms=800.),
            dict(first_id=8192, last_id=8194, first_send_ms=2001., last_send_ms=2002.),
            dict(first_id=8196, last_id=8199, first_send_ms=2003., last_send_ms=2004.),
            dict(first_id=9000, last_id=9010, first_send_ms=2200., last_send_ms=2201.)]
        t["missing_ids"] = missing = 19
        u.update(missing=missing, verified=u["sent"]-missing, max_verification_gap_ms=100.)
        d["payload_bytes"] -= 1280*missing
        u["received_mbps"] = d["payload_bytes"]*8/1e6/u["measured_s"]
        u["origin"]["after_counter_missing"] = missing
        u["checks"]["integrity"] = False
        u["cycles"]["sampled_packets"] -= missing
        u["windows"][0]["verified"] -= missing
        for sample in d["samples"]["udp"][1:]:
            sample["payload_bytes"] -= 1280*missing
        d["checkpoint"]["verified"] = False
    d["passed"] = reader.report.load.assess(d, d["load_minutes"]*60)
    return d


def replay(d):
    summary, ranges = reader.rows(d, "7", "windows-2025")
    return summary[0], ranges


class ReaderTest(unittest.TestCase):
    def test_subtract_only_loss_between_resumed_and_missing_ids(self):
        summary, rows = replay(fixture())
        self.assertFalse(summary["passed"])
        self.assertIn("integrity", summary["failures"])
        self.assertEqual(summary["capacity_ms"], 400)
        self.assertEqual(summary["capacity_ids"], 1638.4)
        self.assertEqual(summary["estimated_ranges"], 2)
        self.assertEqual(summary["estimated_range_missing"], 7)
        self.assertEqual([r["outstanding_ids"] for r in rows], [None, 1639, 1640, None])
        self.assertEqual(rows[1]["prior_missing_ids"], 0)
        self.assertEqual(rows[2]["prior_missing_ids"], 3)
        self.assertEqual(rows[3]["status"], "receiver_skips_range")
        self.assertEqual(rows[3]["next_received_id"], 9011)
        self.assertIsNone(rows[0]["gap_ms"])
        self.assertIsNone(rows[0]["outstanding_bytes"])

    def test_receiver_time_not_imputed_from_group_or_range_neighbours(self):
        d = fixture()
        t = d["udp"]["timeline"]
        t["missing_ranges"][1]["first_send_ms"] = None
        t["receiver_pauses"][0]["gap_ms"] = 47.  # starts exactly at ID 8196's send
        summary, rows = replay(d)
        self.assertEqual(rows[1]["status"], "no_send_time")
        self.assertEqual(summary["untimed_missing"], 3)
        self.assertEqual(rows[2]["status"], "no_recorded_overlap")
        self.assertTrue(all(r["outstanding_ids"] is None for r in rows))
        self.assertIsNone(summary["min_outstanding_ids"])
        self.assertIsNone(summary["max_outstanding_ids"])

    def test_reordering_disables_estimate_without_losing_ranges(self):
        d = fixture()
        d["udp"]["reordered"] = 1
        summary, rows = replay(d)
        self.assertEqual(summary["estimated_ranges"], 0)
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r["status"] == "ambiguous_delivery" and r["outstanding_ids"] is None
                            for r in rows))

    def test_loss_clocks_must_match_known_endpoints_of_a_sender_pause(self):
        u = fixture()["udp"]
        gap = dict(first_id_after_gap=3001, gap_ms=20., resumed_ms=820.)
        u["timeline"]["sender_pauses"] = [gap]
        reader.missing_prefix(u, reader.phase.ABBA)
        gap.update(resumed_ms=821.)
        with self.assertRaisesRegex(ValueError, "missing send after pause start"):
            reader.missing_prefix(u, reader.phase.ABBA)
        gap.update(first_id_after_gap=3000)
        with self.assertRaisesRegex(ValueError, "missing send before resume"):
            reader.missing_prefix(u, reader.phase.ABBA)

    def test_reader_capacity_and_explicit_large_control(self):
        d = {"client_receive_capacity": 8*reader.MIB}
        with self.assertRaisesRegex(ValueError, "reader receive capacity"):
            reader.capacity_bytes(d)
        d["reader_probe"] = dict(capacity_mib=8)
        self.assertEqual(reader.capacity_bytes(d), 8*reader.MIB)
        for value in (8., 4, 2, None):
            d["reader_probe"]["capacity_mib"] = value
            with self.assertRaisesRegex(ValueError, "reader receive capacity"):
                reader.capacity_bytes(d)

    def test_queue_sink_preserves_pressure_and_loss_checks(self):
        for lost in (True, False):
            d = fixture(lost=lost, pressure=True)
            d.update(client_receive_capacity=8*reader.MIB, queue_sink_mib=8)
            summary, details = replay(d)
            self.assertEqual(summary["receive_bytes"], 8*reader.MIB)
            self.assertIsNone(summary["reader_probe_mib"])
            self.assertEqual(summary["drained"], 6000)
            self.assertEqual(summary["missing"], 19 if lost else 0)
            windows = reader.report.tables(d, "7", "windows-2022")[1]
            self.assertTrue(windows[0]["worker"].endswith("-ring-queue-sink8"))
            for markers in (dict(reader_probe={}), dict(queue_sink_mib=8.),
                            dict(client_receive_capacity=2*reader.MIB), dict(ring_mode="native")):
                with self.assertRaisesRegex(ValueError, "queue sink control"):
                    reader.capacity_bytes(dict(d, **markers))

    def test_only_real_pressure_arms_have_a_ring_guard(self):
        for pressure in (True, False):
            d = fixture(lost=False, pressure=pressure)
            u = d["udp"]
            u["max_verification_gap_ms"] = 377.
            u["timeline"]["receiver_pauses"] = [dict(first_id_after_gap=15*4096,
                                                      gap_ms=377., resumed_ms=15377.)]
            summary, details = replay(d)
            self.assertEqual(details, [])
            self.assertEqual(summary["max_pause_lag_ms"], 377.)
            self.assertEqual(summary["max_outside_lag_ms"], None if pressure else 377.)
            self.assertEqual(summary["drained"], 6000 if pressure else None)

    def test_invalid_ranges_receipts_and_unrelated_gates_are_rejected(self):
        for edit in (
                lambda d, t: t["missing_ranges"][0].update(first_id=True),
                lambda d, t: t["missing_ranges"][0].update(first_send_ms=1.),
                lambda d, t: t["missing_ranges"][1].update(last_send_ms=float("nan")),
                lambda d, t: t["missing_ranges"][1].update(last_send_ms=2004.),
                lambda d, t: t["missing_ranges"][2].update(first_id=8195),
                lambda d, t: t["missing_ranges"].pop(),
                lambda d, t: t["receiver_pauses"][0].update(first_id_after_gap=8193),
                lambda d, t: t["receiver_pauses"][0].update(first_id_after_gap=8999),
                lambda d, t: t["receiver_pauses"][1].update(resumed_ms=2250.),
                lambda d, t: d["udp"]["checks"].update(integrity=True),
                lambda d, t: d["concurrent"]["waves"][0]["flows"][0].update(elapsed_ms=10),
                lambda d, t: d["checkpoint"]["ring"]["queue"].update(drained=5999)):
            d = fixture(pressure=True)
            edit(d, d["udp"]["timeline"])
            with self.assertRaises(ValueError):
                replay(d)

    def test_cli_writes_all_failure_rows_and_clears_stale_ranges(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)
            src = path / "test.json"
            target = path / "windows-reader-ranges.csv"
            with patch.object(sys, "argv", ["report", name, f"7:windows-2025:{src}"]):
                src.write_text(json.dumps(fixture()))
                with self.assertRaisesRegex(SystemExit, "Measurements exported with failed gates"):
                    reader.main()
                with target.open(newline="") as stream:
                    rows = list(csv.DictReader(stream))
                self.assertEqual(len(rows), 4)
                self.assertEqual(rows[0]["outstanding_ids"], "")
                self.assertEqual(rows[1]["outstanding_ids"], "1639")
                src.write_text(json.dumps(fixture(hour=True, lost=False)))
                reader.main()
                self.assertFalse(target.exists())
                with (path / "windows-reader.csv").open(newline="") as stream:
                    summary, = csv.DictReader(stream)
                self.assertEqual(summary["duration_s"], "3600")
                self.assertEqual(summary["passed"], "True")


if __name__ == "__main__":
    unittest.main()
