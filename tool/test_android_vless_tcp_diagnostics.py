import contextlib
import errno
import io
import json
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import android_protection_fixture as protection
from android_vless_soak_fixture import BulkOrigin
import android_vless_tcp_diagnostics as diagnostics


ORIGIN, ORIGIN_CLIENT, PEER = 19123, 35008, 19124
ORIGIN_TX = (
    f"ESTAB 0 65536 127.0.0.1:{ORIGIN} 127.0.0.1:{ORIGIN_CLIENT} "
    "sk:108 lastsnd:700 timer:(persist,171ms,3) bytes_acked:1800000 notsent:64016"
)
PEER_FROM_ORIGIN = (
    f"tcp ESTAB 65536 0 127.0.0.1:{ORIGIN_CLIENT} 127.0.0.1:{ORIGIN} "
    "sk:109 bytes_received:1800000"
)
PEER_TO_GUEST = (
    f"ESTAB 0 23106 127.0.0.1:{PEER} 127.0.0.1:35901 "
    "sk:1ae ino:2345 retrans:4/25 bytes_sent:1800000 snd_wnd:0 cgroup:irrelevant"
)
FRESH_PEER = f"ESTAB 0 0 127.0.0.1:{PEER} 127.0.0.1:35902 sk:1af bytes_sent:38"
OWNED = "\n".join((ORIGIN_TX, PEER_FROM_ORIGIN, PEER_TO_GUEST))


class HostTcpDiagnosticsTest(unittest.TestCase):
    def test_extracts_only_numeric_loopback_sockets_for_the_bulk_transfer(self):
        extra = (f"\nESTAB 1 1 127.0.0.1:35009 127.0.0.1:{ORIGIN} sk:181 bytes_received:70"
                 f"\nESTAB 1 1 192.0.2.1:{PEER} 192.0.2.2:35901 sk:182 bytes_received:80")
        sockets, identity = diagnostics.parse_owned_sockets(OWNED + extra, ORIGIN, ORIGIN_CLIENT, PEER, None)
        self.assertEqual(set(sockets), {"origin_tx", "peer_from_origin", "peer_to_guest"})
        self.assertEqual(sockets["origin_tx"]["send_queue"], 65536)
        self.assertEqual(sockets["origin_tx"]["timer"], "persist")
        self.assertEqual(sockets["origin_tx"]["timer_retrans"], 3)
        self.assertEqual(sockets["peer_from_origin"]["recv_queue"], 65536)
        self.assertEqual(sockets["peer_to_guest"]["retrans_total"], 25)
        self.assertEqual(sockets["peer_to_guest"]["snd_wnd"], 0)
        self.assertNotRegex(json.dumps(sockets), r"127\.0\.0\.1|irrelevant|1ae|2345")

        sockets, _ = diagnostics.parse_owned_sockets(
            FRESH_PEER + "\n" + OWNED, ORIGIN, ORIGIN_CLIENT, PEER, identity)
        self.assertEqual(sockets["peer_to_guest"]["bytes_sent"], 1800000)
        sockets, _ = diagnostics.parse_owned_sockets(
            FRESH_PEER, ORIGIN, ORIGIN_CLIENT, PEER, identity)
        self.assertNotIn("peer_to_guest", sockets)
        sockets, identity = diagnostics.parse_owned_sockets(
            FRESH_PEER + "\n" + OWNED, ORIGIN, ORIGIN_CLIENT, PEER, None)
        self.assertIsNone(identity)
        self.assertNotIn("peer_to_guest", sockets)

    def test_inactivity_and_fresh_probe_dump_only_bounded_receipts(self):
        monitor = diagnostics.HostTcpDiagnostics("/usr/bin/ss", ORIGIN, PEER)
        out = io.StringIO()
        with (contextlib.redirect_stdout(out),
              patch.object(diagnostics, "clock_sample", return_value=(0, 100000)) as clock,
              patch.object(diagnostics.subprocess, "run",
                           return_value=subprocess.CompletedProcess([], 0, stdout=OWNED)) as ss):
            transfer = monitor.begin(ORIGIN_CLIENT)
            for second in range(1, diagnostics.RING_SAMPLES + 8):
                clock.return_value = (second * 1000, 100000 + second * 1000)
                monitor.progress(transfer, second * 1_048_576)
                monitor.sample(transfer)
            self.assertEqual(out.getvalue(), "")
            healthy_count = transfer.complete_bytes
            monitor.capture("fresh_probe")
            monitor.capture("fresh_probe")
            clock.return_value = (clock.return_value[0] + 4000, clock.return_value[1] + 4000)
            monitor.sample(transfer)
            monitor.sample(transfer)
        receipts = [json.loads(line.removeprefix("SUSTAINED HOST TCP ")) for line in out.getvalue().splitlines()]
        self.assertEqual([row["reason"] for row in receipts], ["fresh_probe", "origin_no_progress"])
        self.assertTrue(all(row["complete_bytes"] == healthy_count for row in receipts))
        self.assertTrue(all(len(row["samples"]) == diagnostics.RING_SAMPLES for row in receipts))
        self.assertEqual(receipts[1]["host_monotonic_ms"] - receipts[1]["last_progress_ms"], 4000)
        self.assertEqual(ss.call_args.kwargs["timeout"], 0.5)

    def test_external_failure_dumps_before_close_even_if_sender_finished(self):
        monitor = diagnostics.HostTcpDiagnostics("/usr/bin/ss", ORIGIN, PEER)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), monitor:
            transfer = monitor.begin(ORIGIN_CLIENT)
            with patch.object(diagnostics.subprocess, "run",
                              side_effect=subprocess.TimeoutExpired("ss", timeout=0.5)):
                monitor.sample(transfer)
            monitor.finish(transfer)
            monitor.request_capture()
        receipt = json.loads(out.getvalue().removeprefix("SUSTAINED HOST TCP "))
        self.assertEqual(receipt["reason"], "guest_failure")
        self.assertFalse(receipt["samples"][0]["available"])
        self.assertEqual(receipt["samples"][0]["sockets"], {})

    def test_sender_failure_receipt_counts_only_completed_writes(self):
        monitor = diagnostics.HostTcpDiagnostics("/usr/bin/ss", ORIGIN, PEER)
        handler = object.__new__(BulkOrigin)
        handler.server = SimpleNamespace(diagnostics=monitor, payload=b"body", token="private")
        connection = SimpleNamespace(getpeername=lambda: ("127.0.0.1", ORIGIN_CLIENT))
        accepted = []

        def send(data):
            if len(accepted) == 3:
                raise ConnectionResetError(errno.ECONNRESET, "fixture socket closed")
            accepted.append(data)

        connection.sendall = send
        out = io.StringIO()
        clock = SimpleNamespace(monotonic=lambda: 0, sleep=lambda _delay: None)
        with contextlib.redirect_stdout(out), patch.object(protection, "time", clock):
            with self.assertRaises(ConnectionResetError):
                handler.send_body(connection, 10)
        failure, evidence = out.getvalue().splitlines()
        self.assertIn("completeBytes=8", failure)
        self.assertNotIn("private", evidence)
        receipt = json.loads(evidence.removeprefix("SUSTAINED HOST TCP "))
        self.assertEqual(receipt["reason"], "origin_send_error")
        self.assertEqual(receipt["complete_bytes"], 8)
        self.assertTrue(monitor.transfer.finished)


if __name__ == "__main__":
    unittest.main()
