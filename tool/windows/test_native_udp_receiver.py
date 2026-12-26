"""Loopback controls for the same Winsock DLL used in the Wintun measurement."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
import socket
import time
import unittest

import release_ipv6_udp as udp


@unittest.skipUnless(os.name == "nt", "Windows-only Winsock fixture")
class SingleSlotTests(unittest.TestCase):
    @contextmanager
    def pair(self):
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as sender, \
                socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as client:
            for endpoint in (sender, client):
                endpoint.bind(("::1", 0))
            client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2**21)
            client.connect(sender.getsockname())
            sender.connect(client.getsockname())
            nonce = os.urandom(16)
            ledger = udp.Ledger(udp.RATE, nonce, 0)
            reader = udp.NativeReceiver(client, 1, ledger, udp.TAIL)
            with ThreadPoolExecutor(max_workers=1) as pool:
                start = time.perf_counter()
                task = pool.submit(reader.drain, start)
                try:
                    while not reader.state.ready and not task.done() and time.perf_counter() - start < 1:
                        time.sleep(0.001)
                    if task.done():
                        task.result()
                    self.assertTrue(reader.state.ready)
                    yield sender, reader, task, start
                finally:
                    reader.state.cancel = 1
                    task.result(timeout=2)

    def test_exact_bytes_and_arrival_order_on_the_existing_socket(self):
        with self.pair() as (sender, reader, task, start):
            nonce = reader.ledger.nonce
            for i in [0, 3, 3, 1, 255, 256, udp.RATE - 1]:
                sender.send(udp.payload(nonce, i))
            p = udp.payload(nonce, 4)
            for bad in (b"", p[:-1], p + b"\x00", udp.payload(nonce, udp.RATE),
                        p[:-1] + bytes([p[-1] ^ 1]), udp.payload(bytes(16), 6)):
                sender.send(bad)
            task.result(timeout=5)
            report = {"sink_bytes": 2**21}
            reader.finish(report, start)
            ledger = reader.ledger
            self.assertEqual((ledger.good, ledger.reordered, ledger.duplicates, ledger.bad), (6, 1, 1, 6))
            self.assertEqual(sum(report["received_100ms"]), 6)
            self.assertEqual(ledger.seen[:5], bytes([1, 1, 0, 1, 0]))
            self.assertGreater(ledger.last, start)
            self.assertGreater(ledger.gap, 0)

    def test_cancellation_of_an_idle_reader_does_not_close_the_client(self):
        with self.pair() as (sender, reader, task, _):
            reader.state.cancel = 1
            task.result(timeout=2)
            self.assertEqual(reader.good, 0)
            sender.send(b"still connected")
            reader.sock.settimeout(1)
            self.assertEqual(reader.sock.recv(32), b"still connected")


if __name__ == "__main__":
    unittest.main()
