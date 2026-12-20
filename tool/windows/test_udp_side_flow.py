"""Loopback controls for the optional test-only slow peer."""

from contextlib import ExitStack
import socket
import threading
import time
import unittest

import udp_side_flow as side


class SideFlowTests(unittest.TestCase):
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
