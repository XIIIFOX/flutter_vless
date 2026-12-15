"""Deterministic Wintun UDP tests without Windows APIs, sockets or a VPN."""
from contextlib import ExitStack
from pathlib import Path
import socket
import unittest
from unittest.mock import Mock, patch

import runtime_udp_downlink as udp


NONCE = bytes(range(16))
LOCAL = "192.0.2.55"
PEER = (LOCAL, 45321)


def rows():
    return [dict(seconds=i * 5, payload_bytes=i * 5 * udp.SIZE * udp.RATE, sent=i * 5 * udp.RATE,
                 processes={name: dict(cpu_seconds=i * 0.25, rss_bytes=1000)
                            for name in ("tun2socks", "xray")}) for i in range(13)]


class Downlink(unittest.TestCase):
    def endpoint(self, target=udp.smoke.PROFILE_TUN_TARGET):
        active = udp.smoke.IPv6PayloadState()
        active.control_open(None, LOCAL)
        return udp.Endpoint(target, LOCAL, Mock(), active)

    def test_isolated_admission(self):
        with patch.dict(udp.os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                udp.admit(Path("."), None, False, False)

    def test_route_is_only_the_owned_udp_target(self):
        for family, target, suffix in (("udp-ipv4", udp.smoke.PROFILE_TUN_TARGET, "/32"),
                                       ("udp-ipv6", udp.smoke.IPV6_PAYLOAD_TARGET, "/128")):
            config = {"outbounds": [], "routing": {"rules": [{"outboundTag": "existing"}]}}
            proxy = Mock(server_address=(LOCAL, 23456))
            relay = Mock()
            relay.__enter__ = Mock(return_value=relay)
            relay.__exit__ = Mock(return_value=False)
            with patch.object(udp.smoke, "socks_datagram_pair", return_value=(proxy, relay)), \
                    patch.object(udp.smoke, "start_profile_server"), ExitStack() as stack:
                udp.prepare(stack, config, LOCAL, family)
                self.assertEqual(config["routing"]["rules"], [
                    {"type": "field", "network": "udp", "port": "45678", "ip": [target + suffix],
                     "outboundTag": "udp-origin"}, {"outboundTag": "existing"}])
                self.assertEqual(config["outbounds"][0]["settings"]["servers"], [{"address": LOCAL, "port": 23456}])
                self.assertFalse(proxy.verify_request(None, ("192.0.2.56", 44)))
            relay.__exit__.assert_called_once()
            self.assertTrue(proxy.ipv6_payload.closed)

    def test_setup_requires_exact_target_source_and_marker(self):
        for target in (udp.smoke.PROFILE_TUN_TARGET, udp.smoke.IPV6_PAYLOAD_TARGET):
            for fault in ("client", "peer", "marker", "port", "control", "truncated", None):
                with self.subTest(target=target, fault=fault):
                    endpoint = self.endpoint(target)
                    body = udp.payload(NONCE, 0xffffffff)
                    header = endpoint.header()
                    self.assertEqual(len(header), 22 if ":" in target else 10)
                    client = Mock()
                    client.getsockname.return_value = (LOCAL if fault == "client" else "10.0.85.2", 8000)
                    client.send.return_value = udp.SIZE
                    client.recv.return_value = body[:-1] if fault == "truncated" else body
                    request = bytearray(header + body)
                    if fault == "marker":
                        request[-1] ^= 1
                    if fault == "port":
                        request[len(header) - 1] ^= 1
                    if fault == "control":
                        endpoint.control.control_close(None)
                    peer = ("192.0.2.56", 9876) if fault == "peer" else PEER
                    endpoint.relay.recvfrom.return_value = bytes(request), peer
                    endpoint.relay.sendto.return_value = len(request)
                    if fault:
                        with self.assertRaises(AssertionError):
                            udp.qualify(client, endpoint, "10.0.85.2", NONCE)
                        if fault != "truncated":
                            endpoint.relay.sendto.assert_not_called()
                    else:
                        self.assertEqual(udp.qualify(client, endpoint, "10.0.85.2", NONCE), PEER)

    def test_clock_and_exact_full_minute(self):
        endpoint = self.endpoint()
        sender = udp.Sender()
        receiver = udp.Receiver(0)
        clock = [0.0]

        def send(data, peer):
            self.assertEqual(peer, PEER)
            self.assertEqual(data[:10], endpoint.header())
            receiver.accept(data[10:], NONCE, clock[0], sender.began)
            return len(data)

        def sleep(seconds):
            clock[0] += seconds

        class Relay:
            sendto = staticmethod(send)

        endpoint.relay = Relay()
        with patch.object(udp.time, "sleep", sleep), patch.object(udp.time, "perf_counter", lambda: clock[0]):
            sender.run(0, endpoint, PEER, NONCE)
        self.assertEqual(sender.sent, 245760)
        self.assertEqual(receiver.received, 245760)
        self.assertEqual(sender.began[-1], 60 - 8 / 4096)
        result = udp.summarize(0, sender, receiver, rows())
        self.assertEqual(result["received_mbps"], 41.94304)
        self.assertEqual(result["peak_cpu_pct"], 10)
        self.assertEqual(result["peak_worker_rss_bytes"], 2000)
        self.assertTrue(all(result["checks"].values()))
        # CPU must use the sum in the same interval, including exactly 50%.
        samples = rows()
        samples[-1]["processes"]["xray"]["cpu_seconds"] += 2
        self.assertFalse(udp.summarize(0, sender, receiver, samples)["checks"]["cpu"])

    def test_stalled_clock_never_runs_unbounded_catchup(self):
        clock = [0.0]

        def sleep(seconds):
            clock[0] += seconds + 0.5

        endpoint = self.endpoint()
        endpoint.relay.sendto.return_value = 10 + udp.SIZE
        sender = udp.Sender()
        with patch.object(udp.time, "sleep", sleep), patch.object(udp.time, "perf_counter", lambda: clock[0]):
            sender.run(0, endpoint, PEER, NONCE)
        self.assertLess(sender.sent, udp.COUNT)
        self.assertLess(sender.began[-1], 60)
        for a, b in zip(sender.began, sender.began[32:]):
            self.assertGreaterEqual(b - a, 0.03125)

    def test_loss_unsent_reordering_and_corruption_are_distinct(self):
        rx = udp.Receiver(0)
        sender = udp.Sender()
        sender.began = [0]
        sender.sent, sender.end = 6, 60
        for number in [0, 3, 1, 3]:
            rx.accept(udp.payload(NONCE, number), NONCE, 0.1, sender.began)
        for packet in [b"", udp.payload(NONCE, udp.COUNT), udp.payload(bytes(16), 0)]:
            rx.accept(packet, NONCE, 0.2, sender.began)
        result = udp.summarize(0, sender, rx, rows())
        self.assertEqual([result[k] for k in ("verified", "missing", "unsent", "duplicates", "reordered", "bad")],
                         [3, 3, udp.COUNT - 6, 1, 1, 3])
        self.assertFalse(result["checks"]["integrity"])
        self.assertFalse(result["checks"]["progress"])

    def test_failed_or_cancelled_origin_stops_with_no_retry(self):
        for cancel in (True, False):
            endpoint = self.endpoint()
            sender = udp.Sender()
            if cancel:
                sender.cancel.set()
            endpoint.relay.sendto.side_effect = socket.timeout()
            with patch.object(udp.time, "perf_counter", return_value=0):
                sender.run(0, endpoint, PEER, NONCE)
            self.assertEqual(sender.sent, 0)
            self.assertEqual(endpoint.relay.sendto.call_count, int(not cancel))
            self.assertEqual(sender.end, 0)
            self.assertEqual(sender.error is None, cancel)


if __name__ == "__main__":
    unittest.main()
