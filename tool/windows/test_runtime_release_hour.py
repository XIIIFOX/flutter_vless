"""Local loopback controls. No system proxy, Wintun, or external traffic."""
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
import socketserver
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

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

    def test_managed_archive_matches_setup_and_excludes_the_previous_worker(self):
        data = hour.TUN_ZIP.read_bytes()
        files = hour.validate_worker(data)
        setup = (hour.ROOT / "lib/src/setup/windows.dart").read_text(encoding="utf-8")
        for value in (hour.TUN_ZIP_SHA256, hour.TUN_LICENSE_SHA256, hour.PINS["tun2socks.exe"]):
            self.assertIn(value, setup)
        self.assertNotEqual(hashlib.sha256(files["tun2socks.exe"]).hexdigest(),
                            hour.release.PINNED["tun2socks.exe"])
        with self.assertRaisesRegex(ValueError, "archive digest"):
            hour.validate_worker(data + b"changed")
        with patch.object(hour, "TUN_LICENSE_SHA256", "0" * 64), self.assertRaisesRegex(ValueError, "helper digest"):
            hour.validate_worker(data)

    def test_go_stats_uses_owned_loopback_and_checks_counter_consistency(self):
        with patch.object(hour.subprocess, "check_output",
                          return_value='{"Alloc":"7","Sys":"8","NumGC":2}') as call:
            row = hour.go_stats("xray.exe", 10086)
            self.assertIn("-server=127.0.0.1:10086", call.call_args.args[0])
            self.assertEqual((row["numgc"], row["liveobjects"]), (2, 0))
        with patch.object(hour.subprocess, "check_output", return_value='{"Alloc":"7","Sys":"1"}'):
            with self.assertRaises(AssertionError):
                hour.go_stats("xray.exe", 10086)

    def test_staged_inputs_are_bound_to_installer_and_cannot_replace_existing_worker(self):
        manifest = b"fixture receipt"
        manifest_hash = hashlib.sha256(manifest).hexdigest()
        with TemporaryDirectory() as temp, patch.object(hour.published, "TAG", "xray-windows-v26.12.22-r1"), \
                patch.object(hour.published, "MANIFEST_SHA256", manifest_hash):
            folder = Path(temp)
            proof = folder / "published-runtime-results.json"
            receipt = dict(success=True, runtime_source="published", tag=hour.published.TAG,
                           producer_head=hour.published.PRODUCER_HEAD,
                           manifest_sha256=manifest_hash, archive_sha256=hour.published.ZIP_SHA256,
                           core_sha256=hour.published.CORE_SHA256)
            (folder / "published-runtime-manifest-results.json").write_bytes(manifest)
            for key, invalid in (("runtime_source", "build"), ("tag", "old"), ("producer_head", "foreign"),
                                 ("archive_sha256", "different"), ("core_sha256", "different")):
                proof.write_text(json.dumps({**receipt, key: invalid}))
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "receipt"):
                    hour.prepare(folder)
            worker = folder / "tun2socks.exe"
            self.assertFalse(worker.exists())
            proof.write_text(json.dumps(receipt))
            worker.write_bytes(b"existing")
            with self.assertRaises(FileExistsError):
                hour.prepare(folder)
            self.assertEqual(worker.read_bytes(), b"existing")

    def test_setup_zip_and_staged_files_match(self):
        with TemporaryDirectory() as temp, patch.object(hour.published, "TAG", "xray-windows-v26.12.22-r1"):
            folder = Path(temp)
            (folder / "published-runtime-manifest-results.json").write_bytes(b"fixture")
            (folder / "published-runtime-results.json").write_text(json.dumps(dict(
                success=True, runtime_source="published", tag=hour.published.TAG,
                producer_head=hour.published.PRODUCER_HEAD,
                manifest_sha256=hour.published.MANIFEST_SHA256, archive_sha256=hour.published.ZIP_SHA256,
                core_sha256=hour.published.CORE_SHA256)))
            original = hour.release.digest

            def managed_digest(path):
                if path.name == "published-runtime-manifest-results.json":
                    return hour.published.MANIFEST_SHA256
                if path.name in ("xray.exe", "geoip.dat", "geosite.dat"):
                    return hour.PINS[path.name]
                return original(path)

            with patch.object(hour.release, "digest", side_effect=managed_digest):
                result = hour.prepare(folder)
            self.assertEqual(result["helper_archive_sha256"], hour.TUN_ZIP_SHA256)
            for name in ("tun2socks.exe", "wintun.dll"):
                self.assertEqual(original(folder / name), hour.PINS[name])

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
