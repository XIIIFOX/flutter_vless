"""Synthetic ABBA controls. No host-control process, network or device."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_udp_soak import fixture
import udp_abba as abba
from udp_soak import report
from udp_video import measure


def synthetic(folder, profile, offset, *, spike=False, wrong_switch=False, buffer=524288):
    """Produce complete independent raw clocks and run the actual pilot gates."""
    fixture(folder)
    (folder/"fanout-process.log").write_text("offline pilot\n")
    control = folder/"fanout-spike-control.log"
    host = [json.loads(v) for v in control.read_text().splitlines()]
    for row in host:
        for key in ("t", "swift", "from", "to"):
            if key in row:
                row[key] += offset
    control.write_text("\n".join(map(json.dumps, host)))
    raw = folder/"fanout-video-ipv4-guard.log"
    lines = raw.read_text().splitlines()
    enabled = ("-gather-" in profile) != wrong_switch
    for i, line in enumerate(lines):
        if line.startswith("FV_UDP_PEER="):
            lines[i] = f"FV_UDP_PEER={buffer},0,524288"
        if not line.startswith("FV_SPIKE="):
            continue
        row = json.loads(line[9:])
        if spike and row["time"] == 18:
            row["process"] += .1  # 55% on second 8, unchanged 5 s mean
        row["time"] += offset
        row["rss"] = 4096 if row["state"] == "start" else 4000
        n = row["verified"]//4096 if enabled else 0
        row["go"].update(gather_enabled=enabled, gather_calls=n, gather_joined=n, gather_extra=n*7,
                         gather_ns=n*70000, gather_max=70000 if n else 0,
                         read8_before=buffer, read8_after=buffer)
        lines[i] = "FV_SPIKE=" + json.dumps(row)
    raw.write_text("\n".join(lines))
    with patch.dict(os.environ, dict(FV_UDP_CHANNELS="true", FV_SENDER_TRACE="true", FV_SENDER_SLICES="true",
                                     FV_QUEUE_RELIEF=profile), clear=True):
        ok = measure(folder, False, drain=True, recovery=True)
        return 0 if report(folder, profile) and ok else 1


class ABBATests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        for k in ("channels", "host-control", "runner.txt", "inputs.txt"):
            (self.out/k).write_text("x86_64\n" if k == "runner.txt" else k)
        self.calls = []

    def campaign(self, **edits):
        def simulate(folder, profile):
            arm = folder.name.removeprefix("abba-")
            self.calls.append((arm, profile))
            self.assertTrue((folder/"channels").samefile(self.out/"channels"))
            self.assertTrue((folder/"host-control").samefile(self.out/"host-control"))
            options = edits.get(arm, {})
            if options.get("crash"):
                (folder/"fanout-video-ipv4-guard.log").write_text("unfinished\n")
                raise OSError("synthetic crash")
            return synthetic(folder, profile, options.get("offset", 300*len(self.calls)),
                             **{k: v for k, v in options.items() if k != "offset"})
        with contextlib.redirect_stdout(io.StringIO()):
            result = abba.execute(self.out, simulate)
        self.assertEqual(self.calls, list(abba.PLAN))
        self.assertEqual(json.loads((self.out/abba.MANIFEST).read_text()), result)
        return result

    def test_campaign_and_flat_artifact_restore(self):
        manifest = self.campaign()
        self.assertTrue(manifest["passed"])
        self.assertEqual(list(manifest["contrasts"]), ["B1-A1", "B2-A2"])
        self.assertEqual(manifest["contrasts"]["B1-A1"]["peak_1s_pct"], 0)
        self.assertEqual([a["arm"] for a in manifest["arms"]], ["A1", "B1", "B2", "A2"])
        self.assertEqual([a["receipt"]["gather"]["gather_calls"] for a in manifest["arms"]], [0,180,180,0])
        self.assertTrue(all(a["receipt"]["socket_us"] == 50 for a in manifest["arms"]))
        # Reconstruct an upload with no per-arm directories or binaries.
        flat = self.out/"uploaded"
        flat.mkdir()
        for p in self.out.iterdir():
            if p.name.startswith("fanout-") or p.name in abba.SHARED:
                (flat/p.name).write_bytes(p.read_bytes())
        dest = self.out/"restored"
        self.assertEqual(abba.restore(flat, dest), manifest)
        for arm, profile in abba.PLAN:
            folder = dest/arm
            self.assertEqual((folder/"runner.txt").read_text(), "x86_64\n")
            self.assertTrue(abba.inspect(folder, profile)[0]["gate"])
            self.assertTrue((folder/"fanout-video-ipv4-guard-before.txt").exists())
        with self.assertRaises(ValueError):
            abba.restore(flat, dest)
        (flat/"fanout-abba-A2-spike-control.log").write_text("tampered")
        with self.assertRaisesRegex(ValueError, "hash"):
            abba.restore(flat, self.out/"bad")

    def test_failed_peak_and_crash_do_not_cancel_other_arms(self):
        result = self.campaign(A1=dict(spike=True), B1=dict(crash=True))
        self.assertFalse(result["passed"])
        self.assertEqual([d["passed"] for d in result["arms"]], [False,False,True,True])
        self.assertAlmostEqual(result["arms"][0]["receipt"]["peak_1s_pct"], 55)
        self.assertAlmostEqual(result["arms"][0]["receipt"]["peak_5s_pct"], 45)
        self.assertTrue(result["arms"][1]["errors"])
        self.assertEqual(list(result["contrasts"]), ["B2-A2"])
        abba.restore(self.out, self.out/"partial")
        log = self.out/"partial/B1/fanout-video-ipv4-guard.log"
        self.assertEqual(log.read_text(), "unfinished\n")

    def test_wrong_gather_reused_clock_and_changed_default_buffer(self):
        result = self.campaign(B1=dict(wrong_switch=True), B2=dict(offset=300), A2=dict(buffer=786896))
        self.assertFalse(result["passed"])
        self.assertEqual([a["passed"] for a in result["arms"]], [True,False,False,False])
        self.assertIn("overlapping or repeated host clock", result["arms"][2]["errors"])
        self.assertIn("receive buffer changed", result["arms"][3]["errors"])

    def test_restore_bb8d029e_recomputes_missing_contrasts_preserving_failure(self):
        manifest = self.campaign(B1=dict(spike=True))
        old = {k: v for k, v in manifest.items() if k != "contrasts"}
        path = self.out/abba.MANIFEST
        path.write_text(json.dumps(old))
        restored = self.out/"legacy"
        result = abba.restore(self.out, restored)
        self.assertEqual(json.loads(path.read_text()), old)
        self.assertEqual(result, manifest)
        self.assertEqual(json.loads((restored/abba.MANIFEST).read_text()), manifest)
        self.assertFalse(result["passed"])
        self.assertAlmostEqual(result["contrasts"]["B1-A1"]["peak_1s_pct"], 10)
        self.assertEqual(result["contrasts"]["B2-A2"]["peak_1s_pct"], 0)
        manifest["contrasts"]["B1-A1"]["peak_1s_pct"] = 0
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, "contrast mismatch"):
            abba.restore(self.out, self.out/"tampered")

    def test_no_local_probe_or_implicit_mode(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ValueError, "isolated"):
            abba.run(self.out)
        with patch("udp_abba.subprocess.run") as child:
            child.return_value.returncode = 1
            self.assertEqual(abba.launch(self.out, abba.PLAN[0][1]), 1)
            self.assertEqual(child.call_args.kwargs["env"]["FV_QUEUE_RELIEF"], "credit-pilot-ipv4")
            self.assertEqual(child.call_args.args[0][-1], "--run")


if __name__ == "__main__":
    unittest.main()
