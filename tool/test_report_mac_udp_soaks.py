"""Synthetic Actions artifacts only. Never invoke a VPN, runner or device."""
import copy
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import report_mac_udp_soaks as mac
from report_udp_hours import summarize


def artifact(folder, family="ipv4", *, seconds=180, spike=None):
    folder.mkdir()
    # Isolate fixture imports from the main reporting tools.
    subprocess.run([sys.executable, "-B", "-c",
                    "from test_udp_soak import fixture; import sys; from pathlib import Path; "
                    "fixture(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3])",
                    folder, str(seconds), family], cwd=mac.REPLAY.parent, check=True)
    (folder/"runner.txt").write_text(("arm64" if family == "ipv4" else "x86_64") + "\nPrivate runner path\n")
    log = folder / f"fanout-video-{family}-guard.log"
    other, frames, windows = [], [], []
    for line in log.read_text().splitlines():
        tag, _, value = line.partition("=")
        if tag == "FV_SPIKE":
            frames.append(json.loads(value))
        elif tag == "FV_UDP_VIDEO_WINDOW":
            windows.append(json.loads(value))
        elif tag == "FV_UDP_VIDEO":
            total = json.loads(value)
        else:
            other.append(line)
    # The small unit fixture has independent fake RSS in its two streams.
    # Here both represent one clock and must agree at the original edges.
    for i, frame in enumerate(frames):
        frame["rss"] = 4000 if i else 4096
    if spike == "missing":
        del frames[2]
    elif spike == "crossing":
        frames[60]["time"] += .002
        frames[60]["process"] += .2
        for w, sign in ((windows[11], 1), (windows[12], -1)):
            dt = 5 + sign*.002
            for key in ("remaining_cpu_pct", "cpu_pct", "client_cpu_pct", "origin_cpu_pct", "hev_cpu_pct",
                        "mbit_s", "offered_mbit_s"):
                extra = 20*sign if key in ("remaining_cpu_pct", "cpu_pct") else 0
                w[key] = (5*w[key]+extra)/dt
            w["seconds"] = dt
        windows[11]["elapsed_s"] += .002
    elif spike == "tail":
        dt, peak = .001, 83.25
        frames[-4]["state"] = "transfer"
        frames.insert(-3, copy.deepcopy(frames[-4]))
        frames[-4]["state"] = "end"
        for frame in frames[-4:]:
            frame["time"] += dt
            frame["process"] += dt*peak/100
        windows.append(dict(windows[-1], window=len(windows)+1, seconds=dt, elapsed_s=seconds+dt,
                            cpu_pct=peak, remaining_cpu_pct=peak, client_cpu_pct=0, origin_cpu_pct=0,
                            hev_cpu_pct=0, sent=0, received=0, bytes=0, mbit_s=0, offered_mbit_s=0))
        for key in ("remaining_cpu_pct", "cpu_pct", "client_cpu_pct", "origin_cpu_pct", "hev_cpu_pct",
                    "mbit_s", "offered_mbit_s"):
            total[key] = (seconds*total[key]+dt*windows[-1][key])/(seconds+dt)
        total["seconds"] += dt
    other.extend("FV_SPIKE=" + json.dumps(frame) for frame in frames)
    other.extend("FV_UDP_VIDEO_WINDOW=" + json.dumps(w) for w in windows)
    other.append("FV_UDP_VIDEO=" + json.dumps(total))
    log.write_text("\n".join(other))
    profile = ("credit-hour-" if seconds == 3600 else "credit-pilot-") + family
    generated = subprocess.run([sys.executable, "-B", mac.REPLAY, folder, profile], capture_output=True)
    if generated.returncode != int(bool(spike)):
        raise AssertionError(generated.stdout + generated.stderr)
    return log


def campaign(folder, variant):
    """Run only the synthetic fixtures, including the real ABBA manifest writer."""
    folder.mkdir()
    subprocess.run([sys.executable, "-B", "-c", """
import sys
from pathlib import Path
import udp_abba as abba
from test_udp_abba import synthetic
folder, variant = Path(sys.argv[1]), sys.argv[2]
for name in (*abba.SHARED, "channels", "host-control"):
    (folder/name).write_text("x86_64\\n" if name == "runner.txt" else name)
def simulate(leg, profile):
    arm = leg.name.removeprefix("abba-")
    offset = 300*(1 + abba.PLAN.index((arm, profile)))
    return synthetic(leg, profile, offset, spike=variant == "spike" and arm == "B1",
                     buffer=786896 if variant == "buffer" and arm == "A2" else 524288)
abba.execute(folder, simulate)
""", folder, variant], cwd=mac.REPLAY.parent, stdout=subprocess.DEVNULL, check=True)


class MacSoaks(unittest.TestCase):
    def test_incomplete_clock_and_latency_are_not_high_cpu(self):
        issues = ["invalid 1s CPU clock at 299", "incomplete 1s CPU clock", "group latency maximum"]
        self.assertEqual(mac.reasons(issues), "clock latency")
        self.assertEqual(mac.reasons(issues + ["1s CPU p99 limit"]), "clock cpu latency")

    def test_fifo_recalculates_both_percentiles_and_preserves_tail(self):
        artifact(self.source, spike="tail")
        # Exercise only the CSV gate on a synthetic pair of aligned clocks.
        # The original synthetic artifact retains the historical, stricter gate.
        mac.export(self.out, self.specs)
        record, = mac.read(self.out, mac.SUMMARY)
        samples = mac.read(self.out, mac.INTERVALS)
        self.assertIn("cpu", mac.indexed(record, samples)[0]["flags"])
        record.update(mode="credit-pilot-fifo-ipv4", passed="True", issues="", cpu_mean_warning="True")
        n = int(record["sent"]) + 1
        record.update(dict.fromkeys(mac.FIFO_FLOW, "0"))
        record.update(read8_packets=str(n), peer_writes=str(n), hev_reads=str(n), queue_heads="1",
                      queue_queued=str(n-5), queue_popped=str(n-5), spill_sent="4", spill_seen="4",
                      spill_started="1", spill_resumed="1", spill_peak="4", queue_overflow="1",
                      fifo_drained="True")
        for step in (1, 5):
            values = [float(w["cpu_pct"]) for w in samples if w["step_s"] == str(step)]
            record[f"p99_{step}s_pct"] = str(sorted(values[:-1])[(99*(len(values)-1)-1)//100])
        trial = mac.indexed(record, samples)[0]
        self.assertEqual(trial["flags"], "short pilot")
        self.assertAlmostEqual(trial["cpu_peak_pct"], 83.25)
        failed = mac.indexed(dict(record, passed="False", issues="latency"), samples)[0]
        self.assertEqual(failed["flags"], "source short latency pilot")
        for key in mac.FIFO_STATUS:
            with self.assertRaises(ValueError):
                mac.indexed(dict(record, **{key: "0"}), samples)
        for key in mac.FIFO_FLOW:
            with self.subTest(field=key), self.assertRaises(ValueError):
                bad = "False" if key == "fifo_drained" else str(int(record[key]) + 1)
                mac.indexed(dict(record, **{key: bad}), samples)
        # A completely drained bridge can coexist with upstream loss.
        fewer = dict(record, read8_packets=str(n-1), peer_writes=str(n-1), hev_reads=str(n-1),
                     queue_queued=str(n-6), queue_popped=str(n-6))
        self.assertTrue(mac.fifo_drained(fewer))
        with self.assertRaisesRegex(ValueError, "path loss"):
            mac.indexed(fewer, samples)

    def test_require_matched_abba_modes_and_both_repeats(self):
        for arm in mac.ABBA:
            ok = "credit-pilot-ipv4" if arm.startswith("A") else "credit-pilot-gather-ipv4"
            ident = dict(run="42", arch="x86_64", mode=ok+"/"+arm)
            self.assertEqual(mac.target(ident), 180)
            for mode in ("credit-hour-ipv4/A1", ok+"/", ok+"/B3", ok+"/A1/B1",
                         "credit-pilot-ipv4/B1", "credit-pilot-gather-ipv4/A2"):
                with self.assertRaisesRegex(ValueError, "ABBA"):
                    mac.target(dict(ident, mode=mode))

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.out, self.source = self.root / "tables", self.root / "inputs"
        self.specs = [f"123:{self.source}"]

    def test_pilots_both_architectures_and_minute_fields(self):
        self.assertEqual(list(mac.trials(self.out)), [])
        self.source.mkdir()
        artifact(self.source / "one")
        artifact(self.source / "two", "ipv6")
        expected = {p: p.read_bytes() for p in self.source.glob("*/*")}
        trials = mac.export(self.out, self.specs)
        self.assertEqual(expected, {p: p.read_bytes() for p in self.source.glob("*/*")})
        self.assertEqual(trials, list(mac.trials(self.out)))
        self.assertEqual([r["platform"] for r in trials], ["macOS arm64", "macOS x86_64"])
        keys = set(summarize(dict(platform="Android emulator", trial="", mode="", flags=""),
                             [dict(cpu_pct=1, elapsed_ns=5000000000, verified=10, rss_mib=2)]*12, 0,
                             ticks=[dict(cpu_pct=1)]*60))
        for t in trials:
            self.assertEqual(t["flags"], "short pilot")
            minutes = list(mac.minutes(self.out, t))
            self.assertEqual(len(minutes), 3)
            self.assertEqual(sum(m["verified"] for m in minutes), t["verified"])
            self.assertEqual(max(m["peak_rss_mib"] for m in minutes), t["peak_mib"])
            self.assertTrue(all(set(m) == keys and m["sampled_s"] == 60 for m in minutes))
        for file in self.out.iterdir():
            self.assertNotIn("Private runner", file.read_text())
            self.assertNotIn(str(self.root), file.read_text())
        with self.assertRaises(ValueError):
            mac.export(self.out, self.specs*2)

    def test_incomplete_clock_is_a_failure(self):
        artifact(self.source, spike="missing")
        trial, = mac.export(self.out, self.specs)
        self.assertEqual(trial["source_passed"], "False")
        self.assertIn("incomplete", trial["flags"])
        self.assertEqual(len(list(mac.minutes(self.out, trial))), 3)

    def test_legacy_abba_failed_comparison_does_not_change_pilot_gates(self):
        campaign(self.source, "buffer")
        manifest = self.source/"fanout-abba.json"
        data = json.loads(manifest.read_bytes())
        self.assertIn("receive buffer changed", data["arms"][-1]["errors"])
        del data["contrasts"]  # bb8d029e
        manifest.write_text(json.dumps(data))
        standalone = self.root/"standalone"
        artifact(standalone)
        result = subprocess.run([sys.executable, "-B", mac.__file__, self.out,
                                 f"99:{standalone}", *self.specs], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Failed gates retained", result.stderr)
        single, *arms = mac.trials(self.out)
        self.assertEqual(single["flags"], "short pilot")
        self.assertEqual([r["source_passed"] for r in arms], ["True"]*4)
        self.assertEqual([r["flags"] for r in arms], ["short pilot abba_failed"]*3 +
                         ["short pilot abba_failed abba_arm_failed"])
        self.assertTrue(all(m["flags"] == arms[-1]["flags"] for m in mac.minutes(self.out, arms[-1])))
        self.assertEqual(json.loads(manifest.read_bytes()), data)

    def test_abba_status_required_and_checked_before_first_arm(self):
        campaign(self.source, "clean")
        trials = mac.export(self.out, self.specs)
        self.assertEqual([r["flags"] for r in trials], ["short pilot"]*4)
        summary = self.out / (mac.SUMMARY + ".csv")
        with summary.open(newline="") as stream:
            data = list(csv.DictReader(stream))
        for key in mac.ABBA_STATUS:
            self.assertEqual([r[key] for r in data], ["True"]*4)
        for change in (dict(abba_passed=""), dict(abba_arm_passed=""), dict(abba_passed="False"),
                       dict(abba_arm_passed="False"), None):
            with self.subTest(change=change):
                with summary.open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, list(data[0]))
                    writer.writeheader()
                    writer.writerows(data[:-1])
                    if change:
                        writer.writerow(dict(data[-1], **change))
                with self.assertRaises(ValueError):
                    next(mac.trials(self.out))

    def test_abba_cpu_spike_stays_failed_only_in_affected_pilot(self):
        campaign(self.source, "spike")
        arms = mac.export(self.out, self.specs)
        self.assertEqual([r["source_passed"] for r in arms], ["True", "False", "True", "True"])
        self.assertEqual(arms[1]["flags"], "source cpu short pilot abba_failed abba_arm_failed")
        self.assertAlmostEqual(arms[1]["cpu_peak_pct"], 55)
        self.assertTrue(all(r["flags"] == "short pilot abba_failed" for r in (arms[0], *arms[2:])))

    def test_crossing_spike_in_both_minutes_without_double_count(self):
        artifact(self.source, spike="crossing")
        trial, = mac.export(self.out, self.specs)
        self.assertIn("cpu", trial["flags"])
        self.assertLess(trial["cpu_full_peak_pct"], 50)
        self.assertGreater(trial["cpu_peak_pct"], 64)
        rows = list(mac.minutes(self.out, trial))
        self.assertEqual(sum(w["verified"] for w in rows), trial["verified"])
        self.assertAlmostEqual(sum(w["sampled_s"] for w in rows), 180)
        self.assertEqual([w["cpu_peak_pct"] for w in rows[:2]], [trial["cpu_peak_pct"]]*2)

    def test_hour_including_fractional_end(self):
        artifact(self.source, "ipv6", seconds=3600, spike="tail")
        trial, = mac.export(self.out, self.specs)
        self.assertEqual(trial["flags"], "source cpu")
        self.assertAlmostEqual(trial["cpu_peak_pct"], 83.25, places=6)
        self.assertEqual(trial["cpu_full_windows"], 720)
        rows = list(mac.minutes(self.out, trial))
        self.assertEqual(len(rows), 60)
        self.assertEqual(sum(r["verified"] for r in rows), 3600*4096)
        self.assertAlmostEqual(sum(r["sampled_s"] for r in rows), 3600.001)
        self.assertEqual(rows[-1]["cpu_peak_pct"], trial["cpu_peak_pct"])
        self.assertEqual(rows[-1]["cpu_1s_peak_pct"], trial["cpu_1s_peak_pct"])

    def test_tampering_with_hash_source_and_export(self):
        log = artifact(self.source)
        mac.export(self.out, self.specs)
        saved = log.read_bytes()
        log.write_bytes(saved + b"\n")
        with self.assertRaisesRegex(ValueError, "hash"):
            mac.export(self.out, self.specs)
        log.write_bytes(saved)
        source = self.source / "fanout-soak.json"
        original = json.loads(source.read_text())
        altered = copy.deepcopy(original)
        altered["five_second_cpu"]["raw_peak"] = 20
        source.write_text(json.dumps(altered))
        with self.assertRaisesRegex(ValueError, "coverage"):
            mac.export(self.out, self.specs)
        source.write_text(json.dumps(dict(original, passed=False)))
        with self.assertRaisesRegex(ValueError, "replay"):
            mac.export(self.out, self.specs)
        summary = self.out / (mac.SUMMARY + ".csv")
        with summary.open(newline="") as stream:
            item, = csv.DictReader(stream)
        item["peak_1s_pct"] = "20"
        with summary.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, list(item))
            writer.writeheader()
            writer.writerow(item)
        with self.assertRaisesRegex(ValueError, "peak"):
            list(mac.trials(self.out))


if __name__ == "__main__":
    unittest.main()
