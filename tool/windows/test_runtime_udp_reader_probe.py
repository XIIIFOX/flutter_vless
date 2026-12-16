"""Offline receiver pressure controls. No host routing or Winsock use."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import runtime_udp_reader_probe as probe


def setup(mib):
    d = dict(ring_mode="native", sender_process="spawn", udp_duration="checkpointabba-ipv6",
             client_receive_capacity=mib*1024**2, udp=dict(sent=737280))
    with patch.dict(os.environ, FV_WINTUN_READER_MIB=str(mib)):
        probe.configure(d)
    return d


def example(mib):
    d = setup(mib)
    for offset, ms in probe.PULSES:
        n = 4096*offset
        count = round(ms*4.096)
        d["reader_probe"]["pauses"].append(dict(
            offset=offset, request_ms=ms, start_ms=1000*offset, end_ms=1000*offset+ms,
            last_read_id=n-1, verified=n, sent_before=n, sent_after=n+count,
            before_bytes=0, after_bytes=min(count, 1639 if mib == 2 else 6554)*1280))
    return d


class TestProbe(unittest.TestCase):
    def test_queue_sink_only_never_injects_reader_delays(self):
        trial = dict(ring_mode="queue", sender_process="spawn", udp_duration="checkpointabba-ipv6",
                     transport="udp-ipv6")
        with patch.dict(os.environ, {"FV_WINTUN_QUEUE_SINK_MIB": "8"}, clear=True):
            d = trial.copy()
            self.assertIsNone(probe.configure(d))
            self.assertNotIn("reader_probe", d)
            self.assertEqual(d["queue_sink_mib"], 8)
            self.assertFalse(probe.valid_queue_sink(d))
            d["client_receive_capacity"] = 8*1024**2
            self.assertTrue(probe.valid_queue_sink(d))
            self.assertFalse(probe.valid_queue_sink(dict(d, client_receive_capacity=2*1024**2)))
            for overrides in (dict(ring_mode="native"), dict(ring_mode="drop"),
                              dict(sender_process=None), dict(transport="udp-ipv4"),
                              dict(udp_duration="checkpoint60sweep-ipv6"), dict(reader_probe={})):
                with self.assertRaises(ValueError):
                    probe.configure(dict(trial, **overrides))
            os.environ["FV_WINTUN_READER_MIB"] = "8"
            with self.assertRaises(ValueError):
                probe.configure(trial.copy())
            del os.environ["FV_WINTUN_READER_MIB"]
            os.environ["FV_WINTUN_QUEUE_SINK_MIB"] = "4"
            with self.assertRaises(ValueError):
                probe.configure(trial.copy())

    def test_isolated_profile_only(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(probe.configure({}))
            with self.assertRaises(ValueError):
                setup(16)
            os.environ["FV_WINTUN_READER_MIB"] = "2"
            with self.assertRaises(ValueError):
                probe.configure(dict(ring_mode="queue", sender_process="spawn",
                                     udp_duration="checkpointabba-ipv6"))

    def test_observation(self):
        for mib in (2,8):
            d = example(mib)
            self.assertTrue(probe.valid(d))
            rows = probe.rows(d, "7", "windows-2022")
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1]["capacity_bytes"], mib*1024**2)
            d["client_receive_capacity"] //= 2
            self.assertFalse(probe.valid(d))

    def test_malformed_timing(self):
        for changes in (dict(offset=1), dict(start_ms=16990), dict(end_ms=17370),
                        dict(sent_before=1), dict(after_bytes=1), dict(after_bytes=False)):
            d = example(2)
            d["reader_probe"]["pauses"][0].update(changes)
            self.assertFalse(probe.valid(d))
        d = example(8)
        d["reader_probe"]["pauses"].pop(1)
        self.assertFalse(probe.valid(d))

    def test_exact_byte_ceiling_and_previous_observer(self):
        d = example(2)
        row = d["reader_probe"]["pauses"][1]
        row["after_bytes"] = 2 * 1024**2
        self.assertTrue(probe.valid(d))
        self.assertTrue(probe.rows(d, "7", "windows-2022")[1]["at_capacity"])
        row["after_bytes"] -= 1
        self.assertFalse(probe.valid(d))
        row["after_bytes"] += 1
        del d["reader_probe"]["format_version"]
        self.assertFalse(probe.valid(d))
        d["reader_probe"]["format_version"] = 3
        self.assertFalse(probe.valid(d))

    def test_once_and_recheck_clock(self):
        p = setup(2)["reader_probe"]
        rx = SimpleNamespace(highest=69000, received=69001)
        live = SimpleNamespace(sent=69002)
        pending = iter([0,1792000]).__next__
        with patch.object(probe.time, "perf_counter", side_effect=[17,17,17.35,17.38,17.381]), \
                patch.object(probe.time, "sleep") as sleep:
            for now in (16.9,17,17.381):
                probe.check_pulse(p, pending, 0, now, rx, live)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(len(p["pauses"]), 1)
        self.assertEqual(p["pauses"][0]["after_bytes"], 1792000)


if __name__ == "__main__":
    unittest.main()
