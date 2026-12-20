"""Offline checks for the release IPv6 Wintun test, including negative controls."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_exact_delivery_and_gate_controls(self):
        ledger = udp.Ledger(udp.RATE, self.nonce, 0)
        for i in range(udp.RATE):
            ledger.accept(udp.payload(self.nonce, i), (i + 1) / udp.RATE)
        r = ledger.result(udp.RATE, 1, 0)
        self.assertEqual(r["mbps"], 41.94304)
        r.update(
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
