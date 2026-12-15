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
        base = dict(UDP_COPY_AB="true", UDP_ORIGIN_AB="false", UDP_RECEIVE_AB="false", UDP_ADAPTIVE_AB="false",
                    VLESS_FIXTURE_TRANSPORT="udp-copy-ab",
                    UDP_RECOVERY_PAIR="false", UDP_WORKER_AB="false", TCP_CHURN="false")
        with patch.object(cp.udp, "admit") as admit, patch.object(cp.ab, "hashes", return_value=cp.ab.PINNED):
            with patch.dict(os.environ, base):
                self.assertEqual(cp.admit(Path("fixture")), "copy")
                admit.assert_called_once_with(Path("fixture"), None, False, False)
            with patch.dict(os.environ, {**base, "UDP_COPY_AB": "false", "UDP_RECEIVE_AB": "true",
                                          "VLESS_FIXTURE_TRANSPORT": "udp-receive-ab"}):
                self.assertEqual(cp.admit(Path("fixture")), "receive")
            with patch.dict(os.environ, {**base, "UDP_RECEIVE_AB": "true"}), self.assertRaises(SystemExit):
                cp.admit(Path("fixture"))
            with patch.dict(os.environ, {**base, "UDP_ADAPTIVE_AB": "true"}), self.assertRaises(SystemExit):
                cp.admit(Path("fixture"))
            with patch.dict(os.environ, {**base, "UDP_ADAPTIVE_AB": "true", "UDP_COPY_AB": "false",
                                          "VLESS_FIXTURE_TRANSPORT": "udp-adaptive-ab"}):
                self.assertEqual(cp.admit(Path("fixture")), "adaptive")
            with patch.dict(os.environ, {**base, "UDP_ORIGIN_AB": "true", "UDP_COPY_AB": "false",
                                          "VLESS_FIXTURE_TRANSPORT": "udp-origin-ab"}):
                self.assertEqual(cp.admit(Path("fixture")), "origin")
            with patch.dict(os.environ, {**base, "UDP_ORIGIN_AB": "true"}), self.assertRaises(SystemExit):
                cp.admit(Path("fixture"))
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

    def pair(self, identical=False, mode="copy", factor="queue", instrument=False):
        def fake_build(source, target, arm, mode, *, checkpoints):
            self.assertIs(checkpoints, instrument)
            (target / cp.TUN).write_bytes(b"same" if identical else arm.encode())
            return dict(tun_sha256=cp.digest(target / cp.TUN))
        with patch.object(cp, "require_clean"), patch.object(cp, "build", fake_build):
            return cp.CopyPair(self.directory, mode, factor=factor, checkpoints=instrument)

    def test_limit_checkpoint_worker_to_sustained(self):
        for mode, factor in (("copy","queue"),("origin","queue"),("origin","phase")):
            with self.assertRaises(ValueError):
                self.pair(mode=mode, factor=factor, instrument=True)
        self.pair(mode="origin", factor="parallelism", instrument=True)

    def test_refuse_identical_rebuilds(self):
        with self.assertRaises(AssertionError):
            self.pair(identical=True)

    def test_receive_changes_only_socket_setup(self):
        raw = (b"func (ss *Socks5) DialUDP(*M.Metadata) (_ net.PacketConn, err error) {\n"
               b'\tpc, err := dialer.ListenPacket("udp", "")\n\tif err != nil { return }\n'
               b"\tgo func() { pc.Close() }()\n}\n"
               b"func ReadFrom() {\n\taddr, payload, err := socks5.DecodeUDPPacket(b)\n\tcopy(b, payload)\n}\n")
        for source in (raw, raw.replace(b"\n", b"\r\n")):
            result = cp.receive_buffer(source)
            self.assertEqual(result.split(b"go func()")[1], source.split(b"go func()")[1])
            self.assertEqual(result.count(b"fixtureReceiveBuffer("), 1)
            self.assertLess(result.index(b"fixtureReceiveBuffer("), result.index(b"go func()"))
            adaptive = cp.receive_buffer(source, adaptive=True)
            self.assertNotIn(b"fixtureReceiveBuffer(", adaptive)
            self.assertEqual(adaptive.count(b"pc = fixtureAdaptiveSocket("), 1)
            self.assertEqual(adaptive.split(b"go func()")[1], source.split(b"go func()")[1])
            with self.assertRaises(ValueError):
                cp.receive_buffer(cp.bounded(source))

    def test_missing_or_unverified_capacity_is_not_accepted(self):
        pair = self.pair(mode="receive")
        trial = cp.ab.Trial(4, "udp-ipv4", "B", None)
        report = dict(transport="udp-ipv4", arm="B", samples=dict(udp=[dict(processes=dict(tun2socks=dict(pid=9)))]))
        path = self.directory / "receive-B" / "udp-receive-9.json"
        with self.assertRaises(AssertionError):
            pair.receive_receipt(report, trial)
        receipt = dict(pid=9, family=4, before=65536, requested=524288, after=524288, status="ok")
        for key, bad in dict(pid=10, family=6, before=524288, after=65536, status="set_failed").items():
            path.write_text(json.dumps({**receipt, key: bad}))
            with self.assertRaises(AssertionError):
                pair.receive_receipt(report, trial)
        path.write_text(json.dumps(receipt))
        self.assertEqual(pair.receive_receipt(report, trial), receipt)
        self.assertFalse(path.exists())

    def test_adaptive_requires_active_window_and_separate_receipt(self):
        pair = self.pair(mode="adaptive")
        trial = cp.ab.Trial(4, "udp-ipv6", "B", None)
        report = dict(transport="udp-ipv6", arm="B", samples=dict(udp=[dict(processes=dict(tun2socks=dict(pid=7)))]))
        path = self.directory / "adaptive-B" / "udp-adaptive-7.json"
        receipt = dict(pid=7, family=6, before=131072, requested=524288, after=524288, status="ok",
                       budget=8388608, burst=32, window_us=7500)
        for key, bad in dict(budget=9999, burst=2, window_us=100001, status="budget").items():
            path.write_text(json.dumps({**receipt, key: bad}))
            with self.assertRaises(AssertionError):
                pair.receive_receipt(report, trial)
        path.write_text(json.dumps(receipt))
        self.assertEqual(pair.receive_receipt(report, trial), receipt)

    @patch.dict(os.environ, {"GITHUB_SHA": "abc"})
    def test_adaptive_keeps_delivery_and_cpu_verdicts_separate(self):
        pair = self.pair(mode="adaptive")
        def run(*args, **kwargs):
            synthetic_run(*args, **kwargs)
            udp = args[2]["udp"]
            udp["cycles"]["sampled_packets"] = 245760
            udp["checks"].update(cpu_coverage=True, worker_cpu_coverage=False)
            udp["timeline"].update(sender_pauses=[], sent_within_100ms_of_resume=0,
                                   missing_within_100ms_of_resume=0)
        with patch.object(cp.ab, "PINNED", self.original), patch.object(cp.ab.soak, "run", run), \
                patch.object(pair, "verify_cleanup"), patch.object(pair, "receive_receipt", return_value={}) as receipt:
            result = cp.ab.compare(self.directory, None, None, copy_pair=pair)
        self.assertFalse(result["passed"])
        self.assertEqual(receipt.call_count, 4)
        self.assertEqual(result["adaptive_ab"]["mode"], "adaptive")
        for row in result["trials"]:
            self.assertTrue(row["file"].startswith("udp-adaptive-ab-"))
            self.assertTrue(row["checks"]["exact_delivery"])
            self.assertFalse(row["cpu_usable"])

    @patch.dict(os.environ, {"GITHUB_SHA": "abc"})
    def test_receive_sequence_keeps_copy_mode_out(self):
        pair = self.pair(mode="receive")
        def run(*args, **kwargs):
            report = args[2]
            self.assertNotIn("GOMAXPROCS", kwargs["udp_trial"].environment())
            synthetic_run(*args, **kwargs)
            report["udp"]["cycles"]["sampled_packets"] = 245760
            if report["arm"] == "B":
                report["samples"]["udp"] = [dict(processes=dict(tun2socks=dict(pid=9)))]
                path = args[0].parent / "udp-receive-9.json"
                self.assertFalse(path.exists())
                path.write_text(json.dumps(dict(pid=9, family=int(report["transport"][-1]),
                                                before=65536, requested=524288, after=524288, status="ok")))

        with patch.object(cp.ab, "PINNED", self.original), patch.object(cp.ab.soak, "run", run), \
                patch.object(pair, "verify_cleanup"):
            result = cp.ab.compare(self.directory, None, None, copy_pair=pair)
        self.assertTrue(result["passed"])
        self.assertNotIn("copy_ab", result)
        self.assertEqual(result["receive_ab"]["mode"], "receive")
        for row in result["trials"]:
            self.assertTrue(row["file"].startswith("udp-receive-ab-"))
            self.assertEqual("receive_buffer" in row, row["arm"] == "B")

    def test_origin_profile_has_one_udp_only_option(self):
        from unittest.mock import Mock
        import runtime_udp_origin as origin
        address = "192.0.2.1"
        endpoint = Mock(address=address)
        endpoint.relay.getsockname.return_value = (address, 42)
        target = dict(tag="udp-origin", protocol="socks", settings=dict(servers=[dict(address=address, port=42)]))
        config = dict(outbounds=[dict(tag="unrelated"), target])
        baseline = json.dumps(config)
        with patch.object(origin, "capability", return_value={"before": 131072, "after": 524288}):
            for arm in ("A", "B"):
                report = {}
                origin.configure(config, endpoint, arm, report)
                self.assertIsNone(report["origin_socket"]["xray_readback"])
                if arm == "B":
                    self.assertEqual(target.pop("streamSettings"), {"sockopt": {"customSockopt": [
                        dict(system="windows", network="udp", level="65535", opt="4098", type="int", value="524288")]}})
                self.assertEqual(json.dumps(config), baseline)
            target["settings"]["servers"][0]["port"] = 17
            with self.assertRaises(AssertionError):
                origin.configure(config, endpoint, "B", {})
        worker = Mock()
        worker.net_connections.return_value = [Mock(laddr=Mock(ip="::",port=77))]
        origin.witness(report, endpoint, (address, 77), worker, "before")
        origin.witness(report, endpoint, (address, 78), worker, "after")
        self.assertTrue(report["origin_socket"]["before"])
        self.assertFalse(report["origin_socket"]["after"])

    @patch.dict(os.environ, {"GITHUB_SHA": "abc"})
    def test_origin_pair_keeps_both_adaptive_and_retains_failures(self):
        self.exercise_origin("queue")

    @patch.dict(os.environ, {"GITHUB_SHA": "abc"})
    def test_origin_parallel_changes_only_workers(self):
        self.exercise_origin("parallelism")

    @patch.dict(os.environ, {"GITHUB_SHA": "abc"})
    def test_origin_phase_changes_only_group_timing(self):
        self.exercise_origin("phase")

    def test_foreign_factor_rejected(self):
        with self.assertRaises(ValueError):
            self.pair(mode="adaptive", factor="phase")
        with self.assertRaises(ValueError):
            self.pair(mode="origin", factor="invalid")

    def exercise_origin(self, factor):
        pair = self.pair(mode="origin", factor=factor)
        self.assertEqual(pair.probe("A"), pair.probe("B"))
        def run(*args, **kwargs):
            report = args[2]
            trial = kwargs["udp_trial"]
            self.assertEqual(trial.origin_arm, report["arm"] if factor == "queue" else "B")
            self.assertEqual(trial.environment().get("GOMAXPROCS"),
                             "1" if factor == "parallelism" and report["arm"] == "B" else None)
            self.assertEqual(report.get("phase_arm"), report["arm"] if factor == "phase" else None)
            synthetic_run(*args, **kwargs)
            if factor == "phase":
                report["udp"]["phase"] = dict(arm=report["arm"], observed=True)
            report["origin_socket"] = dict(before=True, after=True)
            data = report["udp"]
            data["cycles"]["sampled_packets"] = 245760
            data["checks"].update(cpu=False, cpu_coverage=True, worker_cpu_coverage=True)
            data.update(cpu_diagnostics={}, peak_cpu_pct=102.5)
            data["timeline"].update(sender_pauses=[], sent_within_100ms_of_resume=0, missing_within_100ms_of_resume=0)
            if report["transport"] == "udp-ipv6":
                data.update(verified=245750, missing=10)
                data["origin"].update(datagrams=245750)
                data["timeline"]["missing_ids"] = 10
        with patch.object(cp.ab, "PINNED", self.original), patch.object(cp.ab.soak, "run", run), \
                patch.object(pair, "verify_cleanup"), patch.object(pair, "receive_receipt", return_value={}) as receipts:
            summary = cp.ab.compare(self.directory, None, None, copy_pair=pair)
        self.assertFalse(summary["passed"])
        self.assertEqual(receipts.call_count, 8)
        self.assertEqual(len({t["tun_sha256"] for t in summary["trials"]}), 1)
        self.assertEqual(sum(t["missing"] for t in summary["trials"]), 40)
        self.assertEqual(sum(t["checks"]["exact_delivery"] for t in summary["trials"]), 4)

    def test_qpc_cross_check_preserves_cpu_gate(self):
        import runtime_udp_origin as origin
        rows = [dict(qpc_s=i*5., processes={role: dict(user_seconds=i, kernel_seconds=i*1.5625)
                                             for role in cp.ab.ROLES}) for i in (0, 1)]
        windows = [dict(cpu_pct=102.5, end_s=5., verified=100,
                        workers={role: dict(cpu_seconds=2.5625, cycles=1000) for role in cp.ab.ROLES})]
        result = origin.cpu_diagnostics(rows, windows, cp.ab.ROLES)
        self.assertEqual(result["qpc_peak_pct"], 102.5)
        self.assertEqual(result["intervals_at_or_above_50"], 1)
        self.assertEqual(windows[0]["cpu_pct"], 102.5)
        self.assertEqual(result["peak_workers"]["xray"]["cycles_per_verified"], 10)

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
