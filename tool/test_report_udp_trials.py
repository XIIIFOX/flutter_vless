"""Regression checks for the cross-platform UDP measurement index."""
import csv
import tempfile
import unittest
from pathlib import Path

from report_udp_trials import (WINDOWS_KEY, android_coverage, mac_coverage, mac_mode, paired, phone_coverage, read,
                               row, render, windows_coverage)


def trial(seconds=3600, **changes):
    count = seconds * 4096
    fields = dict(sent=count, unsent=0, duplicates=0, reordered=0, passed="True")
    data = dict(verified=count, missing=0, bad=0, speed=41.94304, gap=999.999,
                mean=20., peak=49.99, memory=55, windows=[49.98, 25.], rates=[41.8, 42.1])
    for key, value in changes.items():
        (fields if key in fields else data)[key] = value
    return row("example", "1", "test", fields, seconds, **data)


class TrialIndexTests(unittest.TestCase):
    def test_strict_boundaries_and_original_failures(self):
        for change, code in ((dict(peak=50.), "cpu"), (dict(peak=51., windows=[50.]), "cpu"),
                             (dict(scheduler_peak=50.), "cpu"), (dict(short_peak=50.), "cpu"),
                             (dict(speed=41.929999), "speed"), (dict(gap=1000.), "stall"),
                             (dict(reordered=1), "delivery"), (dict(bad=1), "delivery"),
                             (dict(tcp="200/TimeoutError/200"), "tcp"), (dict(passed="False"), "source"),
                             (dict(worker_gaps=1), "worker_coverage")):
            with self.subTest(change=change):
                self.assertIn(code, trial(**change)["flags"].split())
        self.assertNotIn("speed", trial(speed=41.93)["flags"].split())
        self.assertIn("cpu", trial(peak=49.999999, windows=[50.])["flags"].split())

    def test_aggregate_speed_does_not_hide_low_windows(self):
        result = trial(60, peak=100., windows=[45., 48.])
        self.assertIn("short", result["flags"].split())
        self.assertIn("cpu", result["flags"].split())
        self.assertEqual((result["cpu_full_peak_pct"], result["cpu_full_ge50"]), (48., 0))
        self.assertEqual((result["min_full_mbit_s"], result["full_below_41_93"]), (41.8, 1))
        self.assertEqual(next(csv.DictReader(render([result]).splitlines()))["etw_peak_pct"], "")

    def test_missing_and_unsent_are_distinct(self):
        result = trial(60, sent=245755, verified=245751, missing=4, unsent=5)
        self.assertEqual((result["missing"], result["unsent"]), (4, 5))
        self.assertIn("delivery", result["flags"].split())
        for change in (dict(missing=4), dict(sent=0), dict(speed=float("nan")), dict(windows=[51.]),
                       dict(rates=[]), dict(passed="unknown"), dict(scheduler_peak=float("inf"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                trial(**change)

    def test_reduced_queue_is_not_an_ordinary_trial(self):
        r = dict(mode="ipv4-read8")
        self.assertEqual(mac_mode(r), "ipv4-read8")
        limited = dict(r, group_comparison="spill-pressure", pressure64_enabled="True")
        self.assertEqual(mac_mode(limited), "ipv4-read8/pressure64")
        for bad in (dict(r, pressure64_enabled="True"), dict(limited, pressure64_enabled="False")):
            with self.assertRaises(ValueError):
                mac_mode(bad)

    def test_guard_must_be_confirmed_and_pressure_matched(self):
        r = dict(mode="ipv4-guard", group_comparison="spill-guard", pressure64_enabled="True",
                 guard_enabled="True")
        self.assertEqual(mac_mode(r), "ipv4-guard/pressure64")
        control = dict(r, mode="ipv4-spill", guard_enabled="False")
        self.assertEqual(mac_mode(control), "ipv4-spill/pressure64")
        for bad in (dict(r, guard_enabled="False"), dict(control, guard_enabled="True"),
                    dict(r, pressure64_enabled="False"), dict(r, group_comparison="spill-pressure")):
            with self.assertRaises(ValueError):
                mac_mode(bad)

    def test_job_alone_is_not_a_mac_trial_id(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            fields = ["run", "arch", "mode"]
            table = "run,arch,mode\n1,arm64,ipv4\n1,x86_64,ipv4\n1,arm64,ipv6\n"
            (folder/"windows.csv").write_text(table)
            (folder/"trials.csv").write_text(table)
            self.assertEqual(len(list(paired(folder, "trials", "windows", fields))), 3)
            for path in ("trials", "windows"):
                (folder/(path+".csv")).write_text(table + "1,arm64,extra\n")
                with self.assertRaises(ValueError):
                    list(paired(folder, "trials", "windows", fields))
                (folder/(path+".csv")).write_text(table)


class SourceCoverageTests(unittest.TestCase):
    """Mutate in-memory copies of the precise rows that exposed the coverage gaps."""

    evidence = Path(__file__).resolve().parents[1] / "doc/release/evidence"
    folder = evidence / "sustained-2026-12-16"
    phone = evidence / "udp-attribution-2026-12-16"

    def assert_rejected(self, verify, changes):
        verify()
        for obj, key, value in changes:
            with self.subTest(key=key, value=value):
                old = obj[key]
                try:
                    obj[key] = value
                    with self.assertRaises(ValueError):
                        verify()
                finally:
                    obj[key] = old

    def test_mac_guard_timeout_without_loss_and_loss_after_timeout(self):
        rows = [pair for pair in paired(self.folder, "macos-trials", "macos-intervals", ["run","arch","mode"])
                if pair[0]["run"] == "49695860996" and pair[0]["mode"].endswith("-guard")]
        self.assertEqual(len(rows), 4)
        for r,w in rows:
            self.assertEqual(len(mac_coverage(r,w)), 12)
            self.assert_rejected(lambda: mac_coverage(r,w), [
                (w[0], "end_s", "0"), (w[1], "cpu_pct", "0"), (r, "peak_cpu_pct", "0"),
                (w[-1], "go_guard_waits", "0"), (r, "guard_exercised", "False")])
            if r["arch"] == "x86_64" and r["mode"] == "ipv4-guard":
                self.assertEqual((r["lost"],r["spill_pending"],r["guard_expired"]), ("44","44","2"))
            if r["arch"] == "arm64" and r["mode"] == "ipv6-guard":
                self.assertEqual((r["lost"],r["spill_pending"],r["guard_expired"]), ("0","0","1"))
            if int(r["guard_expired"]):
                with self.assertRaisesRegex(ValueError, "guard outcome"):
                    mac_coverage(dict(r, passed="True", issues=""), w)

    def test_phone_channel_missing_workers_leave_process_cpu_visible(self):
        r,w = next((r,w) for r,w in paired(self.phone,"iphone-udp","iphone-windows",["trial"])
                   if r["trial"] == "s26")
        r.update(hev_build="channels-wait",flows="4",partial_attribution="3")
        w[0].update(go_threads="0",go="",go_sys="",other="")
        w[1]["left"] = "1"
        w[2]["hev_sys"] = ""
        self.assert_rejected(lambda: phone_coverage(r,w), [
            (r,"partial_attribution","0"), (r,"flows","2"), (w[0],"other","0"),
            (w[0],"cpu","1"), (w[1],"left","0"), (r,"passed","True")])

    def test_phone_duplicate_clocks_bad_bins_and_missing_attribution(self):
        trials = {r["trial"]:(r,w) for r,w in paired(self.phone,"iphone-udp","iphone-windows",["trial"])}
        r,w = trials["s01"]
        self.assert_rejected(lambda: phone_coverage(r,w), [
            (r,"active_s","59"),(r,"windows","10"),(r,"verifiedBytes","1280"),
            (w[1],"received_in_bins","0"),(w[1],"first_bin","0"),(w[1],"user","0"),
            (w[1],"go_threads","0"),(r,"cpu_peak","49")])
        w[1] = w[0].copy()
        with self.assertRaises(ValueError):
            phone_coverage(r,w)
        r,w = trials["s27"]
        self.assert_rejected(lambda: phone_coverage(r,w), [(r,"partial_attribution","0"),(r,"passed","True")])

    def test_android_rollup_retains_drain_and_checks_both_series(self):
        old = paired(self.folder,"android-udp-trials","android-udp-windows",["trial"])
        r,w = next((r,w) for r,w in old if r["trial"]=="pilot")
        self.assertEqual(int(r["after_last_sample"]),5)
        self.assertEqual(len(android_coverage(r,w)),2)
        pressure = paired(self.folder,"android-udp-pressure-trials","android-udp-pressure-windows",["trial"])
        r,w = next((r,w) for r,w in pressure if r["trial"]=="steady-hour")
        self.assert_rejected(lambda: android_coverage(r,w), [
            (r,"complete","False"),(r,"by_deadline","False"),(r,"cpu_windows","1"),(r,"cpu_elapsed_s","1"),
            (r,"after_last_sample","-1"),(w[0],"verified","0"),(w[1],"arm","other"),(w[0],"tun_ticks","0"),
            (w[2],"elapsed_ns","1"),(w[-1],"verified","1"),(w[-1],"client_ticks","0"),
            (w[-1],"cpu_pct","0"),(r,"peak_5s_pct","1"),(r,"mean_pct","1"),(r,"drain_ticks","100")])
        w[0]["verified"],w[5]["verified"] = str(int(w[0]["verified"])-1),str(int(w[5]["verified"])+1)
        with self.assertRaisesRegex(ValueError,"1s/5s"):
            android_coverage(r,w)

    def windows_trial(self, run):
        trials = paired(self.folder,"windows-sustained","windows-intervals",WINDOWS_KEY)
        r,w = next((r,w) for r,w in trials if r["run"]==run)
        tcp = [x for x in read(self.folder,"windows-waves") if x["run"]==run]
        return r,w,tcp

    def test_windows_summary_cannot_mask_failed_trace(self):
        r,w,tcp = self.windows_trial("49657760979")
        self.assert_rejected(lambda: windows_coverage(r,w,tcp), [
            (r,"etw_events_lost","1"),(r,"etw_valid","False"),(r,"etw_peak","45"),(r,"etw_mean","10"),
            (r,"mean_cpu_pct","1"),(r,"raw_ge50","1"),(r,"failures","scheduler_coverage"),
            (w[10],"schedule_cpu_pct","87"),(w[10],"process_coverage","False"),
            (w[10],"schedule_ms","3000"),(w[10],"tun2socks_cycles","0"),(w[10],"xray_zero_ticks","True"),
            (w[0],"sent","0"),(w[0],"verified","0"),(w[0],"process_cpu_pct","0"),(w[0],"seconds","2"),
            (tcp[1],"worker","portable"),(tcp[1],"connections","199"),(tcp[1],"upload_bytes","0"),
            (tcp[1],"wave","1"),(tcp[1],"error","TimeoutError")])
        w[500] = w[499].copy()
        with self.assertRaisesRegex(ValueError,"interval clock"):
            windows_coverage(r,w,tcp)

    def test_windows_existing_failure_and_absent_etw_stay_failed(self):
        r,w,tcp = self.windows_trial("49663906448")
        self.assertEqual(tcp[1]["error"],"TimeoutError")
        self.assertEqual(windows_coverage(r,w,tcp)[1],2)
        r.update(etw_valid="False",etw_reason="buffers_lost",etw_peak="",etw_mean="",
                 failures=r["failures"]+" scheduler_coverage scheduler_cpu coverage")
        for v in w:
            v.update(schedule_ms="",schedule_cpu_pct="",xray_sched_pct="",tun2socks_sched_pct="")
        self.assertEqual(windows_coverage(r,w,tcp),(None,2))
        with self.assertRaises(ValueError):
            windows_coverage(dict(r,passed="True"),w,tcp)


if __name__ == "__main__":
    unittest.main()
