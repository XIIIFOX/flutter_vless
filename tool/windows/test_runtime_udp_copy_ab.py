"""Offline admission, binary provenance and scheduling tests for the copy A/B."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import runtime_udp_copy_ab as cp
from test_runtime_udp_worker_ab import synthetic_run


class CopyFixtureTest(unittest.TestCase):
    def test_only_one_decoder_change(self):
        raw = b"\taddr, payload, err := socks5.DecodeUDPPacket(b)\r\n\tcopy(b, payload)\r\n"
        self.assertEqual(cp.bounded(raw), raw.replace(b"(b)", b"(b[:n])"))
        for bad in (raw * 2, cp.bounded(raw), raw.split(b"copy")[0]):
            with self.assertRaises(ValueError):
                cp.bounded(bad)

    def test_requires_own_dispatch_and_published_pins(self):
        base = dict(UDP_COPY_AB="true", VLESS_FIXTURE_TRANSPORT="udp-copy-ab",
                    UDP_RECOVERY_PAIR="false", UDP_WORKER_AB="false", TCP_CHURN="false")
        with patch.object(cp.udp, "admit") as admit, patch.object(cp.ab, "hashes", return_value=cp.ab.PINNED):
            with patch.dict(os.environ, base):
                cp.admit(Path("fixture"))
                admit.assert_called_once_with(Path("fixture"), None, False, False)
            for key, bad in dict(UDP_COPY_AB="false", VLESS_FIXTURE_TRANSPORT="udp-worker-ab",
                                 UDP_WORKER_AB="true", UDP_RECOVERY_PAIR="true", TCP_CHURN="true").items():
                with patch.dict(os.environ, {**base, key: bad}), self.assertRaises(SystemExit):
                    cp.admit(Path("fixture"))
            with patch.dict(os.environ, base), patch.object(cp.ab, "hashes", return_value={}):
                with self.assertRaises(AssertionError):
                    cp.admit(Path("fixture"))

    def test_dirty_or_wrong_source_refused(self):
        for head, changes in (("bad", b""), (cp.REVISION, b"M go.sum")):
            with patch.object(cp.subprocess, "check_output", side_effect=[head, changes]):
                with self.assertRaises(AssertionError):
                    cp.require_clean(Path("source"))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / "windows-transport"
        self.directory.mkdir()
        for name in (*cp.SHARED, cp.TUN):
            (self.directory / name).write_bytes(name.encode())
        self.original = cp.ab.hashes(self.directory)
        source = self.directory.parent / "windows-copy-src"
        source.mkdir()
        (source / "go.sum").write_text("test data")

    def pair(self, identical=False):
        def fake_build(source, target, arm):
            (target / cp.TUN).write_bytes(b"same" if identical else arm.encode())
            return dict(tun_sha256=cp.digest(target / cp.TUN))
        with patch.object(cp, "require_clean"), patch.object(cp, "build", fake_build):
            return cp.CopyPair(self.directory)

    def test_refuse_identical_rebuilds(self):
        with self.assertRaises(AssertionError):
            self.pair(identical=True)

    def test_verify_each_arm_before_use(self):
        pair = self.pair()
        for arm, name in (("A", "xray.exe"), ("B", cp.TUN)):
            path = pair.probe(arm).parent / name
            path.write_bytes(b"unexpected change")
            with self.assertRaises(AssertionError):
                pair.probe(arm)
        self.assertEqual(cp.ab.hashes(self.directory), self.original)

    @patch.dict(os.environ, {"GITHUB_SHA": "abc"})
    def test_copy_only_preserves_default_and_balanced_load(self):
        pair = self.pair()
        used = []
        def run(*args, **kwargs):
            probe, directory, report = args[:3]
            self.assertEqual(directory, self.directory)
            self.assertNotIn("GOMAXPROCS", kwargs["udp_trial"].environment())
            self.assertEqual(probe, pair.probe(report["arm"]))
            synthetic_run(*args, **kwargs)
            report["udp"]["cycles"]["sampled_packets"] = 245760
            used.append((report["transport"], report["arm"]))

        with patch.object(cp.ab, "PINNED", self.original), patch.object(cp.ab.soak, "run", run), \
                patch.object(pair, "verify_cleanup") as tidy:
            result = cp.ab.compare(self.directory, None, None, copy_pair=pair)
        self.assertEqual(tuple(used), cp.ab.ORDER)
        self.assertEqual(tidy.call_count, 8)
        self.assertTrue(result["passed"])
        self.assertEqual(cp.ab.hashes(self.directory), self.original)
        for trial in result["trials"]:
            record = json.loads((self.directory / trial["file"]).read_text())
            self.assertEqual(record["tun_sha256"], pair.receipt["arms"][trial["arm"]]["tun_sha256"])


if __name__ == "__main__":
    unittest.main()
