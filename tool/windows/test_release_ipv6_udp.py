"""Offline checks for the release IPv6 Wintun test, including negative controls."""

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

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

    def test_slow_send_cost_is_inside_each_group_interval(self):
        def replay(native):
            now = [0.0]
            pipe, sock = MagicMock(), MagicMock()
            pipe.recv.return_value = 0.0
            pipe.poll.return_value = False

            def advance(delay):
                now[0] += delay

            def write(data, peer):
                advance(0.0001)
                return len(data)

            sock.sendto.side_effect = write
            with patch.object(udp.time, "perf_counter", lambda: now[0]), \
                    patch.object(udp.time, "sleep", advance):
                udp.send(pipe, sock, ("127.0.0.1", 53), self.nonce, 1, "sweep", native)
            return pipe.send.call_args.args[0]

        old, revised = replay(False), replay(True)
        self.assertLess(old["sent"], udp.RATE)
        self.assertEqual(sum(revised["sent_100ms"]), udp.RATE)
        self.assertEqual(revised["sent"], udp.RATE)
        self.assertLess(revised["last_sent_s"], 1)
        self.assertGreaterEqual(revised["min_group_ms"], 1000 * udp.BURST / (1.5 * udp.RATE))
        self.assertAlmostEqual(revised["phase_ms"][0], 1.708984375)

    def test_would_block_is_not_a_retransmit(self):
        client = Mock()
        client.sendto.side_effect = [BlockingIOError(), 3]
        with patch.object(udp.select, "select", return_value=([], [client], [])):
            udp.send_packet(client, object(), b"abc", udp.time.perf_counter() + 1)
        self.assertEqual(client.sendto.call_count, 2)
        client.sendto.side_effect = [1, 3]
        with self.assertRaisesRegex(AssertionError, "Incomplete"):
            udp.send_packet(client, object(), b"abc", udp.time.perf_counter() + 1)
        self.assertEqual(client.sendto.call_count, 3)

    def test_late_timer_wakes_near_the_deadline_cannot_accumulate(self):
        # On 50689434891 the host fell behind around 179.7s. Give the
        # simulated timer a repeating 740 us delay in the final 300 ms.
        original_wait = udp.wait_group

        def replay(old):
            now, groups = [0.0], []
            pipe, sock = MagicMock(), MagicMock()
            pipe.recv.return_value = 0.0
            pipe.poll.return_value = False

            def timer(delay):
                now[0] += delay + (0.00074 if now[0] >= 0.7 else 0)

            def wait(due, precise):
                if old:
                    precise = len(groups) >= udp.RATE // udp.BURST - 8
                original_wait(due, precise)
                self.assertGreaterEqual(now[0], due)
                groups.append(now[0])

            sock.sendto.side_effect = lambda pkt, peer: len(pkt)
            with patch.object(udp.time, "perf_counter", lambda: now[0]), \
                    patch.object(udp.time, "sleep", timer), patch.object(udp, "wait_group", wait):
                udp.send(pipe, sock, ("127.0.0.1", 53), self.nonce, 1, "sweep", True)
            return pipe.send.call_args.args[0]

        self.assertLess(replay(True)["sent"], udp.RATE)
        revised = replay(False)
        self.assertEqual(revised["sent"], udp.RATE)
        self.assertLess(revised["last_sent_s"], 1)
        self.assertGreaterEqual(revised["min_group_ms"] + .0001, 1000 * udp.BURST / (1.5 * udp.RATE))

    def test_reopened_control_at_the_same_address_is_rejected(self):
        control = udp.SingleControl()
        original = object()
        self.assertTrue(control.control_open(original, "127.0.0.1"))
        control.control_close(original)
        self.assertFalse(control.control_open(object(), "127.0.0.1"))
        self.assertTrue(control.errors)

    def test_native_timing_and_delivery_cannot_hide_a_late_or_partial_group(self):
        sent = [409, 410, 410, 410, 409] * 10 + [0] * 20
        n = 5 * udp.RATE
        r = dict(reader="native", schedule="sweep", seconds=5, last_sent_s=4.999,
                 planned=n, verified=n, sent=n, origin_packets=n, verified_bytes=n * udp.SIZE,
                 tunnel_bytes=n * udp.SIZE, max_gap_ms=90, mbps=41.94304, min_group_ms=1.31,
                 same_association=True, cleanup=True, corrupt=0, duplicates=0, reordered=0,
                 unsent=0, sent_missing=0, phase_ms=[1.71] * 5, max_sender_lag_ms=25,
                 sent_100ms=sent, received_100ms=sent, sink_mib=2, sink_bytes=2**21,
                 coverage=True, mean_cpu=22, p99_cpu=32, peak_cpu=42)
        self.assertTrue(udp.passes(r))
        self.assertEqual(udp.timing(r)["confirmed_blocks"], 1)
        for key, bad in dict(min_group_ms=1.2, last_sent_s=5.001, max_sender_lag_ms=1001,
                             phase_ms=[1.71] * 4, sink_bytes=8 * 2**20, sent_100ms=sent[:-1],
                             received_100ms=[0] + sent[1:], verified_bytes=n * udp.SIZE - 1).items():
            with self.subTest(key=key):
                self.assertFalse(udp.delivery_passes(dict(r, **{key: bad})))
        for key, bad in dict(mean_cpu=0, peak_cpu=300, p99_cpu=50).items():
            changed = dict(r, **{key: bad})
            self.assertTrue(udp.delivery_passes(changed))
            self.assertFalse(udp.passes(changed))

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
        for row in rows:
            row["elapsed"] += 0.8
        self.assertFalse(udp.summarize(rows, 180)["coverage"])
        for row in rows:
            row["elapsed"] -= 0.8
        with patch.dict(rows[50]["xray.exe"], cpu=0), self.assertRaisesRegex(AssertionError, "backwards"):
            udp.summarize(rows, 180)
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
