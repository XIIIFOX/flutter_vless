"""Local loopback controls. No system proxy, Wintun, or external traffic."""
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import socketserver
import unittest

import runtime_release_hour as hour
import runtime_smoke as smoke


class Proxy(socketserver.BaseRequestHandler):
    def handle(self):
        conn = self.request
        if smoke.exact(conn, 3) != b"\x05\x01\x00":
            return
        conn.sendall(b"\x05\x00")
        host = hour.soak.HOST.encode()
        prefix = b"\x05\x01\x00\x03"+bytes([len(host)])+host+self.server.destination.to_bytes(2, "big")
        if smoke.exact(conn, len(prefix)) != prefix:
            return
        conn.sendall(b"\x05\x00\x00\x01"+bytes(6))
        hour.Origin(conn, self.client_address, self.server)


class Controls(unittest.TestCase):
    def test_delivery(self):
        with ExitStack() as stack:
            direct = smoke.start_profile_server(stack, ThreadingHTTPServer((hour.LOOPBACK, 0), hour.Origin))
            proxy = smoke.start_profile_server(stack, socketserver.ThreadingTCPServer((hour.LOOPBACK, 0), Proxy))
            proxy.destination = direct.server_port
            direct.token = proxy.token = "local"
            for server, port in ((direct, None), (proxy, direct.server_port)):
                self.assertTrue(hour.request(1, server.server_address, hour.LOOPBACK, "local", port)["ok"])
                self.assertFalse(hour.request(2, server.server_address, hour.LOOPBACK, "invalid", port)["ok"])

    def test_bad_negotiation(self):
        class Peer:
            def sendall(self, data):
                pass

            def recv(self, length):
                return b"\x05\xff"

        with self.assertRaises(AssertionError):
            hour.socks_connect(Peer(), 80)

    def test_counter_and_missing_response(self):
        self.assertEqual(hour.RATE * hour.SIZE * 8, 41_930_000)
        report = {"phases": {}}
        for name, seconds in (("load", hour.HOUR), ("repeat", hour.REPEAT)):
            n = seconds * hour.RATE * hour.SIZE
            report["phases"][name] = dict(batches=[None]*seconds, samples=[None]*(seconds+1),
                go=[{"alloc": 1}]*(seconds//15), errors=[], verified_bytes=n,
                counter_bytes=n, counter_upload=1, elapsed_s=seconds)
        hour.verify(report)
        load = report["phases"]["load"]
        load["counter_bytes"] -= 1
        with self.assertRaises(AssertionError):
            hour.verify(report)
        load["counter_bytes"] += 1
        load["errors"].append({"key": 123})
        with self.assertRaises(AssertionError):
            hour.verify(report)


if __name__ == "__main__":
    unittest.main()
