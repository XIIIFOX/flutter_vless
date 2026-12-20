"""Offline checks for the release IPv6 Wintun test, including negative controls."""

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import release_ipv6_udp as udp


class ReleaseUdpTest(unittest.TestCase):
    def setUp(self):
        self.nonce = os.urandom(16)

    def test_delivery_is_separate_from_capacity(self):
        ledger = udp.Ledger(5, self.nonce, 0)
        for i in [0, 3, 3, 1]:
            ledger.accept(udp.payload(self.nonce, i), 0.1)
        ledger.accept(udp.payload(bytes(16), 2), 0.2)
        ledger.accept(udp.payload(self.nonce, 4)[:-1], 0.2)
        ledger.accept(udp.payload(self.nonce, 5), 0.2)
        r = ledger.result(4, 1, 0)
        self.assertEqual((r["verified"], r["duplicates"], r["reordered"], r["corrupt"]), (3, 1, 1, 3))
        self.assertEqual((r["unsent"], r["sent_missing"], r["first_missing"]), (1, 1, 2))
        self.assertEqual(r["first_lost_ranges"], [[2, 3]])

    def test_queue_ceiling_need_not_be_a_multiple_of_packet_size(self):
        for capacity in (2**21, 2**23):
            with self.subTest(capacity=capacity):
                clock = [0.0]
                def advance(delay):
                    clock[0] += delay
                with patch.object(udp.time, "perf_counter", lambda: clock[0]), \
                        patch.object(udp.time, "sleep", advance):
                    pending = Mock(side_effect=[udp.SIZE, capacity, 0])
                    result = udp.queue_peak(pending, capacity, 0, 0.02, Mock(good=9))
                    self.assertEqual(result["bytes"], capacity)
                    self.assertEqual((result["reads"], result["full"], result["verified"]), (3, 1, 9))

    def test_receiver_keeps_reading_during_sampler_and_propagates_errors(self):
        control = Mock(lock=threading.Lock(), controls={"active": "127.0.0.1"}, errors=[])
        client = Mock()
        client.recv.side_effect = [udp.payload(self.nonce, 0), OSError("receiver failed")]
        ledger = udp.Ledger(1, self.nonce, 0)
        with patch.object(udp, "pending_reader", return_value=lambda: 0), \
                self.assertRaisesRegex(OSError, "receiver failed"):
            udp.sample_and_receive(client, ledger, {}, None, udp.time.perf_counter(), 0, control,
                                   ("127.0.0.1", 0), {"sink_bytes": 2**21})
        self.assertEqual(ledger.good, 1)

    def test_loss_runs_and_unsent_tail_are_distinct(self):
        ledger = udp.Ledger(18, self.nonce, 0)
        for i in [3, 5, 6, 9]:
            ledger.accept(udp.payload(self.nonce, i), i / 2)
        r = ledger.result(14, 4, 0)
        self.assertEqual(r["first_lost_ranges"], [[0, 3], [4, 5], [7, 9], [10, 14]])
        self.assertEqual(r["measurement_s"], 4.5)
        self.assertEqual(r["mbps"], 4 * udp.SIZE * 8 / 4.5 / 1e6)
        self.assertEqual(r["unsent"], 4)

    def test_catch_up_after_host_pause_preserves_nominal_rate(self):
        previous = -1
        for base in range(0, udp.RATE, udp.BURST):
            now = udp.due_time(0, base, previous)
            if base == 128:
                now += 0.1
            self.assertGreaterEqual(now - previous + 1e-10, udp.BURST / (1.5 * udp.RATE))
            self.assertGreaterEqual(now, base / udp.RATE)
            previous = now
        self.assertEqual(previous, 1 - udp.BURST / udp.RATE)

    def test_sweep_preserves_exact_second_boundaries(self):
        offsets = [udp.phase_offset(n) for n in range(0, udp.RATE + 1, udp.BURST)]
        self.assertEqual((min(offsets), max(offsets), sum(offsets)), (-1 / 1024, 1 / 1024, 0))
        self.assertEqual((offsets[0], offsets[-1]), (0, 0))
        for a,b in zip(offsets, offsets[1:]):
            self.assertEqual(abs(b-a), 1 / 131072)
        self.assertEqual([udp.phase_arm("abba", i) for i in range(0,40,5)], list("ABBAABBA"))
        self.assertEqual(udp.phase_arm("sweep", 43), "B")
        self.assertEqual(udp.phase_arm("paced", 43), "A")

    def test_exact_delivery_and_gate_controls(self):
        ledger = udp.Ledger(udp.RATE, self.nonce, 0)
        for i in range(udp.RATE):
            ledger.accept(udp.payload(self.nonce, i), (i + 1) / udp.RATE)
        r = ledger.result(udp.RATE, 1, 0)
        self.assertEqual(r["mbps"], 41.94304)
        r.update(
            origin_packets=udp.RATE,
            same_association=True,
            cleanup=True,
            coverage=True,
            mean_cpu=21,
            p99_cpu=34,
            tunnel_bytes=udp.SIZE * udp.RATE,
        )
        self.assertTrue(udp.passes(r))
        for key, bad in {
            "reordered": 1,
            "duplicates": 1,
            "corrupt": 1,
            "verified": 4095,
            "sent": 4095,
            "origin_packets": 4095,
            "mbps": 41.92,
            "mean_cpu": 35,
            "p99_cpu": 50,
            "max_gap_ms": 1000,
            "same_association": False,
            "cleanup": False,
            "coverage": False,
            "tunnel_bytes": 0,
        }.items():
            with self.subTest(key=key):
                self.assertFalse(udp.passes(dict(r, **{key: bad})))

    def test_exact_origin_counter_and_bounded_delivery(self):
        key = "outbound>>>udp-origin>>>traffic>>>downlink"
        row = dict(name=key, value="9876543210")
        other = dict(name=key.replace("udp-origin", "other"), value=4)
        self.assertEqual(udp.origin_bytes(dict(stat=[other, row])), 9876543210)
        for rows in ([other], [row, row], [dict(row, value=-1)], [dict(row, value="2.5")]):
            with self.assertRaises(AssertionError):
                udp.origin_bytes(dict(stat=rows))
        for size in (1280, 1302):
            self.assertEqual(udp.origin_packets(42, 42+size, 42+size*10, 10, 8), 9)
            for value in (42+size*10+1, 42+size*8, 42+size*12):
                with self.assertRaises(AssertionError):
                    udp.origin_packets(42, 42+size, value, 10, 8)

    def test_nearest_rank_cpu_and_missing_interval(self):
        rows = [
            dict(elapsed=i, **{n: {"cpu": i / 8, "rss": 2**20} for n in ("xray.exe", "tun2socks.exe")})
            for i in range(181)
        ]
        r = udp.summarize(rows, 180)
        self.assertEqual((r["mean_cpu"], r["p99_cpu"], r["rolling_5s_peak"]), (25, 25, 25))
        self.assertEqual(r["rss_peak_mib"], 2)
        self.assertTrue(r["coverage"])
        self.assertEqual(r["intervals"], 180)
        self.assertNotIn("samples", r)  # Updating the summary must preserve raw samples.
        rows.pop(4)
        self.assertFalse(udp.summarize(rows, 180)["coverage"])

    def test_transport_header_and_exact_release_inputs(self):
        self.assertEqual(udp.HEADER.hex(), "0000000420010db8008500000000000000000007b26e")
        root = Path(__file__).resolve().parents[2]
        setup = (root / "lib/src/setup/windows.dart").read_text()
        for name, value in udp.PINNED.items():
            self.assertIn(value, setup)
            if name != "xray.exe":
                self.assertEqual(udp.digest(root / "example/windows/xray" / name), value)

    def test_no_diagnostic_input_substitution(self):
        import json

        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            receipt = {
                "success": True,
                "runtime_source": "published",
                "tag": udp.published.TAG,
                "manifest_sha256": udp.published.MANIFEST_SHA256,
                "archive_sha256": udp.published.ZIP_SHA256,
                "core_sha256": udp.published.CORE_SHA256,
            }
            (folder / "published-runtime-results.json").write_text(json.dumps(receipt))
            files = dict(udp.PINNED)
            files["published-runtime-manifest-results.json"] = udp.published.MANIFEST_SHA256
            with patch.object(udp, "digest", side_effect=lambda path: files[path.name]):
                udp.verify_release(folder)
                for name in files:
                    with (
                        self.subTest(name=name),
                        patch.dict(files, {name: "0" * 64}),
                        self.assertRaises(AssertionError),
                    ):
                        udp.verify_release(folder)


if __name__ == "__main__":
    unittest.main()
