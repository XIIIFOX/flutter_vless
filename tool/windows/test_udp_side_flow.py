"""Loopback controls for the optional test-only slow peer."""

from contextlib import ExitStack
import socket
import threading
import time
import unittest
from unittest.mock import Mock, patch

import udp_side_flow as side


class SideFlowTests(unittest.TestCase):
    def test_mixed_loopback_keeps_slow_read_independent_of_large_write(self):
        config = dict(outbounds=[], routing=dict(rules=[]))
        sent = threading.Event()
        released = threading.Event()
        sendall, exact = socket.socket.sendall, side.exact_stream

        def blocked_write(sock, data):
            if len(data) == side.BURST_BYTES:
                sent.set()
                self.assertTrue(released.wait(3), "Small read waited for the large write")
            return sendall(sock, data)

        def observe_read(sock, size):
            result = exact(sock, size)
            if sent.is_set():
                released.set()
            return result

        with ExitStack() as stack:
            fixture = side.SideFlow(stack, "127.0.0.1", config, mixed=True)
            listener = fixture.listeners["tcp"]
            with patch.object(socket.socket, "sendall", blocked_write), patch.object(side, "exact_stream", observe_read):
                row = side.one_reply(listener, "tcp", 1703, time.perf_counter(), fixture.stop,
                                     source="127.0.0.1", target=listener.getsockname(), mixed=fixture.mixed)
        burst = row["burst"]
        self.assertEqual((row["verified"], burst["verified"]), (31, 7_500_000))
        self.assertLess(burst["sent_s"], row["read_s"])
        self.assertLess(row["read_s"], burst["first_s"])
        self.assertEqual(burst["before_read"], 0)
        self.assertFalse(side.burst_complete(row, 0, True))

    def test_mixed_bursts_match_the_exact_long_tcp_plan(self):
        for seconds in (180, 3600):
            rows = []
            for t, protocol, ms in side.schedule(seconds):
                row = dict(protocol=protocol, delay_ms=ms, sent_s=t, read_s=t + ms / 1000,
                           done_s=t + ms / 1000 + .01, verified=31 if protocol == "tcp" else 43)
                if protocol == "tcp" and ms in (1703, 1766, 2100):
                    row["burst"] = dict(sent_s=t + .005, sent_done_s=t + .06, first_s=t + .01,
                                        done_s=t + .1, verified=7_500_000, before_read=7_500_000)
                rows.append(row)
            self.assertEqual(sum("burst" in row for row in rows), 3 * (seconds // 180))
            self.assertTrue(side.complete(rows, seconds, "guard", mixed=True))
            self.assertFalse(side.complete(rows, seconds, "guard"))
            last = rows[-4]
            burst = last["burst"]
            for key, value in dict(verified=7_499_999, sent_s=last["read_s"], first_s=None,
                                   before_read=0, sent_done_s=0, done_s=seconds + 1).items():
                with self.subTest(key=key), patch.dict(burst, {key: value}):
                    self.assertFalse(side.complete(rows, seconds, "guard", mixed=True))
            with patch.dict(last, read_s=last["read_s"] + 1, done_s=last["done_s"] + 1):
                self.assertFalse(side.complete(rows, seconds, "guard", mixed=True))
            with patch.dict(rows[-3], burst=burst):
                self.assertFalse(side.complete(rows, seconds, "guard", mixed=True))
            last.pop("burst")
            self.assertFalse(side.complete(rows, seconds, "guard", mixed=True))

    def test_burst_rejects_truncation_and_corruption_between_reads(self):
        for part in (b"", b"xyz"):
            client = Mock()
            client.recv.side_effect = [b"abc", part]
            with self.assertRaisesRegex(AssertionError, "corrupt TCP burst"):
                side.receive_burst(client, b"abcdef", time.perf_counter())

    def test_slow_peer_does_not_replace_the_measured_route(self):
        primary = dict(type="field", network="udp", port="45678", ip=["2001:db8:85::7/128"],
                       outboundTag="udp-origin")
        existing = [dict(tag="runner-direct"), dict(tag="udp-origin")]
        config = dict(outbounds=list(existing), routing=dict(rules=[primary]))
        with ExitStack() as stack:
            fixture = side.SideFlow(stack, "127.0.0.1", config)
            self.assertEqual(config["outbounds"][:2], existing)
            self.assertEqual(config["routing"]["rules"][-1], primary)
            for rule in config["routing"]["rules"][:-1]:
                self.assertEqual(rule["ip"], [side.TARGET + "/32"])
                self.assertNotEqual(rule["port"], primary["port"])
                listener = fixture.listeners[rule["network"]]
                target = listener.getsockname()
                row = side.one_reply(listener, rule["network"], 10, time.perf_counter(), fixture.stop,
                                     source="127.0.0.1", target=target)
                self.assertGreaterEqual(row["read_s"] - row["sent_s"], .009)
                self.assertEqual(row["verified"], 31 if rule["network"] == "tcp" else 43)
        self.assertTrue(fixture.stop.is_set())
        self.assertTrue(all(sock.fileno() == -1 for sock in fixture.listeners.values()))

    def test_cancel_during_wait(self):
        event = threading.Event()
        event.set()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(2)
            self.assertIsNone(side.one_reply(sock, "udp", 1703, time.perf_counter(), event,
                                             source="127.0.0.1", target=sock.getsockname()))

    def test_all_twelve_challenges_are_required(self):
        rows = [dict(protocol=p, delay_ms=ms, sent_s=t, read_s=t + ms / 1000, done_s=t + ms / 1000 + .01,
                     verified=31 if p == "tcp" else 43) for t, p, ms in side.PLAN]
        self.assertEqual(len(rows), 12)
        self.assertTrue(side.complete(rows))
        self.assertFalse(side.complete(rows[1:]))
        for field, value in dict(delay_ms=500, verified=0, read_s=0, done_s=181, sent_s=-1).items():
            with self.subTest(field=field):
                self.assertFalse(side.complete([dict(rows[0], **{field: value}), *rows[1:]]))

    def test_require_the_final_warm_tunnel_wave_in_the_hour(self):
        self.assertEqual(side.schedule(180), side.PLAN)
        with self.assertRaises(ValueError):
            side.schedule(181)
        plan = side.schedule(3600)
        self.assertEqual(len(plan), 240)
        self.assertEqual(plan[-1], (3573, "udp", 0))
        rows = [dict(protocol=p, delay_ms=ms, sent_s=t, read_s=t + ms / 1000, done_s=t + ms / 1000 + .01,
                     verified=31 if p == "tcp" else 43) for t, p, ms in plan]
        self.assertTrue(side.complete(rows, 3600))
        self.assertFalse(side.complete(rows[:12], 3600))
        self.assertFalse(side.complete(rows, 180))
        self.assertFalse(side.complete(rows[:-12] + rows[:12], 3600))
        rows[-4]["verified"] -= 1
        self.assertFalse(side.complete(rows, 3600))


if __name__ == "__main__":
    unittest.main()
